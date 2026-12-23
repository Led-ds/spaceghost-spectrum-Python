"""Testes determinísticos de auditoria operacional e reconciliação (SG-004.2.A).

Utiliza exclusivamente sementes DEV (30_065_000+) e sincronização explícita por arquivos
de sinalização (sem depender de sleeps arbitrários) para validar interrupções reais
(SIGKILL/SIGTERM), falhas de I/O/fsync, reconciliação conservadora e concorrência.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pytest

from spaceghost_spectrum import analysis_package, lifecycle
from spaceghost_spectrum.analysis_package import validate_published_analysis_package
from spaceghost_spectrum.cli import main
from spaceghost_spectrum.lifecycle import (
    EXIT_CANCELLED,
    EXIT_SUCCESS,
    STAGING_LOCK_FILE,
    STAGING_OWNER_FILE,
    LifecycleState,
    LifecycleTracker,
    reconcile_abandoned_analyses,
    recover_abandoned_staging,
)
from spaceghost_spectrum.orchestration import execute_managed_scientific_analysis
from spaceghost_spectrum.simulation import (
    BroadProfileSpec,
    SyntheticScenarioConfig,
    generate_synthetic_scenario,
)


def _wait_for_file(path: Path, *, timeout_s: float = 10.0) -> None:
    """Aguarda deterministicamente a criação de um arquivo de sincronização."""
    deadline = time.monotonic() + timeout_s
    while not path.exists():
        if time.monotonic() > deadline:
            raise TimeoutError(f"Tempo esgotado aguardando sinalizador: {path}")
        time.sleep(0.01)


def _make_dev_session(
    tmp_path: Path,
    cu8_encoder: Callable[[np.ndarray], bytes],
    capture_v1_session_writer: Callable[..., Path],
    *,
    name: str,
    seed: int,
) -> Path:
    sim = generate_synthetic_scenario(
        SyntheticScenarioConfig(
            scenario_id=name,
            sample_rate_hz=16_000.0,
            num_samples=32 * 256,
            seed=seed,
            noise_power=0.04,
            broad_profile=BroadProfileSpec(
                center_offset_hz=-1_500.0, fwhm_hz=500.0, peak_excess_ratio=4.0
            ),
        )
    )
    return capture_v1_session_writer(
        tmp_path / name,
        cu8_encoder(sim.iq_samples),
        segment_sample_counts=[2_500, 32 * 256 - 2_500],
        session_id=name,
        sample_rate_hz=16_000.0,
        description="Sessao DEV para auditoria SG-004.2.A",
    )


def _validator(pkg_dir: Path, aid: str) -> dict[str, object]:
    return validate_published_analysis_package(pkg_dir, expected_analysis_id=aid)


def test_sigkill_after_rename_before_terminal_status_and_idempotent_reconciliation(
    tmp_path: Path,
    cu8_encoder: Callable[[np.ndarray], bytes],
    capture_v1_session_writer: Callable[..., Path],
) -> None:
    """Cenário 2: SIGKILL após rename, antes da persistência do status terminal.

    A reconciliação conservadora deve validar integralmente o pacote, restaurar
    `scientific_outcome`, marcar COMPLETED (nunca COMPLETED_AFTER_CANCEL_SIGNAL)
    e ser idempotente em execuções repetidas.
    """
    sess_dir = _make_dev_session(
        tmp_path, cu8_encoder, capture_v1_session_writer, name="dev_kill_post", seed=30_065_001
    )
    out_root = tmp_path / "analyses"
    ready_flag = tmp_path / "after_rename.ready"

    script = f"""
import time
from pathlib import Path
from spaceghost_spectrum.orchestration import execute_managed_scientific_analysis

def on_after_publish(pkg):
    Path({str(ready_flag)!r}).write_text("published", encoding="utf-8")
    while True:
        time.sleep(0.05)

