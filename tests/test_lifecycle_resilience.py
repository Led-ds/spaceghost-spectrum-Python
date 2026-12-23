"""Testes obrigatórios do incremento SG-004.2: ciclo de vida, cancelamento, lock e recuperação."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pytest

from spaceghost_spectrum.analysis_package import publish_analysis_package
from spaceghost_spectrum.cli import main
from spaceghost_spectrum.lifecycle import (
    EXIT_CANCELLED,
    EXIT_INPUT_OR_CONFLICT_ERROR,
    EXIT_INTEGRITY_OR_IO_ERROR,
    EXIT_SUCCESS,
    STAGING_LOCK_FILE,
    STAGING_OWNER_FILE,
    AnalysisCancelledError,
    AnalysisConcurrencyError,
    AnalysisLock,
    CancellationToken,
    LifecycleState,
    recover_abandoned_staging,
)
from spaceghost_spectrum.orchestration import (
    execute_managed_scientific_analysis,
    run_scientific_analysis_on_samples,
)
from spaceghost_spectrum.simulation import (
    BroadProfileSpec,
    SyntheticScenarioConfig,
    generate_synthetic_scenario,
)


def _make_dev_multi_segment_session(
    tmp_path: Path,
    cu8_encoder: Callable[[np.ndarray], bytes],
    capture_v1_session_writer: Callable[..., Path],
    *,
    name: str = "dev_sess",
    seed: int = 30_060_001,
    with_signal: bool = True,
) -> Path:
    sim = generate_synthetic_scenario(
        SyntheticScenarioConfig(
            scenario_id=name,
            sample_rate_hz=16_000.0,
            num_samples=32 * 256,
            seed=seed,
            noise_power=0.04,
            broad_profile=(
                BroadProfileSpec(center_offset_hz=-1_500.0, fwhm_hz=500.0, peak_excess_ratio=4.0)
                if with_signal
                else None
            ),
        )
    )
    return capture_v1_session_writer(
        tmp_path / name,
        cu8_encoder(sim.iq_samples),
        segment_sample_counts=[2_000, 3_000, 32 * 256 - 5_000],
        session_id=name,
        sample_rate_hz=16_000.0,
        description="Sessao sintetica DEV para testes SG-004.2",
    )


def test_completed_lifecycle_reprocessing_and_raw_data_preservation(
    tmp_path: Path,
    cu8_encoder: Callable[[np.ndarray], bytes],
    capture_v1_session_writer: Callable[..., Path],
) -> None:
    """Testa ciclo completo, preservação dos dados brutos e reprocessamento rastreável."""
    sess_dir = _make_dev_multi_segment_session(
        tmp_path, cu8_encoder, capture_v1_session_writer, name="dev_lc_01", seed=30_060_001
    )
    before_raw = {p.name: p.read_bytes() for p in sess_dir.iterdir() if p.is_file()}
    out_root = tmp_path / "analyses"

    # 1. Execução original via CLI
    rc1 = main(
        [
            "analyze-scientific",
            "--session-dir",
            str(sess_dir),
            "--output-dir",
            str(out_root),
            "--analysis-id",
            "run-001",
        ]
    )
    assert rc1 == EXIT_SUCCESS
    status1 = json.loads((out_root / ".ops" / "status" / "run-001.status.json").read_text())
    assert status1["operational_state"] == LifecycleState.COMPLETED.value
    assert status1["scientific_outcome"] == "CANDIDATE"
    assert status1["progress"]["fraction"] == 1.0
    assert status1["published_package_dir"] == "run-001"
    orig_manifest = (out_root / "run-001" / "analysis-manifest.json").read_bytes()

    # 2. Tentativa com o mesmo ID deve falhar (EXIT 2) preservando pacote anterior
    rc_dup = main(
        [
            "analyze-scientific",
            "--session-dir",
            str(sess_dir),
            "--output-dir",
            str(out_root),
            "--analysis-id",
            "run-001",
        ]
    )
    assert rc_dup == EXIT_INPUT_OR_CONFLICT_ERROR
    assert (out_root / "run-001" / "analysis-manifest.json").read_bytes() == orig_manifest

    # 3. Reprocessamento com novo ID e --reprocess-of preserva run-001 intacto
    rc2 = main(
        [
            "analyze-scientific",
            "--session-dir",
            str(sess_dir),
            "--output-dir",
            str(out_root),
            "--analysis-id",
            "run-002",
            "--reprocess-of",
            "run-001",
            "--overlap-samples",
            "128",
        ]
    )
    assert rc2 == EXIT_SUCCESS
    status2 = json.loads((out_root / ".ops" / "status" / "run-002.status.json").read_text())
    assert status2["parent_analysis_id"] == "run-001"
    assert status2["operational_state"] == LifecycleState.COMPLETED.value
    assert (out_root / "run-001" / "analysis-manifest.json").read_bytes() == orig_manifest

    # 4. Dados brutos da sessão permanecem intactos
    after_raw = {p.name: p.read_bytes() for p in sess_dir.iterdir() if p.is_file()}
    assert before_raw == after_raw


def test_cooperative_cancellation_across_phases_and_post_publish_reconciliation(
    tmp_path: Path,
    cu8_encoder: Callable[[np.ndarray], bytes],
    capture_v1_session_writer: Callable[..., Path],
) -> None:
    """Testa cancelamento antes do processamento, na leitura, na exportação e pós-publicação."""
    sess_dir = _make_dev_multi_segment_session(
        tmp_path, cu8_encoder, capture_v1_session_writer, name="dev_cancel", seed=30_060_002
    )
    out_root = tmp_path / "analyses"

    # A. Cancelamento antes do processamento (token pré-cancelado)
    tok_pre = CancellationToken()
    tok_pre.cancel("user_pre_cancel")
    with pytest.raises(AnalysisCancelledError):
        execute_managed_scientific_analysis(
            sess_dir, out_root, analysis_id="cancel-pre", cancellation_token=tok_pre
        )
    assert not (out_root / "cancel-pre").exists()
    st_pre = json.loads((out_root / ".ops" / "status" / "cancel-pre.status.json").read_text())
    assert st_pre["operational_state"] == LifecycleState.CANCELLED.value

    # B. Cancelamento durante a exportação / antes da publicação (via before_publish_hook)
    sim = generate_synthetic_scenario(
        SyntheticScenarioConfig("dev_exp_cancel", 16_000.0, 32 * 256, 30_060_003, noise_power=0.04)
    )
    sci_res = run_scientific_analysis_on_samples(
        sim.iq_samples, sample_rate_hz=16_000.0, session_id="dev-s", analysis_id="cancel-pre-pub"
    )
    tok_pub = CancellationToken()
    with pytest.raises(AnalysisCancelledError):
        publish_analysis_package(
            sci_res,
            out_root,
            cancellation_token=tok_pub,
            before_publish_hook=lambda _s: tok_pub.cancel("signal_before_rename"),
        )
    assert not (out_root / "cancel-pre-pub").exists()
    assert list(out_root.glob(".tmp-analysis-cancel-pre-pub-*")) == []

    # C. Sinal de cancelamento após o ponto definitivo de publicação preserva o pacote!
    sci_res2 = run_scientific_analysis_on_samples(
        sim.iq_samples, sample_rate_hz=16_000.0, session_id="dev-s", analysis_id="cancel-post-pub"
    )
    tok_post = CancellationToken()
    pkg = publish_analysis_package(
        sci_res2,
        out_root,
        cancellation_token=tok_post,
        after_publish_hook=lambda _f: tok_post.cancel("signal_after_rename"),
    )
    assert pkg.manifest_path.is_file()
    assert tok_post.is_cancelled


def test_real_subprocess_sigterm_cancellation_and_sigkill_staging_recovery(
    tmp_path: Path,
    cu8_encoder: Callable[[np.ndarray], bytes],
    capture_v1_session_writer: Callable[..., Path],
) -> None:
    """Usa subprocessos reais para validar SIGTERM cooperativo e recuperação após SIGKILL."""
    sess_dir = _make_dev_multi_segment_session(
        tmp_path, cu8_encoder, capture_v1_session_writer, name="dev_sig", seed=30_060_004
    )
    out_root = tmp_path / "analyses"
    out_root.mkdir(parents=True, exist_ok=True)
    ready_file = tmp_path / "ready.flag"

    # 1. Subprocesso recebe SIGTERM cooperativo durante leitura incremental (sincronizado por flag)
    script_sigterm = f"""
