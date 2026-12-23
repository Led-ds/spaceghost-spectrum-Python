"""Testes de aceite do experimento SG-001 (avaliador separado do detector)."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from spaceghost_spectrum.cli import main
from spaceghost_spectrum.export import validate_spectrum_v1_payload
from spaceghost_spectrum.orchestration import SG001_DEFAULT_SEED, run_sg001_suite

# Frequências esperadas mantidas exclusivamente no avaliador de testes.
EXPECTED_OFFSETS_HZ: dict[str, float | None] = {
    "tone_pos_2000hz": 2_000.0,
    "tone_neg_2000hz": -2_000.0,
    "noise_only": None,
}


def test_sg001_acceptance_recovers_tones_and_rejects_noise_control() -> None:
    results = run_sg001_suite(seed=SG001_DEFAULT_SEED)
    by_case = {res.spec.case_id: res for res in results}
    assert set(by_case.keys()) == set(EXPECTED_OFFSETS_HZ.keys())

    for case_id, expected_hz in EXPECTED_OFFSETS_HZ.items():
        res = by_case[case_id]
        bin_width_hz = res.spectrum.frequency_resolution_hz
        assert bin_width_hz == 62.5

        if expected_hz is None:
            assert not res.detection.detected
            assert res.detection.candidate_offset_hz is None
        else:
            assert res.detection.detected
            assert res.detection.candidate_offset_hz is not None
            error_hz = abs(res.detection.candidate_offset_hz - expected_hz)
            assert error_hz <= bin_width_hz


def test_sg001_reproducibility_with_same_seed() -> None:
    run_a = run_sg001_suite(seed=SG001_DEFAULT_SEED)
    run_b = run_sg001_suite(seed=SG001_DEFAULT_SEED)

    for res_a, res_b in zip(run_a, run_b, strict=True):
        assert np.array_equal(res_a.signal.iq_samples, res_b.signal.iq_samples)
        assert np.array_equal(res_a.spectrum.offset_hz, res_b.spectrum.offset_hz)
        assert np.array_equal(res_a.spectrum.power_linear, res_b.spectrum.power_linear)
        assert np.array_equal(res_a.spectrum.power_db_relative, res_b.spectrum.power_db_relative)
        assert res_a.detection == res_b.detection


def test_cli_sg001_end_to_end(tmp_path: Path) -> None:
    exit_code = main(["sg001", "--output-dir", str(tmp_path)])
    assert exit_code == 0

    for case_id in EXPECTED_OFFSETS_HZ:
        case_dir = tmp_path / case_id
        spectrum_json = case_dir / "spectrum.json"
        assert spectrum_json.exists()
        assert (case_dir / "raw_iq_samples.npz").exists()
        assert (case_dir / "experiment_metadata.json").exists()

        payload = json.loads(spectrum_json.read_text(encoding="utf-8"))
        validate_spectrum_v1_payload(payload)

    png_path = tmp_path / "sg001_comparison.png"
    assert png_path.exists()
    assert png_path.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