execute_managed_scientific_analysis(
    Path({str(sess_dir)!r}),
    Path({str(out_root)!r}),
    analysis_id="kill-post-rename",
    after_publish_hook=on_after_publish,
)
"""
    proc = subprocess.Popen([sys.executable, "-c", script])
    try:
        _wait_for_file(ready_flag)
        os.kill(proc.pid, signal.SIGKILL)
        proc.wait(timeout=10)
    finally:
        if proc.poll() is None:
            proc.kill()

    status_path = out_root / ".ops" / "status" / "kill-post-rename.status.json"
    before_status = json.loads(status_path.read_text(encoding="utf-8"))
    assert before_status["operational_state"] == LifecycleState.PUBLISHING.value
    assert before_status["scientific_outcome"] is None

    # 1ª reconciliação via CLI: valida pacote completo e reconcilia para COMPLETED
    rc = main(["reconcile", "--output-dir", str(out_root)])
    assert rc == EXIT_SUCCESS

    after_status = json.loads(status_path.read_text(encoding="utf-8"))
    assert after_status["operational_state"] == LifecycleState.COMPLETED.value
    assert after_status["scientific_outcome"] == "CANDIDATE"
    assert after_status["published_package_dir"] == "kill-post-rename"
    assert after_status["reason"].startswith("reconciled_after_abrupt_interruption_post_publish")

    # 2ª reconciliação: idempotente (já terminal)
    rep2 = reconcile_abandoned_analyses(out_root, _validator)
    assert rep2.reconciled_completed == ()
    assert rep2.reconciled_failed == ()
    assert rep2.skipped_already_terminal == ("kill-post-rename",)


def test_sigterm_immediately_before_and_after_publish_in_real_subprocesses(
    tmp_path: Path,
    cu8_encoder: Callable[[np.ndarray], bytes],
    capture_v1_session_writer: Callable[..., Path],
) -> None:
    """Cenários 3 e 4: SIGTERM imediatamente antes e imediatamente após a publicação."""
    sess_dir = _make_dev_session(
        tmp_path, cu8_encoder, capture_v1_session_writer, name="dev_term_pub", seed=30_065_002
    )
    out_root = tmp_path / "analyses"

    # --- Cenário 3: SIGTERM imediatamente ANTES do rename ---
    ready_before = tmp_path / "before_pub.ready"
    script_before = f"""
import sys, time
from pathlib import Path
from spaceghost_spectrum.lifecycle import (
    AnalysisCancelledError,
    CancellationToken,
    EXIT_CANCELLED,
    install_signal_handlers,
)
from spaceghost_spectrum.orchestration import execute_managed_scientific_analysis

token = CancellationToken()

def on_before_publish(_staging_dir):
    Path({str(ready_before)!r}).write_text("ready", encoding="utf-8")
    deadline = time.monotonic() + 10.0
    while not token.is_cancelled and time.monotonic() < deadline:
        time.sleep(0.01)

with install_signal_handlers(token):
    try:
        execute_managed_scientific_analysis(
            Path({str(sess_dir)!r}),
            Path({str(out_root)!r}),
            analysis_id="term-before-pub",
            cancellation_token=token,
            before_publish_hook=on_before_publish,
        )
    except AnalysisCancelledError:
        sys.exit(EXIT_CANCELLED)
"""
    p_before = subprocess.Popen([sys.executable, "-c", script_before])
    try:
        _wait_for_file(ready_before)
        os.kill(p_before.pid, signal.SIGTERM)
        rc_before = p_before.wait(timeout=10)
    finally:
        if p_before.poll() is None:
            p_before.kill()

    assert rc_before == EXIT_CANCELLED
    assert not (out_root / "term-before-pub").exists()
    st_before = json.loads(
        (out_root / ".ops" / "status" / "term-before-pub.status.json").read_text(encoding="utf-8")
    )
    assert st_before["operational_state"] == LifecycleState.CANCELLED.value

    # --- Cenário 4: SIGTERM imediatamente APÓS o rename ---
    ready_after = tmp_path / "after_pub.ready"
    script_after = f"""
import sys, time
from pathlib import Path
from spaceghost_spectrum.lifecycle import (
    CancellationToken,
    EXIT_SUCCESS,
    install_signal_handlers,
)
from spaceghost_spectrum.orchestration import execute_managed_scientific_analysis

token = CancellationToken()