import sys, time
from pathlib import Path
from spaceghost_spectrum.cli import main
from spaceghost_spectrum import iq_input

orig_decode = iq_input.decode_cu8_bytes
signaled = False
def slow_decode(*args, **kwargs):
    global signaled
    if not signaled:
        Path({str(ready_file)!r}).write_text("ready")
        signaled = True
        time.sleep(0.4)
    return orig_decode(*args, **kwargs)

iq_input.decode_cu8_bytes = slow_decode
sys.exit(main([
    "analyze-scientific",
    "--session-dir", {str(sess_dir)!r},
    "--output-dir", {str(out_root)!r},
    "--analysis-id", "subproc-sigterm",
    "--chunk-bytes", "512",
]))
"""
    proc = subprocess.Popen([sys.executable, "-c", script_sigterm])
    for _ in range(100):
        if ready_file.exists():
            break
        os.sched_yield()
        subprocess.run([sys.executable, "-c", "import time; time.sleep(0.02)"], check=True)
    assert ready_file.exists()
    proc.send_signal(signal.SIGTERM)
    rc = proc.wait(timeout=10)
    assert rc == EXIT_CANCELLED
    assert not (out_root / "subproc-sigterm").exists()

    # 2. Subprocesso sofre SIGKILL antes do rename -> deixa staging abandonado -> recover limpa
    kill_ready = tmp_path / "kill_ready.flag"
    script_sigkill = f"""
