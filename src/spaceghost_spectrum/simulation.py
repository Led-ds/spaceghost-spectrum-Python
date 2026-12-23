"""Simulação determinística de amostras I/Q complexas com ruído gaussiano e tom opcional."""

from __future__ import annotations

import math

import numpy as np

from spaceghost_spectrum.models import SimulatedSignal, SimulationParams


def validate_simulation_params(params: SimulationParams) -> None:
    """Valida parâmetros de entrada da simulação I/Q."""
    if not math.isfinite(params.sample_rate_hz) or params.sample_rate_hz <= 0.0:
        raise ValueError("sample_rate_hz deve ser um número finito positivo.")
    if not isinstance(params.num_samples, int) or params.num_samples <= 0:
        raise ValueError("num_samples deve ser um inteiro positivo.")
    if not math.isfinite(params.noise_power) or params.noise_power <= 0.0:
        raise ValueError("noise_power deve ser um número finito positivo.")
    if not math.isfinite(params.tone_amplitude) or params.tone_amplitude < 0.0:
        raise ValueError("tone_amplitude deve ser um número finito não negativo.")
    if not math.isfinite(params.tone_initial_phase_rad):
        raise ValueError("tone_initial_phase_rad deve ser finito.")
    if params.tone_offset_hz is not None:
        if not math.isfinite(params.tone_offset_hz):
            raise ValueError("tone_offset_hz deve ser finito quando informado.")
        nyquist_hz = params.sample_rate_hz / 2.0
        if not (-nyquist_hz <= params.tone_offset_hz < nyquist_hz):
            raise ValueError(
                f"tone_offset_hz ({params.tone_offset_hz} Hz) fora da faixa complexa "
                f"[-{nyquist_hz}, {nyquist_hz}) Hz."
            )


def generate_iq_samples(params: SimulationParams) -> SimulatedSignal:
    """Gera amostras I/Q complexas com ruído gaussiano circular e tom complexo opcional.

    Modelo matemático:
    - Ruído complexo circular CN(0, noise_power):
      I ~ N(0, noise_power / 2), Q ~ N(0, noise_power / 2), com E[|w[n]|^2] = noise_power.
    - Tom complexo opcional:
      s[n] = A * exp(j * (2 * pi * f_offset * n / fs + phi_0)), com potência |A|^2.
    - Sinal total:
      x[n] = w[n] + s[n].

    O vetor retornado é marcado como somente leitura para preservar as amostras originais.
    """
    validate_simulation_params(params)

    rng = np.random.default_rng(params.seed)
    sigma_per_axis = math.sqrt(params.noise_power / 2.0)
    noise_i = rng.normal(loc=0.0, scale=sigma_per_axis, size=params.num_samples)
    noise_q = rng.normal(loc=0.0, scale=sigma_per_axis, size=params.num_samples)
    iq = (noise_i + 1j * noise_q).astype(np.complex128)

    if params.tone_offset_hz is not None and params.tone_amplitude > 0.0:
        sample_indices = np.arange(params.num_samples, dtype=np.float64)
        phase = (
            2.0 * math.pi * params.tone_offset_hz * sample_indices / params.sample_rate_hz
            + params.tone_initial_phase_rad
        )
        tone = params.tone_amplitude * np.exp(1j * phase)
        iq = iq + tone

    iq.setflags(write=False)
    return SimulatedSignal(iq_samples=iq, params=params)
