"""Ciclo de vida operacional, cancelamento cooperativo, exclusão mútua e recuperação de staging.

Este módulo gerencia exclusivamente o estado OPERACIONAL das análises científicas, mantendo
separação estrita em relação ao estado científico (`CANDIDATE`, `NO_CANDIDATE`, `INCONCLUSIVE`)
e sem alterar o schema `analysis/1`.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import secrets
import shutil
import signal
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any

# Códigos de saída padronizados (Documento Mestre RA21-DM-001 §7.4)
EXIT_SUCCESS = 0
EXIT_INPUT_OR_CONFLICT_ERROR = 2
EXIT_INTEGRITY_OR_IO_ERROR = 3
EXIT_PROCESSING_ERROR = 4
EXIT_CANCELLED = 5

LIFECYCLE_SCHEMA_VERSION = "analysis_lifecycle/1"
STAGING_OWNER_FILE = ".staging-owner.json"
STAGING_LOCK_FILE = ".staging.lock"
_STAGING_DIR_RE = re.compile(r"^\.tmp-analysis-([A-Za-z0-9][A-Za-z0-9._-]{0,127})-([0-9a-f]{12})$")


class LifecycleState(str, Enum):
    """Estados da máquina operacional de uma execução de análise."""

    INITIALIZED = "INITIALIZED"
    VALIDATING = "VALIDATING"
    PROCESSING = "PROCESSING"
    EXPORTING = "EXPORTING"
    PUBLISHING = "PUBLISHING"
    COMPLETED = "COMPLETED"
    COMPLETED_AFTER_CANCEL_SIGNAL = "COMPLETED_AFTER_CANCEL_SIGNAL"
    CANCELLED = "CANCELLED"
    FAILED = "FAILED"


class AnalysisCancelledError(RuntimeError):
    """Exceção levantada em pontos seguros quando um cancelamento cooperativo foi solicitado."""


class AnalysisConcurrencyError(RuntimeError):
    """Exceção levantada quando outra execução ativa já detém reserva para o mesmo analysis_id."""


class CancellationToken:
    """Token de cancelamento cooperativo seguro para uso com manipuladores de sinal."""

    def __init__(self) -> None:
        self._cancelled = False
        self._reason: str | None = None

    @property
    def is_cancelled(self) -> bool:
        """Retorna True se o cancelamento foi solicitado."""
        return self._cancelled

    @property
    def reason(self) -> str | None:
        """Retorna o motivo registrado do cancelamento, se houver."""
        return self._reason

    def cancel(self, reason: str = "cancelled_by_request") -> None:
        """Marca o token como cancelado sem realizar I/O (seguro dentro de signal handlers)."""
        if not self._cancelled:
            self._cancelled = True
            self._reason = reason

    def check_cancelled(self) -> None:
        """Levanta `AnalysisCancelledError` se o cancelamento estiver ativo."""
        if self._cancelled:
            raise AnalysisCancelledError(self._reason or "cancelled")


@contextlib.contextmanager
def install_signal_handlers(token: CancellationToken) -> Iterator[None]:
    """Instala manipuladores minimalistas para SIGINT e SIGTERM e restaura os originais ao sair.

    Nenhuma operação de arquivo, alocação complexa ou lock ocorre dentro do handler; apenas
    a sinalização cooperativa do `CancellationToken`.
    """

    def _handler(signum: int, _frame: Any) -> None:
        sig_name = signal.Signals(signum).name
        token.cancel(f"signal_{sig_name}")

    prev_sigint = signal.getsignal(signal.SIGINT)
    prev_sigterm = signal.getsignal(signal.SIGTERM)
    signal.signal(signal.SIGINT, _handler)
    signal.signal(signal.SIGTERM, _handler)
    try:
        yield
    finally:
        signal.signal(signal.SIGINT, prev_sigint)
        signal.signal(signal.SIGTERM, prev_sigterm)


def _read_proc_starttime_ticks() -> str | None:
    """Lê o campo 22 (starttime) de /proc/self/stat no Linux para complementar a identidade."""
    try:
        stat_txt = Path("/proc/self/stat").read_text(encoding="utf-8")
        # O nome do processo entre parênteses pode conter espaços; procura o último ')'
        rparen = stat_txt.rfind(")")
        if rparen == -1:
            return None
        fields = stat_txt[rparen + 2 :].split()
        # Campo 22 geral corresponde ao índice 19 após o campo 2 (comm)
        return fields[19] if len(fields) > 19 else None
    except OSError:
        return None


def fsync_directory(dir_path: Path) -> None:
    """Sincroniza metadados de diretório no Linux quando suportado pelo filesystem."""
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    try:
        fd = os.open(str(dir_path), flags)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


class AnalysisLock:
    """Exclusão mútua entre processos via `fcntl.flock` para um `analysis_id` específico."""

    def __init__(self, output_root: Path, analysis_id: str, run_token: str) -> None:
        self._lock_dir = Path(output_root) / ".ops" / "locks"
        self._lock_path = self._lock_dir / f"{analysis_id}.lock"
        self._analysis_id = analysis_id
        self._run_token = run_token
        self._fd: int | None = None

    def acquire(self) -> None:
        """Adquire lock exclusivo não bloqueante; falha imediatamente se outro processo o detém."""
        self._lock_dir.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(self._lock_path), os.O_CREAT | os.O_RDWR, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            os.close(fd)
            raise AnalysisConcurrencyError(
                f"Outra execução ativa já possui reserva para analysis_id={self._analysis_id!r}."
            ) from exc

        identity = {
            "analysis_id": self._analysis_id,
            "run_token": self._run_token,
            "pid": os.getpid(),
            "proc_starttime_ticks": _read_proc_starttime_ticks(),
            "acquired_at_utc": datetime.now(timezone.utc).isoformat(),
        }
        payload = (json.dumps(identity, indent=2) + "\n").encode("utf-8")
        os.ftruncate(fd, 0)
        os.lseek(fd, 0, os.SEEK_SET)
        os.write(fd, payload)
        os.fsync(fd)
        self._fd = fd

    def release(self) -> None:
        """Libera o lock exclusivo (o kernel também libera automaticamente em caso de SIGKILL)."""
        if self._fd is not None:
            try:
                fcntl.flock(self._fd, fcntl.LOCK_UN)
            finally:
                os.close(self._fd)
                self._fd = None

    def __enter__(self) -> AnalysisLock:
        self.acquire()
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.release()


class LifecycleTracker:
    """Registra transições operacionais de uma análise fora do schema `analysis/1`."""

    def __init__(
        self,
        output_root: Path,
        *,
        analysis_id: str,
        session_id: str,
        run_token: str | None = None,
        parent_analysis_id: str | None = None,
    ) -> None:
        self._status_dir = Path(output_root) / ".ops" / "status"
        self._status_path = self._status_dir / f"{analysis_id}.status.json"
        self.analysis_id = analysis_id
        self.session_id = session_id
        self.run_token = run_token or secrets.token_hex(8)
        self.parent_analysis_id = parent_analysis_id
        self.created_at_utc = datetime.now(timezone.utc).isoformat()
        self._state = LifecycleState.INITIALIZED
        self._scientific_outcome: str | None = None
        self._reason: str | None = None
        self._published_package_dir: str | None = None
        self._progress: dict[str, Any] = {
            "bytes_processed": 0,
            "total_bytes": None,
            "segments_processed": 0,
            "total_segments": None,
            "fraction": 0.0,
        }
        self._persist()

    @property
    def status_path(self) -> Path:
        """Caminho do arquivo de status operacional separado do contrato analysis/1."""
        return self._status_path

    @property
    def state(self) -> LifecycleState:
        """Estado operacional atual."""
        return self._state

    def transition(
        self,
        new_state: LifecycleState,
        *,
        reason: str | None = None,
        scientific_outcome: str | None = None,
        published_package_dir: str | None = None,
    ) -> None:
        """Registra transição de estado operacional e persiste atomicamente em disco."""
        self._state = new_state
        if reason is not None:
            self._reason = reason
        if scientific_outcome is not None:
            self._scientific_outcome = scientific_outcome
        if published_package_dir is not None:
            self._published_package_dir = published_package_dir
        self._persist()

    def update_progress(
        self,
        *,
        bytes_processed: int,
        total_bytes: int,
        segments_processed: int,
        total_segments: int,
    ) -> None:
        """Atualiza progresso mensurável da leitura incremental."""
        frac = min(1.0, bytes_processed / total_bytes) if total_bytes > 0 else 0.0
        self._progress = {
            "bytes_processed": int(bytes_processed),
            "total_bytes": int(total_bytes),
            "segments_processed": int(segments_processed),
            "total_segments": int(total_segments),
            "fraction": round(frac, 4),
        }
        self._persist()

    def _persist(self) -> None:
        """Grava o status via arquivo temporário + os.replace para evitar JSON truncado."""
        self._status_dir.mkdir(parents=True, exist_ok=True)
        now_utc = datetime.now(timezone.utc).isoformat()
        is_terminal = self._state in {
            LifecycleState.COMPLETED,
            LifecycleState.COMPLETED_AFTER_CANCEL_SIGNAL,
            LifecycleState.CANCELLED,
            LifecycleState.FAILED,
        }
        doc = {
            "schema_version": LIFECYCLE_SCHEMA_VERSION,
            "analysis_id": self.analysis_id,
            "session_id": self.session_id,
            "run_token": self.run_token,
            "parent_analysis_id": self.parent_analysis_id,
            "operational_state": self._state.value,
            "scientific_outcome": self._scientific_outcome,
            "created_at_utc": self.created_at_utc,
            "updated_at_utc": now_utc,
            "completed_at_utc": now_utc if is_terminal else None,
            "progress": dict(self._progress),
            "reason": self._reason,
            "published_package_dir": self._published_package_dir,
        }
        tmp_path = self._status_dir / f".tmp-{self.analysis_id}-{secrets.token_hex(4)}.status"
        tmp_path.write_text(json.dumps(doc, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        os.replace(tmp_path, self._status_path)


@dataclass(frozen=True)
class StagingRecoveryReport:
    """Resultado auditável da varredura de recuperação de diretórios de staging."""

    removed_abandoned: tuple[str, ...]
    skipped_active: tuple[str, ...]
    skipped_unproven_ownership: tuple[str, ...]
    skipped_other_analysis: tuple[str, ...]


def recover_abandoned_staging(
    output_root: Path,
    *,
    target_analysis_id: str | None = None,
) -> StagingRecoveryReport:
    """Remove apenas diretórios de staging comprovadamente abandonados dentro de `output_root`.

    Política conservadora de segurança:
    - Analisa apenas filhos diretos de `output_root` (rejeita symlinks e qualquer escape).
    - Exige casamento exato com `^.tmp-analysis-<analysis_id>-<12_hex>$` (evita colisão de prefixo).
    - Exige marcador `.staging-owner.json` coerente com o `analysis_id` extraído do nome.
    - Testa `flock(LOCK_EX | LOCK_NB)` em `.staging.lock`: se ocupado, a execução está ativa e é
      preservada; se livre, o processo proprietário já encerrou e o staging é removido.
    - Nunca promove produtos parciais nem modifica pacotes finalizados.
    """
    root = Path(output_root)
    if not root.is_dir():
        return StagingRecoveryReport((), (), (), ())

    resolved_root = root.resolve()
    removed: list[str] = []
    skipped_active: list[str] = []
    skipped_unproven: list[str] = []
    skipped_other: list[str] = []

    for entry in sorted(root.iterdir(), key=lambda p: p.name):
        if not entry.name.startswith(".tmp-analysis-"):
            continue
        if entry.is_symlink() or not entry.is_dir():
            skipped_unproven.append(entry.name)
            continue
        if entry.resolve().parent != resolved_root:
            skipped_unproven.append(entry.name)
            continue

        match = _STAGING_DIR_RE.match(entry.name)
        if not match:
            skipped_unproven.append(entry.name)
            continue

        owner_id = match.group(1)
        if target_analysis_id is not None and owner_id != target_analysis_id:
            skipped_other.append(entry.name)
            continue

        # Exige prova explícita de propriedade no marcador interno
        owner_file = entry / STAGING_OWNER_FILE
        lock_file = entry / STAGING_LOCK_FILE
        if (
            not owner_file.is_file()
            or owner_file.is_symlink()
            or not lock_file.is_file()
            or lock_file.is_symlink()
        ):
            skipped_unproven.append(entry.name)
            continue

        try:
            owner_doc = json.loads(owner_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            skipped_unproven.append(entry.name)
            continue

        if (
            not isinstance(owner_doc, dict)
            or owner_doc.get("analysis_id") != owner_id
            or not isinstance(owner_doc.get("run_token"), str)
            or not owner_doc["run_token"]
        ):
            skipped_unproven.append(entry.name)
            continue

        # Verifica via flock se a execução proprietária ainda está ativa
        fd = os.open(str(lock_file), os.O_RDWR)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            skipped_active.append(entry.name)
            continue

        # Lock adquirido: nenhuma execução ativa detém este staging -> remoção segura
        try:
            shutil.rmtree(entry)
            removed.append(entry.name)
        finally:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)

    if removed:
        fsync_directory(root)

    return StagingRecoveryReport(
        removed_abandoned=tuple(removed),
        skipped_active=tuple(skipped_active),
        skipped_unproven_ownership=tuple(skipped_unproven),
        skipped_other_analysis=tuple(skipped_other),
    )
