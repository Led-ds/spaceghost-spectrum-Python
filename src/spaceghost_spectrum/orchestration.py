"""Orquestração do experimento SG-001 (casos de uso da arquitetura hexagonal)."""

from __future__ import annotations

from pathlib import Path

from spaceghost_spectrum.detection import detect_spectral_candidate
from spaceghost_spectrum.dsp import compute_averaged_spectrum
from spaceghost_spectrum.iq_input import load_herculoids_session
from spaceghost_spectrum.models import (
    DetectionParams,
    DspParams,
    ExperimentCaseResult,
    ExperimentCaseSpec,
    IqAnalysisResult,
    SimulationParams,
)
from spaceghost_spectrum.simulation import generate_iq_samples

SG001_SAMPLE_RATE_HZ = 16_000.0
SG001_FFT_SIZE = 256
SG001_NUM_BLOCKS = 32
SG001_NUM_SAMPLES = SG001_FFT_SIZE * SG001_NUM_BLOCKS
SG001_DEFAULT_SEED = 20260001
SG001_NOISE_POWER = 1.0
SG001_TONE_AMPLITUDE = 0.5
SG001_DETECTION_THRESHOLD_DB = 10.0


def build_sg001_case_specs(
    *,
    seed: int = SG001_DEFAULT_SEED,
    tone_amplitude: float = SG001_TONE_AMPLITUDE,
    noise_power: float = SG001_NOISE_POWER,
) -> tuple[ExperimentCaseSpec, ...]:
    """Constrói os três casos padronizados do experimento SG-001."""
    return (
        ExperimentCaseSpec(
            case_id="tone_pos_2000hz",
            session_id="sg001-tone-pos-2000hz",
            label="Tom +2.000 Hz + ruído gaussiano complexo",
            simulation_params=SimulationParams(
                sample_rate_hz=SG001_SAMPLE_RATE_HZ,
                num_samples=SG001_NUM_SAMPLES,
                seed=seed,
                noise_power=noise_power,
                tone_offset_hz=2_000.0,
                tone_amplitude=tone_amplitude,
            ),
            center_frequency_hz=None,
        ),
        ExperimentCaseSpec(
            case_id="tone_neg_2000hz",
            session_id="sg001-tone-neg-2000hz",
            label="Tom -2.000 Hz + ruído gaussiano complexo",
            simulation_params=SimulationParams(
                sample_rate_hz=SG001_SAMPLE_RATE_HZ,
                num_samples=SG001_NUM_SAMPLES,
                seed=seed,
                noise_power=noise_power,
                tone_offset_hz=-2_000.0,
                tone_amplitude=tone_amplitude,
            ),
            center_frequency_hz=None,
        ),
        ExperimentCaseSpec(
            case_id="noise_only",
            session_id="sg001-noise-only",
            label="Controle negativo (apenas ruído gaussiano complexo)",
            simulation_params=SimulationParams(
                sample_rate_hz=SG001_SAMPLE_RATE_HZ,
                num_samples=SG001_NUM_SAMPLES,
                seed=seed,
                noise_power=noise_power,
                tone_offset_hz=None,
                tone_amplitude=0.0,
            ),
            center_frequency_hz=None,
        ),
    )


def run_experiment_case(
    spec: ExperimentCaseSpec,
    dsp_params: DspParams,
    detection_params: DetectionParams,
) -> ExperimentCaseResult:
    """Executa um caso completo: simulação -> DSP -> detecção cega.

    As frequências esperadas presentes em `spec.simulation_params` nunca são
    repassadas ao módulo de detecção.
    """
    signal = generate_iq_samples(spec.simulation_params)
    spectrum = compute_averaged_spectrum(signal.iq_samples, dsp_params)
    detection = detect_spectral_candidate(
        offset_hz=spectrum.offset_hz,
        power_db_relative=spectrum.power_db_relative,
        params=detection_params,
    )
    return ExperimentCaseResult(
        spec=spec,
        signal=signal,
        dsp_params=dsp_params,
        spectrum=spectrum,
        detection_params=detection_params,
        detection=detection,
    )


def run_sg001_suite(
    *,
    seed: int = SG001_DEFAULT_SEED,
    tone_amplitude: float = SG001_TONE_AMPLITUDE,
    noise_power: float = SG001_NOISE_POWER,
    threshold_db_relative: float = SG001_DETECTION_THRESHOLD_DB,
) -> tuple[ExperimentCaseResult, ...]:
    """Executa os três casos do experimento SG-001 com parâmetros fixados."""
    dsp_params = DspParams(
        sample_rate_hz=SG001_SAMPLE_RATE_HZ,
        fft_size=SG001_FFT_SIZE,
        num_blocks=SG001_NUM_BLOCKS,
        window_name="hann_periodic",
        overlap_samples=0,
    )
    detection_params = DetectionParams(threshold_db_relative=threshold_db_relative)
    specs = build_sg001_case_specs(
        seed=seed,
        tone_amplitude=tone_amplitude,
        noise_power=noise_power,
    )
    return tuple(run_experiment_case(spec, dsp_params, detection_params) for spec in specs)


def analyze_iq_session(
    session_dir: Path,
    *,
    fft_size: int = SG001_FFT_SIZE,
    num_blocks: int | None = None,
    threshold_db_relative: float = SG001_DETECTION_THRESHOLD_DB,
) -> IqAnalysisResult:
    """Importa uma sessão SigMF CU8 e reutiliza o pipeline DSP e o detector cego do SG-001.

    As amostras originais da sessão são preservadas integralmente em `result.session`.
    Caso a contagem total de amostras não seja múltiplo exato de `fft_size`, apenas os
    primeiros blocos completos consecutivos são analisados, registrando o descarte de cauda.
    """
    if not isinstance(fft_size, int) or isinstance(fft_size, bool) or fft_size <= 0:
        raise ValueError("fft_size deve ser um inteiro positivo.")

    session = load_herculoids_session(session_dir)
    max_complete_blocks = session.total_samples // fft_size
    if max_complete_blocks < 1:
        raise ValueError(
            f"Amostras insuficientes para fft_size={fft_size}: "
            f"sessão possui {session.total_samples} amostras."
        )

    if num_blocks is None:
        selected_blocks = max_complete_blocks
    else:
        if not isinstance(num_blocks, int) or isinstance(num_blocks, bool) or num_blocks <= 0:
            raise ValueError("num_blocks deve ser um inteiro positivo.")
        if num_blocks > max_complete_blocks:
            raise ValueError(
                f"num_blocks ({num_blocks}) excede o máximo disponível ({max_complete_blocks}) "
                f"para {session.total_samples} amostras e fft_size={fft_size}."
            )
        selected_blocks = num_blocks

    samples_used = selected_blocks * fft_size
    samples_discarded_tail = session.total_samples - samples_used
    iq_slice = session.iq_samples[:samples_used]

    dsp_params = DspParams(
        sample_rate_hz=session.sample_rate_hz,
        fft_size=fft_size,
        num_blocks=selected_blocks,
        window_name="hann_periodic",
        overlap_samples=0,
    )
    detection_params = DetectionParams(threshold_db_relative=threshold_db_relative)

    spectrum = compute_averaged_spectrum(iq_slice, dsp_params)
    detection = detect_spectral_candidate(
        offset_hz=spectrum.offset_hz,
        power_db_relative=spectrum.power_db_relative,
        params=detection_params,
    )

    return IqAnalysisResult(
        session=session,
        dsp_params=dsp_params,
        samples_used=samples_used,
        samples_discarded_tail=samples_discarded_tail,
        spectrum=spectrum,
        detection_params=detection_params,
        detection=detection,
    )

