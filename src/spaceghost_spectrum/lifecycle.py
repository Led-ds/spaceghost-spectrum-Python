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
from collections.abc import Callable, Iterator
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
        self._staging_dir_name: str | None = None
        self._progress: dict[str, Any] = {
            "bytes_processed": 0,
            "total_bytes": None,
            "segments_processed": 0,
            "total_segments": None,
            "fraction": 0.0,
        }
        self._persist()

    def set_staging_dir_name(self, staging_dir_name: str | None) -> None:
        """Registra ou limpa o diretório de staging ativo no status operacional."""
        self._staging_dir_name = staging_dir_name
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
        """Grava o status via arquivo temporário + fsync + os.replace + fsync do diretório."""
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
            "staging_dir_name": self._staging_dir_name,
        }
        tmp_path = self._status_dir / f".tmp-{self.analysis_id}-{secrets.token_hex(4)}.status"
        serialized = json.dumps(doc, indent=2, allow_nan=False) + "\n"
        try:
            with tmp_path.open("w", encoding="utf-8") as fh:
                fh.write(serialized)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, self._status_path)
            fsync_directory(self._status_dir)
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise


@dataclass(frozen=True)
class StagingRecoveryReport:
    """Resultado auditável da varredura de recuperação de diretórios de staging."""

    removed_abandoned: tuple[str, ...]
    skipped_active: tuple[str, ...]
    skipped_unproven_ownership: tuple[str, ...]
    skipped_other_analysis: tuple[str, ...]


