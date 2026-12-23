"""Testes unitários do módulo de simulação I/Q sintética."""

from __future__ import annotations

import math

import numpy as np
import pytest

from spaceghost_spectrum.models import SimulationParams
from spaceghost_spectrum.simulation import generate_iq_samples


def test_generate_iq_samples_is_deterministic_for_same_seed() -> None:
    params = SimulationParams(
        sample_rate_hz=16_000.0,
        num_samples=8_192,
        seed=20260001,
        noise_power=1.0,
        tone_offset_hz=2_000.0,
        tone_amplitude=0.5,
    )
    first = generate_iq_samples(params)
    second = generate_iq_samples(params)

    assert first.iq_samples.dtype == np.complex128
    assert first.iq_samples.shape == (8_192,)
    assert not first.iq_samples.flags.writeable
    assert np.array_equal(first.iq_samples, second.iq_samples)


def test_generate_iq_samples_changes_with_different_seed() -> None:
    p1 = SimulationParams(sample_rate_hz=16_000.0, num_samples=1_024, seed=101, noise_power=1.0)
    p2 = SimulationParams(sample_rate_hz=16_000.0, num_samples=1_024, seed=202, noise_power=1.0)

    s1 = generate_iq_samples(p1)
    s2 = generate_iq_samples(p2)

    assert not np.array_equal(s1.iq_samples, s2.iq_samples)


def test_noise_power_and_snr_properties() -> None:
    params_noise = SimulationParams(
        sample_rate_hz=16_000.0,
        num_samples=65_536,
        seed=42,
        noise_power=1.5,
    )
    sig_noise = generate_iq_samples(params_noise)
    empirical_power = float(np.mean(np.abs(sig_noise.iq_samples) ** 2))
    assert math.isclose(empirical_power, 1.5, rel_tol=0.05)
    assert params_noise.tone_power == 0.0
    assert params_noise.time_domain_snr_db is None

    params_tone = SimulationParams(
        sample_rate_hz=16_000.0,
        num_samples=8_192,
        seed=42,
        noise_power=1.0,
        tone_offset_hz=2_000.0,
        tone_amplitude=0.5,
    )
    assert math.isclose(params_tone.tone_power, 0.25, rel_tol=1e-12)
    assert params_tone.time_domain_snr_db is not None
    assert math.isclose(params_tone.time_domain_snr_db, -6.020599913279624, rel_tol=1e-9)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"sample_rate_hz": 0.0},
        {"sample_rate_hz": float("nan")},
        {"num_samples": 0},
        {"noise_power": 0.0},
        {"tone_amplitude": -0.1},
        {"tone_offset_hz": 8_000.0},
        {"tone_offset_hz": -8_001.0},
        {"tone_offset_hz": float("inf")},
    ],
)
def test_simulation_rejects_invalid_params(kwargs: dict[str, object]) -> None:
    base: dict[str, object] = {
        "sample_rate_hz": 16_000.0,
        "num_samples": 256,
        "seed": 1,
        "noise_power": 1.0,
        "tone_offset_hz": None,
        "tone_amplitude": 0.0,
    }
    base.update(kwargs)
    with pytest.raises(ValueError):
        generate_iq_samples(SimulationParams(**base))  # type: ignore[arg-type]
