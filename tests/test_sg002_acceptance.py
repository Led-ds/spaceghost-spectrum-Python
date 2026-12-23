"""Testes de aceite do incremento SG-002 (importação SigMF CU8 + motor DSP SG-001)."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import numpy as np

from spaceghost_spectrum.cli import main
from spaceghost_spectrum.export import build_spectrum_v1_payload, validate_spectrum_v1_payload
from spaceghost_spectrum.models import SimulationParams
from spaceghost_spectrum.orchestration import analyze_iq_session
from spaceghost_spectrum.simulation import generate_iq_samples


def _build_quantized_cu8_session(
    session_dir: Path,
    *,
    cu8_encoder: Callable[[np.ndarray], bytes],
    herculoids_session_writer: Callable[..., Path],
    session_id: str,
    tone_offset_hz: float | None,
    seed: int = 20260002,
    sample_rate_hz: float = 16_000.0,
    num_samples: int = 32 * 256,
    center_frequency_hz: float | None = 1_420_405_751.77,
) -> tuple[Path, bytes]:
    """Gera uma sessão fixture CU8 normalizada sem saturação excessiva em uint8."""
    sim = generate_iq_samples(
        SimulationParams(
            sample_rate_hz=sample_rate_hz,
            num_samples=num_samples,
            seed=seed,
            noise_power=0.04,  # sigma por eixo ~ 0.141 -> cabe com folga em [-1, 1]
            tone_offset_hz=tone_offset_hz,
            tone_amplitude=0.10 if tone_offset_hz is not None else 0.0,
        )
    )
    raw_bytes = cu8_encoder(sim.iq_samples)
    herculoids_session_writer(
        session_dir,
        raw_bytes,
        session_id=session_id,
        sample_rate_hz=sample_rate_hz,
        center_frequency_hz=center_frequency_hz,
        utc_start=None,
    )
    return session_dir, raw_bytes


def test_sg002_recovers_positive_and_negative_tones_from_cu8_sessions(
    tmp_path: Path,
    cu8_encoder: Callable[[np.ndarray], bytes],
    herculoids_session_writer: Callable[..., Path],
) -> None:
    # Frequências esperadas mantidas exclusivamente no avaliador de testes.
    expected_cases = [
        ("cu8_pos_2000hz", +2_000.0),
        ("cu8_neg_2000hz", -2_000.0),
    ]

    for session_id, expected_hz in expected_cases:
        sess_dir, _ = _build_quantized_cu8_session(
            tmp_path / session_id,
            cu8_encoder=cu8_encoder,
            herculoids_session_writer=herculoids_session_writer,
            session_id=session_id,
            tone_offset_hz=expected_hz,
        )
        result = analyze_iq_session(sess_dir, fft_size=256, threshold_db_relative=10.0)

        assert result.spectrum.frequency_resolution_hz == 62.5
        assert result.detection.detected
        assert result.detection.candidate_offset_hz is not None
        assert abs(result.detection.candidate_offset_hz - expected_hz) <= 62.5

        payload = build_spectrum_v1_payload(result)
        validate_spectrum_v1_payload(payload)
        assert payload["source_kind"] == "file_iq"
        assert payload["center_frequency_hz"] == 1_420_405_751.77


def test_sg002_recovers_off_bin_frequency_within_one_bin(
    tmp_path: Path,
    cu8_encoder: Callable[[np.ndarray], bytes],
    herculoids_session_writer: Callable[..., Path],
) -> None:
    """Tom exatamente entre dois bins (+2031,25 Hz, entre 2000,0 e 2062,5 Hz)."""
    expected_off_bin_hz = 2_031.25
    sess_dir, _ = _build_quantized_cu8_session(
        tmp_path / "cu8_off_bin",
        cu8_encoder=cu8_encoder,
        herculoids_session_writer=herculoids_session_writer,
        session_id="sg002-off-bin-2031hz",
        tone_offset_hz=expected_off_bin_hz,
    )
    result = analyze_iq_session(sess_dir, fft_size=256, threshold_db_relative=10.0)

    assert result.detection.detected
    assert result.detection.candidate_offset_hz is not None
    assert abs(result.detection.candidate_offset_hz - expected_off_bin_hz) <= (
        result.spectrum.frequency_resolution_hz
    )


def test_sg002_negative_control_cu8_produces_no_candidate(
    tmp_path: Path,
    cu8_encoder: Callable[[np.ndarray], bytes],
    herculoids_session_writer: Callable[..., Path],
) -> None:
    sess_dir, _ = _build_quantized_cu8_session(
        tmp_path / "cu8_noise_only",
        cu8_encoder=cu8_encoder,
        herculoids_session_writer=herculoids_session_writer,
        session_id="sg002-noise-only",
        tone_offset_hz=None,
        center_frequency_hz=None,
    )
    result = analyze_iq_session(sess_dir, fft_size=256, threshold_db_relative=10.0)

    assert not result.detection.detected
    assert result.detection.candidate_offset_hz is None

    payload = build_spectrum_v1_payload(result)
    validate_spectrum_v1_payload(payload)
    assert payload["candidate_offset_hz"] is None
    assert payload["center_frequency_hz"] is None


def test_sg002_cli_analyze_iq_preserves_source_files_and_validates_output(
    tmp_path: Path,
    cu8_encoder: Callable[[np.ndarray], bytes],
    herculoids_session_writer: Callable[..., Path],
) -> None:
    sess_dir, original_bytes = _build_quantized_cu8_session(
        tmp_path / "input_session",
        cu8_encoder=cu8_encoder,
        herculoids_session_writer=herculoids_session_writer,
        session_id="sg002-cli-demo",
        tone_offset_hz=+2_000.0,
        num_samples=32 * 256 + 17,  # testa também descarte explícito de cauda não múltipla
    )
    out_dir = tmp_path / "output_analysis"

    exit_code = main(
        [
            "analyze-iq",
            "--session-dir",
            str(sess_dir),
            "--output-dir",
            str(out_dir),
            "--fft-size",
            "256",
        ]
    )
    assert exit_code == 0

    # Dados originais da sessão permanecem intactos bit a bit
    assert (sess_dir / "recording.sigmf-data").read_bytes() == original_bytes

    spectrum_json = out_dir / "spectrum.json"
    metadata_json = out_dir / "analysis_metadata.json"
    png_path = out_dir / "spectrum.png"
    assert spectrum_json.exists()
    assert metadata_json.exists()
    assert png_path.exists()
    assert png_path.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"

    payload = json.loads(spectrum_json.read_text(encoding="utf-8"))
    validate_spectrum_v1_payload(payload)
    assert payload["schema_version"] == "spectrum/v1"
    assert payload["source_kind"] == "file_iq"
    assert payload["candidate_offset_hz"] is not None
    assert abs(payload["candidate_offset_hz"] - 2_000.0) <= 62.5

    meta = json.loads(metadata_json.read_text(encoding="utf-8"))
    assert meta["dsp_params"]["samples_used"] == 32 * 256
    assert meta["dsp_params"]["samples_discarded_tail"] == 17
    assert meta["source_session"]["total_samples"] == 32 * 256 + 17
    assert np.isfinite(meta["dsp_params"]["median_power_linear"])