import time
from pathlib import Path
from spaceghost_spectrum.analysis_package import publish_analysis_package
from spaceghost_spectrum.orchestration import run_scientific_analysis_on_iq_session

res = run_scientific_analysis_on_iq_session(Path({str(sess_dir)!r}), analysis_id="killed-run")
def hold(_staging):
    Path({str(kill_ready)!r}).write_text("in_staging")
    time.sleep(30)

publish_analysis_package(res, Path({str(out_root)!r}), before_publish_hook=hold)
"""
    proc_kill = subprocess.Popen([sys.executable, "-c", script_sigkill])
    for _ in range(150):
        if kill_ready.exists():
            break
        subprocess.run([sys.executable, "-c", "import time; time.sleep(0.02)"], check=True)
    assert kill_ready.exists()
    proc_kill.send_signal(signal.SIGKILL)
    proc_kill.wait(timeout=10)

    assert not (out_root / "killed-run").exists()
    assert len(list(out_root.glob(".tmp-analysis-killed-run-*"))) == 1

    # Recuperação remove o staging comprovadamente abandonado
    report = recover_abandoned_staging(out_root, target_analysis_id="killed-run")
    assert len(report.removed_abandoned) == 1
    assert list(out_root.glob(".tmp-analysis-killed-run-*")) == []


def test_staging_recovery_preserves_active_prefix_collisions_and_unproven_dirs(
    tmp_path: Path,
) -> None:
    """Garante preservação de staging ativo, proteção contra colisão de prefixo e não comprovado."""
    out_root = tmp_path / "analyses"
    out_root.mkdir()

    # Staging ativo de 'run-1' (lock detido por este processo)
    active_dir = out_root / ".tmp-analysis-run-1-abcdef012345"
    active_dir.mkdir()
    (active_dir / STAGING_OWNER_FILE).write_text(
        json.dumps({"analysis_id": "run-1", "run_token": "tok-live"})
    )
    import fcntl

    active_fd = os.open(str(active_dir / STAGING_LOCK_FILE), os.O_CREAT | os.O_RDWR, 0o644)
    fcntl.flock(active_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

    # Staging abandonado de 'run-1-extra' (prefixo semelhante! não pode ser removido por 'run-1')
    other_dir = out_root / ".tmp-analysis-run-1-extra-123456789abc"
    other_dir.mkdir()
    (other_dir / STAGING_OWNER_FILE).write_text(
        json.dumps({"analysis_id": "run-1-extra", "run_token": "tok-other"})
    )
    (other_dir / STAGING_LOCK_FILE).write_bytes(b"")

    # Staging sem marcador de propriedade (não comprovado -> deve ser preservado!)
    unproven_dir = out_root / ".tmp-analysis-run-1-999999999999"
    unproven_dir.mkdir()

    try:
        rep = recover_abandoned_staging(out_root, target_analysis_id="run-1")
        assert rep.removed_abandoned == ()
        assert active_dir.name in rep.skipped_active
        assert other_dir.name in rep.skipped_other_analysis
        assert unproven_dir.name in rep.skipped_unproven_ownership
        assert active_dir.exists()
        assert other_dir.exists()
        assert unproven_dir.exists()
    finally:
        fcntl.flock(active_fd, fcntl.LOCK_UN)
        os.close(active_fd)


def test_concurrent_processes_same_analysis_id_and_empty_dir_protection(
    tmp_path: Path,
    cu8_encoder: Callable[[np.ndarray], bytes],
    capture_v1_session_writer: Callable[..., Path],
) -> None:
    """Duas execuções concorrentes com mesmo analysis_id são serializadas/bloqueadas por flock."""
    out_root = tmp_path / "analyses"
    out_root.mkdir()

    # 1. Processo filho segura o lock de 'race-id'; processo pai tenta adquirir e é rejeitado
    lock_ready = tmp_path / "lock_ready.flag"
    holder_script = f"""
