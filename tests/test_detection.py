"""Testes unitários do detector espectral cego."""

from __future__ import annotations

import inspect

import numpy as np
import pytest

from spaceghost_spectrum.detection import detect_spectral_candidate
from spaceghost_spectrum.models import DetectionParams


def test_detector_interface_does_not_accept_expected_frequency() -> None:
    sig = inspect.signature(detect_spectral_candidate)
    assert set(sig.parameters.keys()) == {"offset_hz", "power_db_relative", "params"}
    for name in sig.parameters:
        assert "expected" not in name.lower()
        assert "target" not in name.lower()
        assert "tone" not in name.lower()


def test_detector_triggers_at_or_above_threshold_and_rejects_below() -> None:
    offsets = np.array([-125.0, -62.5, 0.0, 62.5, 125.0], dtype=np.float64)
    below = np.array([0.0, 1.2, -0.5, 9.99, 0.3], dtype=np.float64)
    above = np.array([0.0, 1.2, -0.5, 10.0, 0.3], dtype=np.float64)

    params = DetectionParams(threshold_db_relative=10.0)
    res_below = detect_spectral_candidate(offsets, below, params)
    assert not res_below.detected
    assert res_below.candidate_offset_hz is None
    assert res_below.peak_offset_hz == 62.5

    res_above = detect_spectral_candidate(offsets, above, params)
    assert res_above.detected
    assert res_above.candidate_offset_hz == 62.5
    assert res_above.peak_power_db_relative == 10.0


def test_detector_validates_dimensions_monotonicity_and_finiteness() -> None:
    offsets = np.array([-62.5, 0.0, 62.5], dtype=np.float64)

    with pytest.raises(ValueError, match="dimensão"):
        detect_spectral_candidate(offsets, np.array([0.0, 1.0], dtype=np.float64))

    with pytest.raises(ValueError, match="crescente"):
        detect_spectral_candidate(
            np.array([0.0, -62.5, 62.5], dtype=np.float64),
            np.array([0.0, 1.0, 2.0], dtype=np.float64),
        )

    with pytest.raises(ValueError, match="finitos"):
        detect_spectral_candidate(offsets, np.array([0.0, float("nan"), 1.0], dtype=np.float64))