def on_after_publish(pkg):
    Path({str(ready_after)!r}).write_text("ready", encoding="utf-8")
    deadline = time.monotonic() + 10.0
    while not token.is_cancelled and time.monotonic() < deadline:
        time.sleep(0.01)

with install_signal_handlers(token):
    execute_managed_scientific_analysis(
        Path({str(sess_dir)!r}),
        Path({str(out_root)!r}),
        analysis_id="term-after-pub",
        cancellation_token=token,
        after_publish_hook=on_after_publish,
    )
sys.exit(EXIT_SUCCESS)
"""
    p_after = subprocess.Popen([sys.executable, "-c", script_after])
    try:
        _wait_for_file(ready_after)
        os.kill(p_after.pid, signal.SIGTERM)
        rc_after = p_after.wait(timeout=10)
    finally:
        if p_after.poll() is None:
            p_after.kill()

    assert rc_after == EXIT_SUCCESS
    assert validate_published_analysis_package(
        out_root / "term-after-pub", expected_analysis_id="term-after-pub"
    )
    st_after = json.loads(
        (out_root / ".ops" / "status" / "term-after-pub.status.json").read_text(encoding="utf-8")
    )
    assert st_after["operational_state"] == LifecycleState.COMPLETED_AFTER_CANCEL_SIGNAL.value
    assert st_after["scientific_outcome"] == "CANDIDATE"
    assert st_after["published_package_dir"] == "term-after-pub"


def test_sigkill_between_marker_removal_and_rename_is_safely_recovered(
    tmp_path: Path,
    cu8_encoder: Callable[[np.ndarray], bytes],
    capture_v1_session_writer: Callable[..., Path],
) -> None:
    """Cenário 5: SIGKILL na janela entre remoção dos marcadores internos do staging e rename."""
    sess_dir = _make_dev_session(
        tmp_path, cu8_encoder, capture_v1_session_writer, name="dev_marker_win", seed=30_065_003
    )
    out_root = tmp_path / "analyses"
    ready_flag = tmp_path / "markers_removed.ready"

    script = f"""
import time
from pathlib import Path
from spaceghost_spectrum.orchestration import execute_managed_scientific_analysis

def on_markers_removed(staging_dir):
    Path({str(ready_flag)!r}).write_text(staging_dir.name, encoding="utf-8")
    while True:
        time.sleep(0.05)

