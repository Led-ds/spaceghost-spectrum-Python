"""Testes do detector experimental versionado (robust_baseline_cluster/v1)."""

from __future__ import annotations

import inspect

import numpy as np

from spaceghost_spectrum.experimental_detection import (
    EXPERIMENTAL_DETECTOR_VERSION,
    ExperimentalDetectorConfig,
    detect_experimental_candidates,
)
from spaceghost_spectrum.psd import PsdConfig, compute_bilateral_psd
from spaceghost_spectrum.quality import OperationalStatus, ScientificOutcome
from spaceghost_spectrum.simulation import (
    BroadProfileSpec,
    NarrowbandInterferenceSpec,
    SyntheticScenarioConfig,
    generate_synthetic_scenario,
)


def test_experimental_detector_signature_has_no_ground_truth_inputs() -> None:
    sig = inspect.signature(detect_experimental_candidates)
    for name in sig.parameters:
        lower = name.lower()
        assert "expected" not in lower
        assert "truth" not in lower
        assert "target" not in lower
        assert "width" not in lower


def test_experimental_detector_robust_baseline_handles_sloped_noise_without_fp() -> None:
    out = generate_synthetic_scenario(
        SyntheticScenarioConfig(
            scenario_id="dev_sloped_baseline",
            sample_rate_hz=16_000.0,
            num_samples=32 * 256,
            seed=30_090_001,
            noise_power=0.04,
            spectral_slope_db=6.0,
        )
    )
    psd = compute_bilateral_psd(out.iq_samples, PsdConfig(sample_rate_hz=16_000.0, fft_size=256))
    res = detect_experimental_candidates(psd, iq_samples=out.iq_samples, is_synthetic=True)

    assert res.detector_version == EXPERIMENTAL_DETECTOR_VERSION
    assert res.scientific_outcome == ScientificOutcome.NO_CANDIDATE
    assert res.candidates == ()


def test_experimental_detector_recovers_narrow_broad_and_multiple_candidates() -> None:
    # Cenário DEV com perfil largo em -1500 Hz e interferência estreita em +3500 Hz
    out = generate_synthetic_scenario(
        SyntheticScenarioConfig(
            scenario_id="dev_multi_cand",
            sample_rate_hz=16_000.0,
            num_samples=32 * 256,
            seed=30_090_002,
            noise_power=0.04,
            broad_profile=BroadProfileSpec(
                center_offset_hz=-1_500.0, fwhm_hz=500.0, peak_excess_ratio=4.0
            ),
            interferences=(NarrowbandInterferenceSpec(offset_hz=3_500.0, amplitude=0.12),),
        )
    )
    psd = compute_bilateral_psd(out.iq_samples, PsdConfig(sample_rate_hz=16_000.0, fft_size=256))
    res = detect_experimental_candidates(psd, iq_samples=out.iq_samples, is_synthetic=True)

    assert res.scientific_outcome == ScientificOutcome.CANDIDATE
    assert len(res.candidates) >= 2

    broad_hits = [c for c in res.candidates if abs(c.center_offset_hz - (-1_500.0)) <= 250.0]
    narrow_hits = [c for c in res.candidates if abs(c.center_offset_hz - 3_500.0) <= 62.5]
    assert len(broad_hits) == 1
    assert broad_hits[0].feature_class == "broad"
    assert broad_hits[0].width_hz is not None
    assert len(narrow_hits) == 1


def test_experimental_detector_masks_dc_and_explicit_intervals() -> None:
    out = generate_synthetic_scenario(
        SyntheticScenarioConfig(
            scenario_id="dev_masked_rfi_dc",
            sample_rate_hz=16_000.0,
            num_samples=32 * 256,
            seed=30_090_003,
            noise_power=0.04,
            interferences=(NarrowbandInterferenceSpec(offset_hz=3_500.0, amplitude=0.12),),
            dc_offset=0.15 + 0.0j,
        )
    )
    psd = compute_bilateral_psd(out.iq_samples, PsdConfig(sample_rate_hz=16_000.0, fft_size=256))
    cfg = ExperimentalDetectorConfig(
        mask_dc=True,
        dc_mask_half_width_hz=62.5,
        masked_intervals_hz=((3_350.0, 3_650.0),),
    )
    res = detect_experimental_candidates(
        psd, config=cfg, iq_samples=out.iq_samples, is_synthetic=True
    )
    assert res.scientific_outcome == ScientificOutcome.NO_CANDIDATE
    assert res.candidates == ()


def test_experimental_detector_inconclusive_on_compromised_data_and_reproducible() -> None:
    # Dados nulos -> INCONCLUSIVE (sem candidatos)
    zeros = np.zeros(32 * 256, dtype=np.complex128)
    psd_zero = compute_bilateral_psd(zeros, PsdConfig(sample_rate_hz=16_000.0, fft_size=256))
    res_zero = detect_experimental_candidates(psd_zero, iq_samples=zeros, is_synthetic=True)
    assert res_zero.scientific_outcome == ScientificOutcome.INCONCLUSIVE
    assert res_zero.operational_status == OperationalStatus.FAILED
    assert res_zero.candidates == ()

    # Reprodutibilidade determinística com mesma semente DEV
    cfg_scen = SyntheticScenarioConfig(
        scenario_id="dev_repro",
        sample_rate_hz=16_000.0,
        num_samples=32 * 256,
        seed=30_090_004,
        noise_power=0.04,
        tone_offset_hz=2_031.25,
        tone_snr_db=-9.0,
    )
    s1 = generate_synthetic_scenario(cfg_scen)
    s2 = generate_synthetic_scenario(cfg_scen)
    p1 = compute_bilateral_psd(s1.iq_samples, PsdConfig(sample_rate_hz=16_000.0, fft_size=256))
    p2 = compute_bilateral_psd(s2.iq_samples, PsdConfig(sample_rate_hz=16_000.0, fft_size=256))
    r1 = detect_experimental_candidates(p1, iq_samples=s1.iq_samples, is_synthetic=True)
    r2 = detect_experimental_candidates(p2, iq_samples=s2.iq_samples, is_synthetic=True)
    assert r1.candidates == r2.candidates
    assert r1.max_detection_score == r2.max_detection_score
