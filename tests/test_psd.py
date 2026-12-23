"""Testes do estimador experimental de PSD bilateral (psd_bilateral_exp/v1)."""

from __future__ import annotations

import math

import numpy as np
import pytest
from scipy.signal import welch
from scipy.signal.windows import hann

from spaceghost_spectrum.models import SimulationParams
from spaceghost_spectrum.psd import (
    PSD_ESTIMATOR_VERSION,
    PSD_UNITS,
    BilateralPsdAccumulator,
    PsdConfig,
    compute_bilateral_psd,
)
from spaceghost_spectrum.simulation import generate_iq_samples

# Tolerâncias numéricas congeladas a priori (IEEE 754 float64)
PSD_RTOL = 1e-12
PSD_ATOL = 1e-12


@pytest.mark.parametrize(
    ("fft_size", "overlap"),
    [
        (256, 0),
        (256, 128),
        (255, 0),
        (255, 100),
    ],
)
def test_bilateral_psd_matches_scipy_welch_even_odd_and_overlap(
    fft_size: int,
    overlap: int,
) -> None:
    """Valida a normalização bilateral contra referência independente scipy.signal.welch."""
    fs = 16_000.0
    sim = generate_iq_samples(
        SimulationParams(
            sample_rate_hz=fs,
            num_samples=4_096,
            seed=30_000_001,
            noise_power=1.0,
            tone_offset_hz=2_000.0,
            tone_amplitude=0.5,
        )
    )
    cfg = PsdConfig(sample_rate_hz=fs, fft_size=fft_size, overlap_samples=overlap)
    res = compute_bilateral_psd(sim.iq_samples, cfg)

    w = hann(fft_size, sym=False)
    ref_freqs, ref_psd = welch(
        sim.iq_samples,
        fs=fs,
        window=w,
        nperseg=fft_size,
        noverlap=overlap,
        detrend=False,
        return_onesided=False,
        scaling="density",
    )
    ref_freqs_shifted = np.fft.fftshift(ref_freqs)
    ref_psd_shifted = np.fft.fftshift(ref_psd)

    assert res.estimator_version == PSD_ESTIMATOR_VERSION
    assert res.units == PSD_UNITS
    assert np.all(np.diff(res.offset_hz) > 0.0)
    assert np.allclose(res.offset_hz, ref_freqs_shifted, rtol=PSD_RTOL, atol=PSD_ATOL)
    assert np.allclose(res.psd_linear, ref_psd_shifted, rtol=PSD_RTOL, atol=PSD_ATOL)

    # Verifica simetria do eixo para FFT ímpar e existência exata do bin DC (0 Hz)
    assert math.isclose(float(res.offset_hz[fft_size // 2]), 0.0, abs_tol=1e-12)
    if fft_size % 2 == 1:
        assert math.isclose(float(res.offset_hz[0]), -float(res.offset_hz[-1]), abs_tol=1e-12)
    else:
        assert math.isclose(res.enbw_bins, 1.5, rel_tol=1e-12)

    if overlap > 0:
        assert "não são estatisticamente independentes" in res.statistical_independence_note


def test_bilateral_psd_integrated_power_parseval_and_white_noise_consistency() -> None:
    """Verifica a identidade de Parseval ponderada pela janela e potência integrada em ruído."""
    fs = 16_000.0
    fft_size = 256
    sim = generate_iq_samples(
        SimulationParams(
            sample_rate_hz=fs,
            num_samples=64 * fft_size,
            seed=30_000_002,
            noise_power=1.25,
        )
    )
    cfg = PsdConfig(sample_rate_hz=fs, fft_size=fft_size, overlap_samples=0)
    res = compute_bilateral_psd(sim.iq_samples, cfg)

    # Identidade exata de Parseval para média de segmentos ponderados por w[n]:
    # sum(PSD[k]) * df == mean_k( sum(|w * x_k|^2) / sum(w^2) )
    w = hann(fft_size, sym=False)
    blocks = np.reshape(sim.iq_samples, (64, fft_size))
    expected_windowed_power = float(
        np.mean(np.sum(np.abs(blocks * w[np.newaxis, :]) ** 2, axis=1) / np.sum(w**2))
    )
    assert math.isclose(res.integrated_power, expected_windowed_power, rel_tol=PSD_RTOL)
    # Em ruído branco estacionário CN(0, 1.25), a potência integrada aproxima 1.25
    assert math.isclose(res.integrated_power, 1.25, rel_tol=0.05)


@pytest.mark.parametrize(("fft_size", "overlap"), [(256, 0), (256, 128), (255, 64)])
def test_bilateral_psd_streaming_equals_integral(fft_size: int, overlap: int) -> None:
    """Equivalência exata entre acumulador streaming (chunks irregulares) e cálculo integral."""
    fs = 16_000.0
    sim = generate_iq_samples(
        SimulationParams(
            sample_rate_hz=fs,
            num_samples=2_117,  # tamanho propositalmente não múltiplo
            seed=30_000_003,
            noise_power=1.0,
            tone_offset_hz=-1_750.0,
            tone_amplitude=0.4,
        )
    )
    cfg = PsdConfig(sample_rate_hz=fs, fft_size=fft_size, overlap_samples=overlap)
    ref = compute_bilateral_psd(sim.iq_samples, cfg)

    acc = BilateralPsdAccumulator(cfg)
    chunk_sizes = [37, 199, 503, 13, 411, 250, 704]
    cursor = 0
    for size in chunk_sizes:
        acc.add_samples(sim.iq_samples[cursor : cursor + size])
        cursor += size
    assert cursor == sim.iq_samples.size
    streamed = acc.finalize()

    assert streamed.num_segments == ref.num_segments
    assert streamed.samples_discarded_tail == ref.samples_discarded_tail
    assert np.allclose(streamed.psd_linear, ref.psd_linear, rtol=PSD_RTOL, atol=PSD_ATOL)
    assert math.isclose(streamed.integrated_power, ref.integrated_power, rel_tol=PSD_RTOL)


def test_psd_rejects_invalid_config_and_inputs() -> None:
    with pytest.raises(ValueError, match="overlap_samples"):
        PsdConfig(sample_rate_hz=16_000.0, fft_size=256, overlap_samples=256).validate()
    with pytest.raises(ValueError, match="overlap_samples"):
        PsdConfig(sample_rate_hz=16_000.0, fft_size=256, overlap_samples=-1).validate()

    cfg = PsdConfig(sample_rate_hz=16_000.0, fft_size=256)
    with pytest.raises(ValueError, match="insuficientes"):
        compute_bilateral_psd(np.ones(100, dtype=np.complex128), cfg)

    bad = np.ones(256, dtype=np.complex128)
    bad[5] = complex(float("nan"), 0.0)
    with pytest.raises(ValueError, match="finitos"):
        compute_bilateral_psd(bad, cfg)
