"""Testes obrigatórios do incremento SG-004.1: pacote científico analysis/1 e publicação atômica."""

from __future__ import annotations

import csv
import hashlib
import json
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pytest

from spaceghost_spectrum import analysis_package
from spaceghost_spectrum.analysis_package import (
    SCHEMA_VERSION_ANALYSIS_V1,
    publish_analysis_package,
    validate_analysis_manifest_v1,
    validate_candidates_v1_payload,
    validate_quality_v1_payload,
)
from spaceghost_spectrum.cli import main
from spaceghost_spectrum.orchestration import (
    run_scientific_analysis_on_iq_session,
    run_scientific_analysis_on_samples,
)
from spaceghost_spectrum.simulation import (
    BroadProfileSpec,
    SyntheticScenarioConfig,
    generate_synthetic_scenario,
)


def test_analysis_v1_capture_v1_multi_segment_candidate_and_sha256_integrity(
    tmp_path: Path,
    cu8_encoder: Callable[[np.ndarray], bytes],
    capture_v1_session_writer: Callable[..., Path],
) -> None:
    """Valida pacote analysis/1 completo sobre sessão capture/1 multissegmento (semente DEV)."""
    sim = generate_synthetic_scenario(
        SyntheticScenarioConfig(
            scenario_id="dev_sg0041_multi",
            sample_rate_hz=16_000.0,
            num_samples=32 * 256,
            seed=30_070_001,
            noise_power=0.04,
            broad_profile=BroadProfileSpec(
                center_offset_hz=-1_500.0, fwhm_hz=500.0, peak_excess_ratio=4.0
            ),
        )
    )
    sess_dir = capture_v1_session_writer(
        tmp_path / "sess_multi",
        cu8_encoder(sim.iq_samples),
        segment_sample_counts=[2_000, 3_111, 32 * 256 - 5_111],
        session_id="dev-cap1-multi-001",
        sample_rate_hz=16_000.0,
        center_frequency_hz=None,
        description="Sessao sintetica DEV para teste analysis/1",
    )

    res = run_scientific_analysis_on_iq_session(
        sess_dir, analysis_id="sg0041-multi-001", fft_size=256
    )
    pkg = publish_analysis_package(res, tmp_path / "analyses")

    assert pkg.manifest_path.is_file()
    assert pkg.spectrum_csv_path.is_file()
    assert pkg.quality_json_path.is_file()
    assert pkg.candidates_json_path.is_file()

    # Valida manifesto e hashes SHA-256 de cada produto em disco
    manifest = json.loads(pkg.manifest_path.read_text(encoding="utf-8"))
    validate_analysis_manifest_v1(manifest)
    assert manifest["schema_version"] == SCHEMA_VERSION_ANALYSIS_V1
    assert manifest["scientific_outcome"] == "CANDIDATE"
    assert manifest["provenance"]["input_contract_version"] == "capture/1"
    assert manifest["provenance"]["scientific_origin"] == "synthetic"
    assert manifest["provenance"]["segment_count"] == 3
    assert manifest["references"]["center_frequency_hz"] is None
    assert manifest["references"]["frequency_axis_kind"] == "relative_baseband_hz"
    assert manifest["references"]["frequency_reference"] == "UNKNOWN"
    assert manifest["parameters"]["units"] == "normalized_iq_power_per_hz"

    for art in manifest["artifacts"]:
        art_path = pkg.package_dir / art["path"]
        assert art_path.is_file()
        assert hashlib.sha256(art_path.read_bytes()).hexdigest() == art["sha256"]
        assert art_path.stat().st_size == art["byte_count"]

    # Valida quality.json e candidates.json
    quality = json.loads(pkg.quality_json_path.read_text(encoding="utf-8"))
    validate_quality_v1_payload(quality)
    assert quality["scientific_outcome"] == "CANDIDATE"

    cands = json.loads(pkg.candidates_json_path.read_text(encoding="utf-8"))
    validate_candidates_v1_payload(cands)
    assert cands["candidate_count"] >= 1
    assert "SYNTHETIC_DATA_NOT_HI_OBSERVATION" in cands["candidates"][0]["flags"]

    # Valida spectrum.csv (cabeçalho versionado, 256 linhas, valores finitos)
    csv_lines = pkg.spectrum_csv_path.read_text(encoding="utf-8").splitlines()
    assert csv_lines[0].startswith("# schema=spectrum_csv/1 ")
    assert "units=normalized_iq_power_per_hz" in csv_lines[0]
    rows = list(csv.DictReader(csv_lines[1:]))
    assert len(rows) == 256
    assert all(np.isfinite(float(r["spectral_value"])) for r in rows)


