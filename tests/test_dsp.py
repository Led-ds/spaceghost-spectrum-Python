"""Testes unitários do núcleo DSP funcional."""

from __future__ import annotations

import math

import numpy as np
import pytest
from scipy.signal.windows import hann

from spaceghost_spectrum.dsp import compute_averaged_spectrum
from spaceghost_spectrum.models import DspParams, SimulationParams
from spaceghost_spectrum.simulation import generate_iq_samples


def test_frequency_axis_shift_and_resolution_sg001() -> None:
    sim = generate_iq_samples(
        SimulationParams(sample_rate_hz=16_000.0, num_samples=32 * 256, seed=7, noise_power=1.0)
    )
    dsp_params = DspParams(sample_rate_hz=16_000.0, fft_size=256, num_blocks=32)
    spec = compute_averaged_spectrum(sim.iq_samples, dsp_params)

    assert spec.fft_size == 256
    assert spec.num_blocks == 32
    assert math.isclose(spec.frequency_resolution_hz, 62.5, rel_tol=1e-12)
    assert spec.offset_hz.shape == (256,)
    assert spec.power_db_relative.shape == (256,)
    assert np.all(np.diff(spec.offset_hz) > 0.0)
    assert math.isclose(float(spec.offset_hz[0]), -8_000.0, rel_tol=1e-12)
    assert math.isclose(float(spec.offset_hz[128]), 0.0, abs_tol=1e-12)
    assert math.isclose(float(spec.offset_hz[-1]), 7_937.5, rel_tol=1e-12)
    # Para N par (256), a mediana em dB usa a média geométrica dos dois bins centrais,
    # enquanto a referência usa a mediana linear (média aritmética): pela desigualdade MA-MG,
    # median(power_db_relative) <= 0 e muito próxima de 0 dB.
    assert math.isclose(
        float(np.median(spec.power_linear)), spec.median_power_linear, rel_tol=1e-12
    )
    assert math.isclose(float(np.median(spec.power_db_relative)), 0.0, abs_tol=1e-3)
    assert np.all(np.isfinite(spec.power_linear))
    assert np.all(np.isfinite(spec.power_db_relative))


def test_block_averaging_occurs_in_linear_power_before_db_conversion() -> None:
    """Verifica explicitamente que a média entre blocos ocorre em potência linear, não em dB."""
    fft_size = 8
    num_blocks = 2
    fs = 800.0
    # Bloco 0: constante 1+0j; Bloco 1: constante 3+0j (potências DC diferem por fator 9)
    block0 = np.ones(fft_size, dtype=np.complex128)
    block1 = 3.0 * np.ones(fft_size, dtype=np.complex128)
    iq = np.concatenate([block0, block1])

    spec = compute_averaged_spectrum(
        iq,
        DspParams(sample_rate_hz=fs, fft_size=fft_size, num_blocks=num_blocks),
    )

    window = hann(fft_size, sym=False)
    win_energy = float(np.sum(window**2))
    p0 = (np.abs(np.fft.fft(block0 * window)) ** 2) / win_energy
    p1 = (np.abs(np.fft.fft(block1 * window)) ** 2) / win_energy
    expected_linear_mean = np.fft.fftshift(0.5 * (p0 + p1))

    assert np.allclose(spec.power_linear, expected_linear_mean, rtol=1e-12, atol=1e-12)


def test_dsp_rejects_invalid_inputs() -> None:
    valid_params = DspParams(sample_rate_hz=16_000.0, fft_size=256, num_blocks=2)

    with pytest.raises(ValueError, match="compatível|incompatível"):
        compute_averaged_spectrum(np.zeros(256, dtype=np.complex128), valid_params)

    with pytest.raises(ValueError, match="complexo"):
        compute_averaged_spectrum(np.zeros(512, dtype=np.float64), valid_params)  # type: ignore[arg-type]

    bad_iq = np.ones(512, dtype=np.complex128)
    bad_iq[10] = complex(float("nan"), 0.0)
    with pytest.raises(ValueError, match="finitos"):
        compute_averaged_spectrum(bad_iq, valid_params)

    with pytest.raises(ValueError, match="sobreposição"):
        compute_averaged_spectrum(
            np.ones(512, dtype=np.complex128),
            DspParams(sample_rate_hz=16_000.0, fft_size=256, num_blocks=2, overlap_samples=64),
        )