def _has_status_proven_staging_ownership(
    output_root: Path,
    owner_id: str,
    staging_name: str,
) -> bool:
    """Confirma propriedade de staging sem marcadores internos via status operacional."""
    status_path = output_root / ".ops" / "status" / f"{owner_id}.status.json"
    if status_path.is_symlink() or not status_path.is_file():
        return False
    try:
        doc = json.loads(status_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    return (
        isinstance(doc, dict)
        and doc.get("analysis_id") == owner_id
        and doc.get("staging_dir_name") == staging_name
    )


def recover_abandoned_staging(
    output_root: Path,
    *,
    target_analysis_id: str | None = None,
    held_analysis_id: str | None = None,
) -> StagingRecoveryReport:
    """Remove apenas diretórios de staging comprovadamente abandonados dentro de `output_root`.

    Política conservadora de segurança:
    - Analisa apenas filhos diretos de `output_root` (rejeita symlinks e qualquer escape).
    - Exige casamento exato com `^.tmp-analysis-<analysis_id>-<12_hex>$` (evita colisão de prefixo).
    - Comprova propriedade por `.staging-owner.json` + `.staging.lock` OU (na janela entre remoção
      dos marcadores e `rename`) pelo cruzamento com `.ops/status/<analysis_id>.status.json`
      (`staging_dir_name`) sob exclusão mútua `AnalysisLock`.
    - Se a execução proprietária estiver ativa (`flock` ocupado), preserva intacto.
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

        owner_file = entry / STAGING_OWNER_FILE
        lock_file = entry / STAGING_LOCK_FILE
        has_internal_markers = (
            owner_file.is_file()
            and not owner_file.is_symlink()
            and lock_file.is_file()
            and not lock_file.is_symlink()
        )

        # Caminho 1: staging com marcadores internos (.staging-owner.json + .staging.lock)
        if has_internal_markers:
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

            fd = os.open(str(lock_file), os.O_RDWR)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                os.close(fd)
                skipped_active.append(entry.name)
                continue

            try:
                # Confirma também ausência de execução ativa via AnalysisLock quando não detido
                if held_analysis_id != owner_id:
                    try:
                        with AnalysisLock(root, owner_id, run_token="recover-probe"):
                            shutil.rmtree(entry)
                            removed.append(entry.name)
                    except AnalysisConcurrencyError:
                        skipped_active.append(entry.name)
                else:
                    shutil.rmtree(entry)
                    removed.append(entry.name)
            finally:
                try:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                finally:
                    os.close(fd)
            continue

        # Caminho 2: janela entre remoção dos marcadores internos e rename -> prova via status+lock
        if _has_status_proven_staging_ownership(root, owner_id, entry.name):
            if held_analysis_id == owner_id:
                shutil.rmtree(entry)
                removed.append(entry.name)
            else:
                try:
                    with AnalysisLock(root, owner_id, run_token="recover-window"):
                        shutil.rmtree(entry)
                        removed.append(entry.name)
                except AnalysisConcurrencyError:
                    skipped_active.append(entry.name)
            continue

        skipped_unproven.append(entry.name)

    if removed:
        fsync_directory(root)

    return StagingRecoveryReport(
        removed_abandoned=tuple(removed),
        skipped_active=tuple(skipped_active),
        skipped_unproven_ownership=tuple(skipped_unproven),
        skipped_other_analysis=tuple(skipped_other),
    )


@dataclass(frozen=True)
class ReconciliationReport:
    """Resultado auditável da reconciliação conservadora de estados não terminais."""

    reconciled_completed: tuple[str, ...]
    reconciled_failed: tuple[str, ...]
    skipped_active: tuple[str, ...]
    skipped_already_terminal: tuple[str, ...]
    removed_abandoned_staging: tuple[str, ...]


_TERMINAL_STATES = frozenset(
    {
        LifecycleState.COMPLETED.value,
        LifecycleState.COMPLETED_AFTER_CANCEL_SIGNAL.value,
        LifecycleState.CANCELLED.value,
        LifecycleState.FAILED.value,
    }
)


def reconcile_abandoned_analyses(
    output_root: Path,
    package_validator: Callable[[Path, str], dict[str, Any]],
    *,
    target_analysis_id: str | None = None,
) -> ReconciliationReport:
    """Reconcilia de forma conservadora e idempotente estados operacionais não terminais.

    Regras invariantes:
    - Adquire `AnalysisLock` exclusivo por análise; execuções ativas nunca são alteradas.
    - Só marca `COMPLETED` após validação integral do pacote publicado (schemas, tamanhos,
      SHA-256 e coerência), restaurando `scientific_outcome` do manifesto validado.
    - Jamais usa `COMPLETED_AFTER_CANCEL_SIGNAL` sem evidência explícita de cancelamento.
    - Nunca remove nem sobrescreve pacotes finais (mesmo inválidos -> marca `FAILED`).
    - Nunca promove staging parcial (apenas remove staging comprovadamente abandonado).
    """
    root = Path(output_root)
    status_dir = root / ".ops" / "status"
    if not status_dir.is_dir():
        return ReconciliationReport((), (), (), (), ())

    reconciled_completed: list[str] = []
    reconciled_failed: list[str] = []
    skipped_active: list[str] = []
    skipped_terminal: list[str] = []
    removed_staging: list[str] = []

    for status_file in sorted(status_dir.glob("*.status.json"), key=lambda p: p.name):
        if status_file.is_symlink() or not status_file.is_file():
            continue
        try:
            doc = json.loads(status_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(doc, dict) or not isinstance(doc.get("analysis_id"), str):
            continue

        aid = doc["analysis_id"]
        if target_analysis_id is not None and aid != target_analysis_id:
            continue

        current_state = doc.get("operational_state")
        if current_state in _TERMINAL_STATES:
            skipped_terminal.append(aid)
            continue

        try:
            lock = AnalysisLock(root, aid, run_token=f"reconcile-{secrets.token_hex(4)}")
            lock.acquire()
        except AnalysisConcurrencyError:
            skipped_active.append(aid)
            continue

        try:
            # Limpa eventual staging abandonado deste analysis_id sob o lock já detido
            rec_stg = recover_abandoned_staging(
                root, target_analysis_id=aid, held_analysis_id=aid
            )
            removed_staging.extend(rec_stg.removed_abandoned)

            final_dir = root / aid
            now_utc = datetime.now(timezone.utc).isoformat()
            doc["updated_at_utc"] = now_utc
            doc["completed_at_utc"] = now_utc
            doc["staging_dir_name"] = None

            if final_dir.exists() or final_dir.is_symlink():
                try:
                    manifest = package_validator(final_dir, aid)
                except Exception as exc:
                    # Pacote inválido: nunca sobrescreve nem apaga; marca FAILED
                    doc["operational_state"] = LifecycleState.FAILED.value
                    doc["published_package_dir"] = None
                    doc["reason"] = f"invalid_published_package_on_reconciliation: {exc}"
                    reconciled_failed.append(aid)
                else:
                    # Pacote integralmente válido: reconcilia para COMPLETED e restaura resultado
                    doc["operational_state"] = LifecycleState.COMPLETED.value
                    doc["scientific_outcome"] = manifest["scientific_outcome"]
                    doc["published_package_dir"] = aid
                    doc["reason"] = (
                        f"reconciled_after_abrupt_interruption_post_publish "
                        f"(last_state={current_state})"
                    )
                    reconciled_completed.append(aid)
            else:
                doc["operational_state"] = LifecycleState.FAILED.value
                doc["published_package_dir"] = None
                doc["reason"] = (
                    f"abrupt_interruption_before_publish (last_state={current_state})"
                )
                reconciled_failed.append(aid)

            tmp_path = status_dir / f".tmp-{aid}-{secrets.token_hex(4)}.status"
            serialized = json.dumps(doc, indent=2, allow_nan=False) + "\n"
            try:
                with tmp_path.open("w", encoding="utf-8") as fh:
                    fh.write(serialized)
                    fh.flush()
                    os.fsync(fh.fileno())
                os.replace(tmp_path, status_file)
                fsync_directory(status_dir)
            except Exception:
                tmp_path.unlink(missing_ok=True)
                raise
        finally:
            lock.release()

    return ReconciliationReport(
        reconciled_completed=tuple(reconciled_completed),
        reconciled_failed=tuple(reconciled_failed),
        skipped_active=tuple(skipped_active),
        skipped_already_terminal=tuple(skipped_terminal),
        removed_abandoned_staging=tuple(removed_staging),
    )