def test_analysis_v1_provisional_input_no_candidate_and_cli_execution(
    tmp_path: Path,
    cu8_encoder: Callable[[np.ndarray], bytes],
    herculoids_session_writer: Callable[..., Path],
) -> None:
    """Valida entrada 0.1.0-provisional (NO_CANDIDATE) e subcomando CLI analyze-scientific."""
    sim = generate_synthetic_scenario(
        SyntheticScenarioConfig(
            scenario_id="dev_sg0041_neg",
            sample_rate_hz=16_000.0,
            num_samples=32 * 256,
            seed=30_070_002,
            noise_power=0.04,
        )
    )
    sess_dir = herculoids_session_writer(
        tmp_path / "sess_prov",
        cu8_encoder(sim.iq_samples),
        session_id="dev-prov-neg-001",
        sample_rate_hz=16_000.0,
        center_frequency_hz=1_420_405_751.77,
    )
    out_root = tmp_path / "cli_analyses"
    code = main(
        [
            "analyze-scientific",
            "--session-dir",
            str(sess_dir),
            "--output-dir",
            str(out_root),
            "--analysis-id",
            "cli-prov-001",
        ]
    )
    assert code == 0

    manifest = json.loads((out_root / "cli-prov-001" / "analysis-manifest.json").read_text())
    validate_analysis_manifest_v1(manifest)
    assert manifest["scientific_outcome"] == "NO_CANDIDATE"
    assert manifest["provenance"]["input_contract_version"] == "0.1.0-provisional"
    assert manifest["references"]["center_frequency_hz"] == 1_420_405_751.77
    assert manifest["references"]["frequency_axis_kind"] == "absolute_observed_hz"

    cands = json.loads((out_root / "cli-prov-001" / "candidates.json").read_text())
    assert cands["candidate_count"] == 0
    assert cands["candidates"] == []


def test_analysis_v1_inconclusive_never_publishes_candidates(tmp_path: Path) -> None:
    """Sinal nulo/comprometido resulta em INCONCLUSIVE com lista de candidatos vazia."""
    zeros = np.zeros(32 * 256, dtype=np.complex128)
    res = run_scientific_analysis_on_samples(
        zeros,
        sample_rate_hz=16_000.0,
        session_id="dev-zeros-001",
        analysis_id="inconclusive-001",
    )
    pkg = publish_analysis_package(res, tmp_path / "analyses")

    manifest = json.loads(pkg.manifest_path.read_text(encoding="utf-8"))
    assert manifest["scientific_outcome"] == "INCONCLUSIVE"
    assert manifest["operational_status"] == "FAILED"
    assert manifest["result"]["candidate_count"] == 0

    quality = json.loads(pkg.quality_json_path.read_text(encoding="utf-8"))
    assert not quality["is_scientifically_valid"]
    assert len(quality["inconclusive_reasons"]) >= 1

    cands = json.loads(pkg.candidates_json_path.read_text(encoding="utf-8"))
    assert cands["candidates"] == []


def test_atomic_publication_prevents_overwrite_and_cleans_staging_on_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Garante proteção contra colisão de IDs e limpeza de staging sem publicação parcial."""
    sim = generate_synthetic_scenario(
        SyntheticScenarioConfig(
            scenario_id="dev_sg0041_atom",
            sample_rate_hz=16_000.0,
            num_samples=32 * 256,
            seed=30_070_003,
            noise_power=0.04,
        )
    )
    res = run_scientific_analysis_on_samples(
        sim.iq_samples,
        sample_rate_hz=16_000.0,
        session_id="dev-atom-001",
        analysis_id="fixed-id-001",
    )
    out_root = tmp_path / "analyses"
    pkg = publish_analysis_package(res, out_root)
    original_manifest = pkg.manifest_path.read_bytes()

    # 1. Colisão de analysis_id deve ser rejeitada preservando o pacote anterior intacto
    with pytest.raises(FileExistsError):
        publish_analysis_package(res, out_root)
    assert pkg.manifest_path.read_bytes() == original_manifest

    # 2. Falha durante a exportação não publica pacote parcial e remove staging
    res2 = run_scientific_analysis_on_samples(
        sim.iq_samples,
        sample_rate_hz=16_000.0,
        session_id="dev-atom-002",
        analysis_id="failing-id-002",
    )

    def _boom(*_args, **_kwargs) -> dict[str, object]:
        raise RuntimeError("Falha simulada durante exportação de candidates.json")

    monkeypatch.setattr(analysis_package, "build_candidates_v1_payload", _boom)
    with pytest.raises(RuntimeError, match="Falha simulada"):
        publish_analysis_package(res2, out_root)

    assert not (out_root / "failing-id-002").exists()
    leftover_tmp = list(out_root.glob(".tmp-analysis-*"))
    assert leftover_tmp == []