execute_managed_scientific_analysis(
    Path({str(sess_dir)!r}),
    Path({str(out_root)!r}),
    analysis_id="kill-marker-window",
    after_markers_removed_hook=on_markers_removed,
)
"""
    proc = subprocess.Popen([sys.executable, "-c", script])
    try:
        _wait_for_file(ready_flag)
        staging_name = ready_flag.read_text(encoding="utf-8").strip()
        os.kill(proc.pid, signal.SIGKILL)
        proc.wait(timeout=10)
    finally:
        if proc.poll() is None:
            proc.kill()

    staging_path = out_root / staging_name
    assert staging_path.is_dir()
    assert not (staging_path / STAGING_OWNER_FILE).exists()
    assert not (staging_path / STAGING_LOCK_FILE).exists()
    assert not (out_root / "kill-marker-window").exists()

    # Status registrou staging_dir_name -> reconciliação prova propriedade e remove staging órfão
    rep = reconcile_abandoned_analyses(out_root, _validator)
    assert rep.reconciled_failed == ("kill-marker-window",)
    assert staging_name in rep.removed_abandoned_staging
    assert not staging_path.exists()
    assert not (out_root / "kill-marker-window").exists()

    st = json.loads(
        (out_root / ".ops" / "status" / "kill-marker-window.status.json").read_text(
            encoding="utf-8"
        )
    )
    assert st["operational_state"] == LifecycleState.FAILED.value
    assert st["reason"].startswith("abrupt_interruption_before_publish")
    assert st["staging_dir_name"] is None


def test_simulated_io_fsync_and_status_persistence_failures(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    cu8_encoder: Callable[[np.ndarray], bytes],
    capture_v1_session_writer: Callable[..., Path],
) -> None:
    """Cenários 6 e 7: falhas de I/O/fsync durante e após publicação e falha no status."""
    sess_dir = _make_dev_session(
        tmp_path, cu8_encoder, capture_v1_session_writer, name="dev_io_err", seed=30_065_004
    )
    out_root = tmp_path / "analyses"

    # 6a. Falha de fsync durante exportação (antes do rename) -> nenhum pacote publicado
    def boom_file_fsync(path: Path) -> None:
        raise OSError("Simulated fsync failure on staging file")

    monkeypatch.setattr(analysis_package, "_fsync_file", boom_file_fsync)
    with pytest.raises(OSError, match="Simulated fsync failure"):
        execute_managed_scientific_analysis(sess_dir, out_root, analysis_id="io-pre-rename")
    assert not (out_root / "io-pre-rename").exists()
    assert not any(p.name.startswith(".staging-") for p in out_root.iterdir())
    st_pre = json.loads(
        (out_root / ".ops" / "status" / "io-pre-rename.status.json").read_text(encoding="utf-8")
    )
    assert st_pre["operational_state"] == LifecycleState.FAILED.value
    monkeypatch.undo()

    # 6b. Falha de fsync_directory APÓS o rename -> pacote preservado e reconciliado COMPLETED
    orig_fsync_dir = analysis_package.fsync_directory

    def boom_root_fsync(path: Path) -> None:
        if path.resolve() == out_root.resolve():
            raise OSError("Simulated post-rename root fsync failure")
        orig_fsync_dir(path)

    monkeypatch.setattr(analysis_package, "fsync_directory", boom_root_fsync)
    with pytest.raises(OSError, match="Simulated post-rename root fsync failure"):
        execute_managed_scientific_analysis(sess_dir, out_root, analysis_id="io-post-rename")
    monkeypatch.undo()

    # Pacote final íntegro preservado e status reconciliado como COMPLETED (não CANCEL)
    manifest = validate_published_analysis_package(
        out_root / "io-post-rename", expected_analysis_id="io-post-rename"
    )
    assert manifest["scientific_outcome"] == "CANDIDATE"
    st_post = json.loads(
        (out_root / ".ops" / "status" / "io-post-rename.status.json").read_text(encoding="utf-8")
    )
    assert st_post["operational_state"] == LifecycleState.COMPLETED.value
    assert st_post["scientific_outcome"] == "CANDIDATE"
    assert "post_publish_error" in st_post["reason"]

    # 7. Falha durante persistência do status terminal (após rename) -> pacote íntegro preservado
    orig_persist = LifecycleTracker._persist

    def fail_on_completed(self: LifecycleTracker) -> None:
        if self.state in (LifecycleState.COMPLETED, LifecycleState.COMPLETED_AFTER_CANCEL_SIGNAL):
            raise OSError("Simulated status persistence failure")
        orig_persist(self)

    monkeypatch.setattr(LifecycleTracker, "_persist", fail_on_completed)
    with pytest.raises(OSError, match="Simulated status persistence failure"):
        execute_managed_scientific_analysis(sess_dir, out_root, analysis_id="io-status-persist")
    monkeypatch.undo()

    # Nenhum arquivo .tmp vazado em .ops/status e pacote publicado permanece íntegro
    assert not list((out_root / ".ops" / "status").glob("*.tmp"))
    validate_published_analysis_package(
        out_root / "io-status-persist", expected_analysis_id="io-status-persist"
    )
    # Reconciliação posterior promove o status abandonado para COMPLETED
    rep = reconcile_abandoned_analyses(out_root, _validator, target_analysis_id="io-status-persist")
    assert rep.reconciled_completed == ("io-status-persist",)
    st_rec = json.loads(
        (out_root / ".ops" / "status" / "io-status-persist.status.json").read_text(
            encoding="utf-8"
        )
    )
    assert st_rec["operational_state"] == LifecycleState.COMPLETED.value
    assert st_rec["scientific_outcome"] == "CANDIDATE"


def test_reconciliation_rejects_corrupted_published_package_without_deleting_it(
    tmp_path: Path,
    cu8_encoder: Callable[[np.ndarray], bytes],
    capture_v1_session_writer: Callable[..., Path],
) -> None:
    """Cenário 8: pacote com SHA-256 adulterado nunca é marcado COMPLETED nem removido."""
    sess_dir = _make_dev_session(
        tmp_path, cu8_encoder, capture_v1_session_writer, name="dev_corrupt_pkg", seed=30_065_005
    )
    out_root = tmp_path / "analyses"
    execute_managed_scientific_analysis(sess_dir, out_root, analysis_id="pkg-corrupt")

    # Simula interrupção com status não terminal + corrupção pós-publicação em spectrum.csv
    status_path = out_root / ".ops" / "status" / "pkg-corrupt.status.json"
    st = json.loads(status_path.read_text(encoding="utf-8"))
    st["operational_state"] = LifecycleState.PUBLISHING.value
    st["scientific_outcome"] = None
    status_path.write_text(json.dumps(st, indent=2) + "\n", encoding="utf-8")

    spec_csv = out_root / "pkg-corrupt" / "spectrum.csv"
    spec_csv.write_text(spec_csv.read_text(encoding="utf-8") + "corrupted\n", encoding="utf-8")

    rep = reconcile_abandoned_analyses(out_root, _validator)
    assert rep.reconciled_completed == ()
    assert rep.reconciled_failed == ("pkg-corrupt",)
    # Diretório final nunca é removido nem sobrescrito pela reconciliação
    assert (out_root / "pkg-corrupt" / "analysis-manifest.json").is_file()

    st_after = json.loads(status_path.read_text(encoding="utf-8"))
    assert st_after["operational_state"] == LifecycleState.FAILED.value
    assert "invalid_published_package_on_reconciliation" in st_after["reason"]


def test_concurrency_between_reconciliation_recovery_and_active_publication(
    tmp_path: Path,
    cu8_encoder: Callable[[np.ndarray], bytes],
    capture_v1_session_writer: Callable[..., Path],
) -> None:
    """Cenários 9 e 10: concorrência entre reconciliação/recuperação e publicação ativa."""
    sess_dir = _make_dev_session(
        tmp_path, cu8_encoder, capture_v1_session_writer, name="dev_conc_rec", seed=30_065_006
    )
    out_root = tmp_path / "analyses"
    ready_flag = tmp_path / "active_pub.ready"
    go_flag = tmp_path / "active_pub.go"

    script = f"""
