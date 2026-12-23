"""Testes do contrato provisório spectrum/v1, preservação de entradas e gráfico PNG."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from spaceghost_spectrum.export import (
    build_spectrum_v1_payload,
    export_preserved_inputs,
    export_spectrum_json,
    render_sg001_comparison_png,
    validate_spectrum_v1_payload,
)
from spaceghost_spectrum.orchestration import run_sg001_suite


def test_export_spectrum_v1_and_preserved_inputs(tmp_path: Path) -> None:
    results = run_sg001_suite()
    first = results[0]
    case_dir = tmp_path / first.spec.case_id

    json_path = export_spectrum_json(first, case_dir / "spectrum.json")
    samples_path, metadata_path = export_preserved_inputs(first, case_dir)

    raw_text = json_path.read_text(encoding="utf-8")
    assert "NaN" not in raw_text
    assert "Infinity" not in raw_text

    loaded = json.loads(raw_text)
    validate_spectrum_v1_payload(loaded)
    assert loaded["schema_version"] == "spectrum/v1"
    assert loaded["source_kind"] == "synthetic"
    assert loaded["sample_rate_hz"] == 16_000.0
    assert loaded["fft_size"] == 256
    assert len(loaded["offset_hz"]) == 256
    assert len(loaded["power_db_relative"]) == 256
    assert loaded["center_frequency_hz"] is None

    with np.load(samples_path) as data:
        assert np.array_equal(data["iq_samples"], first.signal.iq_samples)

    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    assert metadata["simulation_params"]["seed"] == first.signal.params.seed
    assert metadata["dsp_params"]["window_name"] == "hann_periodic"


def test_validate_spectrum_v1_rejects_corrupted_payloads() -> None:
    valid = build_spectrum_v1_payload(run_sg001_suite()[0])

    bad_nan = dict(valid)
    bad_nan["power_db_relative"] = [float("nan")] + valid["power_db_relative"][1:]
    with pytest.raises(ValueError, match="finitos"):
        validate_spectrum_v1_payload(bad_nan)

    bad_order = dict(valid)
    bad_order["offset_hz"] = list(reversed(valid["offset_hz"]))
    with pytest.raises(ValueError, match="crescente"):
        validate_spectrum_v1_payload(bad_order)

    bad_len = dict(valid)
    bad_len["power_db_relative"] = valid["power_db_relative"][:-1]
    with pytest.raises(ValueError, match="comprimento"):
        validate_spectrum_v1_payload(bad_len)

    bad_extra = dict(valid)
    bad_extra["power_dbm"] = valid["power_db_relative"]
    with pytest.raises(ValueError, match="Chaves inválidas"):
        validate_spectrum_v1_payload(bad_extra)


def test_render_comparison_png_headless(tmp_path: Path) -> None:
    results = run_sg001_suite()
    png_path = render_sg001_comparison_png(results, tmp_path / "sg001.png")

    assert png_path.exists()
    header = png_path.read_bytes()[:8]
    assert header == b"\x89PNG\r\n\x1a\n"
    assert png_path.stat().st_size > 10_000
