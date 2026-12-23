"""Simulação determinística de amostras I/Q complexas com ruído gaussiano e tom opcional."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np
from numpy.typing import NDArray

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


@dataclass(frozen=True)
class BroadProfileSpec:
    """Especificação de um perfil espectral largo gaussiano de excesso de potência.

    Aviso: modelo sintético de excesso de potência para teste de pipeline; NÃO representa
    observação astronômica real de hidrogênio neutro (HI 21 cm).
    """

    center_offset_hz: float
    fwhm_hz: float
    peak_excess_ratio: float


@dataclass(frozen=True)
class NarrowbandInterferenceSpec:
    """Especificação de interferência estreita (RFI sintética) em frequência conhecida."""

    offset_hz: float
    amplitude: float
    initial_phase_rad: float = 0.0


@dataclass(frozen=True)
class SyntheticScenarioConfig:
    """Configuração de cenário sintético avançado (SG-003.1) com separação de ground truth."""

    scenario_id: str
    sample_rate_hz: float
    num_samples: int
    seed: int
    noise_power: float = 1.0
    spectral_slope_db: float = 0.0
    tone_offset_hz: float | None = None
    tone_snr_db: float | None = None
    broad_profile: BroadProfileSpec | None = None
    interferences: tuple[NarrowbandInterferenceSpec, ...] = ()
    dc_offset: complex = 0.0j


@dataclass(frozen=True)
class SyntheticScenarioOutput:
    """Saída de simulação avançada mantendo `iq_samples` separado do `ground_truth`."""

    iq_samples: NDArray[np.complex128]
    config: SyntheticScenarioConfig
    ground_truth: dict[str, Any]


def _validate_frequency_in_band(freq_hz: float, sample_rate_hz: float, label: str) -> None:
    """Valida se uma frequência em Hz está dentro da banda complexa [-fs/2, fs/2)."""
    if not math.isfinite(freq_hz):
        raise ValueError(f"{label} deve ser finito.")
    nyquist = sample_rate_hz / 2.0
    if not (-nyquist <= freq_hz < nyquist):
        raise ValueError(f"{label} ({freq_hz} Hz) fora da faixa [-{nyquist}, {nyquist}) Hz.")


def generate_synthetic_scenario(config: SyntheticScenarioConfig) -> SyntheticScenarioOutput:
    """Gera cenários sintéticos reproduzíveis (ruído, tons, perfil largo, RFI e DC).

    O dicionário `ground_truth` retornado destina-se exclusivamente aos avaliadores de teste
    e jamais deve ser fornecido como entrada ao detector espectral.
    """
    if not math.isfinite(config.sample_rate_hz) or config.sample_rate_hz <= 0.0:
        raise ValueError("sample_rate_hz deve ser um número finito positivo.")
    if not isinstance(config.num_samples, int) or isinstance(config.num_samples, bool) or (
        config.num_samples <= 0
    ):
        raise ValueError("num_samples deve ser um inteiro positivo.")
    if not math.isfinite(config.noise_power) or config.noise_power <= 0.0:
        raise ValueError("noise_power deve ser um número finito positivo.")
    if not math.isfinite(config.spectral_slope_db):
        raise ValueError("spectral_slope_db deve ser finito.")
    if not (math.isfinite(config.dc_offset.real) and math.isfinite(config.dc_offset.imag)):
        raise ValueError("dc_offset deve ser finito.")

    rng = np.random.default_rng(config.seed)
    n = config.num_samples
    fs = config.sample_rate_hz

    # 1. Ruído gaussiano complexo circular CN(0, noise_power)
    sigma_axis = math.sqrt(config.noise_power / 2.0)
    noise = (
        rng.normal(0.0, sigma_axis, size=n) + 1j * rng.normal(0.0, sigma_axis, size=n)
    ).astype(np.complex128)

    # 2. Opcional: perfil espectral não plano (inclinação linear em dB de -fs/2 a +fs/2)
    if config.spectral_slope_db != 0.0:
        freqs = np.fft.fftfreq(n, d=1.0 / fs)
        # Normaliza eixo para [-0.5, +0.5] e aplica ganho de potência preservando potência média
        gain_db = config.spectral_slope_db * (freqs / fs)
        power_shape = np.power(10.0, gain_db / 10.0)
        power_shape = power_shape / float(np.mean(power_shape))
        noise = np.fft.ifft(np.fft.fft(noise) * np.sqrt(power_shape)).astype(np.complex128)

    iq = noise.copy()
    sample_idx = np.arange(n, dtype=np.float64)

    # 3. Opcional: tom complexo com SNR no domínio do tempo especificada em dB
    tone_amplitude = 0.0
    if config.tone_offset_hz is not None:
        _validate_frequency_in_band(config.tone_offset_hz, fs, "tone_offset_hz")
        if config.tone_snr_db is None or not math.isfinite(config.tone_snr_db):
            raise ValueError("tone_snr_db finito é obrigatório quando tone_offset_hz é informado.")
        tone_power = config.noise_power * (10.0 ** (config.tone_snr_db / 10.0))
        tone_amplitude = math.sqrt(tone_power)
        phase = 2.0 * math.pi * config.tone_offset_hz * sample_idx / fs
        iq = iq + tone_amplitude * np.exp(1j * phase)

    # 4. Opcional: perfil espectral largo gaussiano de excesso de potência
    broad_truth: dict[str, float] | None = None
    if config.broad_profile is not None:
        bp = config.broad_profile
        _validate_frequency_in_band(bp.center_offset_hz, fs, "broad_profile.center_offset_hz")
        if not math.isfinite(bp.fwhm_hz) or bp.fwhm_hz <= 0.0:
            raise ValueError("broad_profile.fwhm_hz deve ser finito positivo.")
        if not math.isfinite(bp.peak_excess_ratio) or bp.peak_excess_ratio <= 0.0:
            raise ValueError("broad_profile.peak_excess_ratio deve ser finito positivo.")

        sigma_hz = bp.fwhm_hz / (2.0 * math.sqrt(2.0 * math.log(2.0)))
        freqs = np.fft.fftfreq(n, d=1.0 / fs)
        # Diferença circular mínima em frequência para respeitar periodicidade da banda complexa
        delta_f = ((freqs - bp.center_offset_hz + fs / 2.0) % fs) - fs / 2.0
        excess_gain = bp.peak_excess_ratio * np.exp(-0.5 * (delta_f / sigma_hz) ** 2)

        # Processo gaussiano independente moldado por sqrt(excess_gain)
        white_sig = (
            rng.normal(0.0, sigma_axis, size=n) + 1j * rng.normal(0.0, sigma_axis, size=n)
        ).astype(np.complex128)
        broad_time = np.fft.ifft(np.fft.fft(white_sig) * np.sqrt(excess_gain)).astype(np.complex128)
        iq = iq + broad_time
        broad_truth = {
            "center_offset_hz": float(bp.center_offset_hz),
            "fwhm_hz": float(bp.fwhm_hz),
            "sigma_hz": float(sigma_hz),
            "peak_excess_ratio": float(bp.peak_excess_ratio),
        }

    # 5. Opcional: interferências estreitas (RFI sintética)
    rfi_truth: list[dict[str, float]] = []
    for idx, rfi in enumerate(config.interferences):
        _validate_frequency_in_band(rfi.offset_hz, fs, f"interferences[{idx}].offset_hz")
        if not math.isfinite(rfi.amplitude) or rfi.amplitude < 0.0:
            raise ValueError(f"interferences[{idx}].amplitude deve ser finito não negativo.")
        if not math.isfinite(rfi.initial_phase_rad):
            raise ValueError(f"interferences[{idx}].initial_phase_rad deve ser finito.")
        phase = 2.0 * math.pi * rfi.offset_hz * sample_idx / fs + rfi.initial_phase_rad
        iq = iq + rfi.amplitude * np.exp(1j * phase)
        rfi_truth.append(
            {
                "offset_hz": float(rfi.offset_hz),
                "amplitude": float(rfi.amplitude),
                "initial_phase_rad": float(rfi.initial_phase_rad),
            }
        )

    # 6. Opcional: componente DC explícita
    if config.dc_offset != 0.0j:
        iq = iq + config.dc_offset

    iq.setflags(write=False)
    ground_truth: dict[str, Any] = {
        "scenario_id": config.scenario_id,
        "seed": config.seed,
        "is_synthetic": True,
        "disclaimer": "Cenário sintético para validação de DSP; NÃO é observação real de HI 21 cm.",
        "noise_power": float(config.noise_power),
        "spectral_slope_db": float(config.spectral_slope_db),
        "tone": (
            {
                "offset_hz": float(config.tone_offset_hz),
                "snr_db": float(config.tone_snr_db),
                "amplitude": float(tone_amplitude),
            }
            if config.tone_offset_hz is not None and config.tone_snr_db is not None
            else None
        ),
        "broad_profile": broad_truth,
        "interferences": rfi_truth,
        "dc_offset": {"real": float(config.dc_offset.real), "imag": float(config.dc_offset.imag)},
    }
    return SyntheticScenarioOutput(iq_samples=iq, config=config, ground_truth=ground_truth)