import time
from pathlib import Path
from spaceghost_spectrum.orchestration import execute_managed_scientific_analysis

def on_before_publish(_staging_dir):
    Path({str(ready_flag)!r}).write_text("holding", encoding="utf-8")
    deadline = time.monotonic() + 10.0
    while not Path({str(go_flag)!r}).exists() and time.monotonic() < deadline:
        time.sleep(0.01)

execute_managed_scientific_analysis(
    Path({str(sess_dir)!r}),
    Path({str(out_root)!r}),
    analysis_id="active-pub",
    before_publish_hook=on_before_publish,
)
"""
    proc = subprocess.Popen([sys.executable, "-c", script])
    try:
        _wait_for_file(ready_flag)

        # Enquanto o processo filho detém lock e staging, reconciliação e recuperação preservam tudo
        rec_rep = reconcile_abandoned_analyses(out_root, _validator)
        assert rec_rep.skipped_active == ("active-pub",)
        assert rec_rep.reconciled_completed == ()
        assert rec_rep.reconciled_failed == ()
        assert rec_rep.removed_abandoned_staging == ()

        stg_rep = recover_abandoned_staging(out_root)
        assert len(stg_rep.skipped_active) == 1
        assert stg_rep.removed_abandoned == ()

        # Libera publicação e confirma sucesso integral
        go_flag.write_text("go", encoding="utf-8")
        rc = proc.wait(timeout=10)
        assert rc == 0
    finally:
        if proc.poll() is None:
            proc.kill()

    validate_published_analysis_package(out_root / "active-pub", expected_analysis_id="active-pub")
    st_final = json.loads(
        (out_root / ".ops" / "status" / "active-pub.status.json").read_text(encoding="utf-8")
    )
    assert st_final["operational_state"] == LifecycleState.COMPLETED.value
    assert st_final["staging_dir_name"] is None
    assert lifecycle.fsync_directory(out_root) is None
