"""Orquestração do experimento SG-001 (casos de uso da arquitetura hexagonal)."""

from __future__ import annotations

from pathlib import Path

from spaceghost_spectrum.detection import detect_spectral_candidate
from spaceghost_spectrum.dsp import LinearPowerSpectrumAccumulator, compute_averaged_spectrum
from spaceghost_spectrum.iq_input import (
    DEFAULT_STREAM_CHUNK_BYTES,
    inspect_iq_session,
    stream_verified_iq_to_accumulator,
)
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
    chunk_bytes: int = DEFAULT_STREAM_CHUNK_BYTES,
) -> IqAnalysisResult:
    """Importa uma sessão SigMF CU8 em streaming e reutiliza o motor DSP e detector cego.

    Suporta contratos `0.1.0-provisional` e `capture/1` (segmento único ou multissegmento),
    validando integridade SHA-256/SHA-512 de todos os segmentos e global em passada única,
    sem carregar a gravação integral em memória.
    """
    if not isinstance(fft_size, int) or isinstance(fft_size, bool) or fft_size <= 0:
        raise ValueError("fft_size deve ser um inteiro positivo.")

    descriptor = inspect_iq_session(session_dir)
    max_complete_blocks = descriptor.total_samples // fft_size
    if max_complete_blocks < 1:
        raise ValueError(
            f"Amostras insuficientes para fft_size={fft_size}: "
            f"sessão possui {descriptor.total_samples} amostras."
        )

    if num_blocks is None:
        selected_blocks = max_complete_blocks
    else:
        if not isinstance(num_blocks, int) or isinstance(num_blocks, bool) or num_blocks <= 0:
            raise ValueError("num_blocks deve ser um inteiro positivo.")
        if num_blocks > max_complete_blocks:
            raise ValueError(
                f"num_blocks ({num_blocks}) excede o máximo disponível ({max_complete_blocks}) "
                f"para {descriptor.total_samples} amostras e fft_size={fft_size}."
            )
        selected_blocks = num_blocks

    accumulator = LinearPowerSpectrumAccumulator(
        sample_rate_hz=descriptor.sample_rate_hz,
        fft_size=fft_size,
        window_name="hann_periodic",
    )
    samples_used, samples_discarded_tail = stream_verified_iq_to_accumulator(
        descriptor,
        accumulator,
        fft_size=fft_size,
        max_blocks=selected_blocks,
        chunk_bytes=chunk_bytes,
    )

    dsp_params = DspParams(
        sample_rate_hz=descriptor.sample_rate_hz,
        fft_size=fft_size,
        num_blocks=accumulator.num_blocks,
        window_name="hann_periodic",
        overlap_samples=0,
    )
    detection_params = DetectionParams(threshold_db_relative=threshold_db_relative)

    spectrum = accumulator.finalize()
    detection = detect_spectral_candidate(
        offset_hz=spectrum.offset_hz,
        power_db_relative=spectrum.power_db_relative,
        params=detection_params,
    )

    return IqAnalysisResult(
        session=descriptor,
        dsp_params=dsp_params,
        samples_used=samples_used,
        samples_discarded_tail=samples_discarded_tail,
        spectrum=spectrum,
        detection_params=detection_params,
        detection=detection,
        chunk_bytes=chunk_bytes,
    )