import time
from pathlib import Path
from spaceghost_spectrum.lifecycle import AnalysisLock

with AnalysisLock(Path({str(out_root)!r}), "race-id", "holder-token"):
    Path({str(lock_ready)!r}).write_text("locked")
    time.sleep(5)
"""
    holder = subprocess.Popen([sys.executable, "-c", holder_script])
    try:
        for _ in range(100):
            if lock_ready.exists():
                break
            subprocess.run([sys.executable, "-c", "import time; time.sleep(0.02)"], check=True)
        assert lock_ready.exists()

        with (
            pytest.raises(AnalysisConcurrencyError),
            AnalysisLock(out_root, "race-id", "contender-token"),
        ):
            pass
    finally:
        holder.terminate()
        holder.wait(timeout=5)

    # 2. Diretório vazio preexistente no destino NÃO é sobrescrito
    empty_target = out_root / "preexisting-empty"
    empty_target.mkdir()
    sess_dir = _make_dev_multi_segment_session(
        tmp_path, cu8_encoder, capture_v1_session_writer, name="dev_empty_prot", seed=30_060_005
    )
    rc = main(
        [
            "analyze-scientific",
            "--session-dir",
            str(sess_dir),
            "--output-dir",
            str(out_root),
            "--analysis-id",
            "preexisting-empty",
        ]
    )
    assert rc == EXIT_INPUT_OR_CONFLICT_ERROR
    assert list(empty_target.iterdir()) == []


def test_input_integrity_failure_returns_exit_3_and_records_failed_state(
    tmp_path: Path,
    cu8_encoder: Callable[[np.ndarray], bytes],
    capture_v1_session_writer: Callable[..., Path],
) -> None:
    """Corrupção de entrada retorna EXIT_INTEGRITY_OR_IO_ERROR (3) sem publicar pacote."""
    sess_dir = _make_dev_multi_segment_session(
        tmp_path, cu8_encoder, capture_v1_session_writer, name="dev_bad_hash", seed=30_060_006
    )
    seg0 = sess_dir / "segment_0000.sigmf-data"
    raw = bytearray(seg0.read_bytes())
    raw[0] ^= 0xFF
    seg0.write_bytes(bytes(raw))

    out_root = tmp_path / "analyses"
    rc = main(
        [
            "analyze-scientific",
            "--session-dir",
            str(sess_dir),
            "--output-dir",
            str(out_root),
            "--analysis-id",
            "corrupt-run",
        ]
    )
    assert rc == EXIT_INTEGRITY_OR_IO_ERROR
    assert not (out_root / "corrupt-run").exists()
    st = json.loads((out_root / ".ops" / "status" / "corrupt-run.status.json").read_text())
    assert st["operational_state"] == LifecycleState.FAILED.value
