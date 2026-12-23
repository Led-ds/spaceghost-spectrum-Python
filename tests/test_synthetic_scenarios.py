"""Testes dos novos cenários sintéticos do SG-003.1 e separação de sementes."""

from __future__ import annotations

import numpy as np

from spaceghost_spectrum.detection import detect_spectral_candidate
from spaceghost_spectrum.dsp import compute_averaged_spectrum
from spaceghost_spectrum.models import DspParams
from spaceghost_spectrum.psd import PsdConfig, compute_bilateral_psd
from spaceghost_spectrum.quality import OperationalStatus, QualityEvaluator
from spaceghost_spectrum.simulation import (
    BroadProfileSpec,
    NarrowbandInterferenceSpec,
    SyntheticScenarioConfig,
    generate_synthetic_scenario,
)


def test_broad_spectral_profile_center_and_excess_power() -> None:
    """Verifica recuperação estatística do excesso de potência de um perfil espectral largo."""
    cfg = SyntheticScenarioConfig(
        scenario_id="dev_broad_profile_500hz",
        sample_rate_hz=16_000.0,
        num_samples=256 * 256,  # 256 blocos de 256 amostras para baixa variância de estimativa
        seed=30_000_100,
        noise_power=1.0,
        broad_profile=BroadProfileSpec(
            center_offset_hz=-1_500.0,
            fwhm_hz=500.0,
            peak_excess_ratio=4.0,
        ),
    )
    out = generate_synthetic_scenario(cfg)
    assert out.ground_truth["is_synthetic"] is True
    assert out.ground_truth["broad_profile"]["center_offset_hz"] == -1_500.0

    psd = compute_bilateral_psd(out.iq_samples, PsdConfig(sample_rate_hz=16_000.0, fft_size=256))
    peak_hz = float(psd.offset_hz[int(np.argmax(psd.psd_linear))])
    # Centro recuperado dentro de meia largura (FWHM/2 = 250 Hz)
    assert abs(peak_hz - (-1_500.0)) <= 250.0

    # Excesso real na região do perfil vs. região de referência distante
    in_band = np.abs(psd.offset_hz - (-1_500.0)) <= 250.0
    ref_band = psd.offset_hz >= 2_000.0
    ratio = float(np.max(psd.psd_linear[in_band]) / np.median(psd.psd_linear[ref_band]))
    assert ratio > 3.0


def test_non_flat_noise_slope_interference_and_dc_component() -> None:
    """Valida ruído com perfil não plano, interferência estreita (RFI) e componente DC."""
    # 1. Ruído não plano (+6 dB de -fs/2 a +fs/2)
    sloped = generate_synthetic_scenario(
        SyntheticScenarioConfig(
            scenario_id="dev_sloped_noise",
            sample_rate_hz=16_000.0,
            num_samples=128 * 256,
            seed=30_000_101,
            noise_power=1.0,
            spectral_slope_db=6.0,
        )
    )
    psd_sloped = compute_bilateral_psd(
        sloped.iq_samples, PsdConfig(sample_rate_hz=16_000.0, fft_size=256)
    )
    low_band = float(np.mean(psd_sloped.psd_linear[psd_sloped.offset_hz < -2_000.0]))
    high_band = float(np.mean(psd_sloped.psd_linear[psd_sloped.offset_hz > 2_000.0]))
    assert high_band > 2.0 * low_band

    # 2. Interferência estreita + componente DC
    rfi_dc = generate_synthetic_scenario(
        SyntheticScenarioConfig(
            scenario_id="dev_rfi_and_dc",
            sample_rate_hz=16_000.0,
            num_samples=32 * 256,
            seed=30_000_102,
            noise_power=0.04,
            interferences=(NarrowbandInterferenceSpec(offset_hz=3_500.0, amplitude=0.12),),
            dc_offset=0.15 + 0.0j,
        )
    )
    spec = compute_averaged_spectrum(
        rfi_dc.iq_samples, DspParams(sample_rate_hz=16_000.0, fft_size=256, num_blocks=32)
    )
    det = detect_spectral_candidate(spec.offset_hz, spec.power_db_relative)
    rep = QualityEvaluator().evaluate(
        iq_samples=rfi_dc.iq_samples,
        spectrum=spec,
        detection=det,
        fft_size=256,
        is_synthetic=True,
    )
    assert rep.operational_status == OperationalStatus.DEGRADED
    issue_codes = {i.code for i in rep.issues}
    assert "DC_COMPONENT_WARNING" in issue_codes
    assert "SPECTRAL_DC_EXCESS" in issue_codes


def test_scenario_reproducibility_and_dev_vs_val_seed_separation() -> None:
    """Confirma determinismo por semente e independência entre sementes DEV e VAL."""
    cfg_dev = SyntheticScenarioConfig(
        scenario_id="dev_tone_off_bin",
        sample_rate_hz=16_000.0,
        num_samples=32 * 256,
        seed=30_000_200,
        noise_power=1.0,
        tone_offset_hz=2_031.25,
        tone_snr_db=-6.0,
    )
    cfg_val = SyntheticScenarioConfig(
        scenario_id="val_tone_off_bin",
        sample_rate_hz=16_000.0,
        num_samples=32 * 256,
        seed=40_000_200,
        noise_power=1.0,
        tone_offset_hz=2_031.25,
        tone_snr_db=-6.0,
    )

    out_dev_1 = generate_synthetic_scenario(cfg_dev)
    out_dev_2 = generate_synthetic_scenario(cfg_dev)
    out_val = generate_synthetic_scenario(cfg_val)

    assert np.array_equal(out_dev_1.iq_samples, out_dev_2.iq_samples)
    assert not np.array_equal(out_dev_1.iq_samples, out_val.iq_samples)
    assert out_dev_1.ground_truth["seed"] != out_val.ground_truth["seed"]
