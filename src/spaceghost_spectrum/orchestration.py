"""Orquestração do experimento SG-001 (casos de uso da arquitetura hexagonal)."""

from __future__ import annotations

import contextlib
import hashlib
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

from spaceghost_spectrum.analysis_package import (
    PublishedAnalysisPackage,
    ScientificAnalysisResult,
    generate_analysis_id,
    publish_analysis_package,
    validate_analysis_id,
    validate_published_analysis_package,
)
from spaceghost_spectrum.detection import detect_spectral_candidate
from spaceghost_spectrum.dsp import LinearPowerSpectrumAccumulator, compute_averaged_spectrum
from spaceghost_spectrum.experimental_detection import (
    ExperimentalDetectorConfig,
    detect_experimental_candidates,
)
from spaceghost_spectrum.iq_input import (
    DEFAULT_STREAM_CHUNK_BYTES,
    inspect_iq_session,
    stream_verified_iq_to_accumulator,
    stream_verified_iq_to_psd_accumulator,
)
from spaceghost_spectrum.lifecycle import (
    AnalysisCancelledError,
    AnalysisLock,
    CancellationToken,
    LifecycleState,
    LifecycleTracker,
)
from spaceghost_spectrum.models import (
    DetectionParams,
    DspParams,
    ExperimentCaseResult,
    ExperimentCaseSpec,
    IqAnalysisResult,
    SimulationParams,
)
from spaceghost_spectrum.psd import BilateralPsdAccumulator, PsdConfig, compute_bilateral_psd
from spaceghost_spectrum.quality import (
    OperationalStatus,
    QualityEvaluator,
    QualityIssue,
    QualityReport,
    QualityThresholds,
    ScientificOutcome,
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


def _evaluate_streaming_time_quality(
    time_stats: dict[str, float],
    *,
    num_valid_blocks: int,
    center_frequency_hz: float | None,
    utc_start: str | None,
    is_synthetic: bool,
    thresholds: QualityThresholds | None = None,
) -> QualityReport:
    """Constrói `QualityReport` a partir das estatísticas coletadas em streaming."""
    th = thresholds if thresholds is not None else QualityThresholds()
    issues: list[QualityIssue] = []

    if time_stats["max_abs_iq"] == 0.0:
        issues.append(QualityIssue("ALL_ZERO_SIGNAL", "error", "Sinal I/Q integralmente nulo."))
    elif time_stats["variance_iq"] <= th.degenerate_variance_eps:
        issues.append(
            QualityIssue(
                "DEGENERATE_CONSTANT_SIGNAL", "error", "Sinal I/Q degenerado (variância nula)."
            )
        )

    clip_frac = float(time_stats["digital_clipping_fraction"])
    if clip_frac >= th.digital_clipping_fail_fraction:
        issues.append(
            QualityIssue(
                "SEVERE_DIGITAL_CLIPPING",
                "error",
                f"Indício severo de clipping digital ({clip_frac:.1%}; "
                "não comprova saturação analógica).",
            )
        )
    elif clip_frac >= th.digital_clipping_warn_fraction:
        issues.append(
            QualityIssue(
                "DIGITAL_CLIPPING_WARNING",
                "warning",
                f"Indício de clipping digital ({clip_frac:.2%}; "
                "não comprova saturação analógica).",
            )
        )

    rms = float(time_stats["rms_iq"])
    dc_mag = float(time_stats["time_domain_dc_magnitude"])
    if rms > 0.0 and (dc_mag / rms) >= 0.25:
        issues.append(
            QualityIssue(
                "DC_COMPONENT_WARNING",
                "warning",
                f"Componente DC elevada detectada (|mean(IQ)|/RMS={dc_mag / rms:.2f}).",
            )
        )

    if num_valid_blocks < th.min_valid_blocks:
        issues.append(
            QualityIssue(
                "INSUFFICIENT_FFT_BLOCKS",
                "error",
                f"Janelas FFT válidas insuficientes ({num_valid_blocks} < {th.min_valid_blocks}).",
            )
        )

    limitations: list[str] = []
    if center_frequency_hz is None:
        limitations.append(
            "center_frequency_hz desconhecida (null): eixo restrito a Hz relativos em banda base."
        )
    if utc_start is None:
        limitations.append("utc_start desconhecido (null): época da observação não informada.")
    if is_synthetic:
        limitations.append(
            "Dados sintéticos: não representam observação astronômica real de HI 21 cm."
        )
    limitations.append(
        "Potência não calibrada em unidades físicas (sem conversão para dBm, Kelvin ou Jansky)."
    )

    has_error = any(i.severity == "error" for i in issues)
    has_warning = any(i.severity == "warning" for i in issues)
    op_status = (
        OperationalStatus.FAILED
        if has_error
        else (OperationalStatus.DEGRADED if has_warning else OperationalStatus.OK)
    )
    metrics = dict(time_stats)
    metrics["valid_fft_blocks"] = int(num_valid_blocks)
    return QualityReport(
        operational_status=op_status,
        scientific_outcome=ScientificOutcome.INCONCLUSIVE,
        is_scientifically_valid=not has_error,
        issues=tuple(issues),
        metrics=metrics,
        metadata_limitations=tuple(limitations),
    )


def run_scientific_analysis_on_iq_session(
    session_dir: Path,
    *,
    analysis_id: str | None = None,
    fft_size: int = SG001_FFT_SIZE,
    overlap_samples: int = 0,
    detector_config: ExperimentalDetectorConfig | None = None,
    chunk_bytes: int = DEFAULT_STREAM_CHUNK_BYTES,
) -> ScientificAnalysisResult:
    """Executa análise científica completa (`psd_bilateral_exp/v1` + `robust_baseline_cluster/v1`).

    Lê sessões `0.1.0-provisional` ou `capture/1` (single/multissegmento) em streaming com
    verificação de integridade `SHA-256`/`SHA-512` em passada única e retorna o resultado
    pronto para publicação atômica em `analysis/1`.
    """
    created_utc = datetime.now(timezone.utc).isoformat()
    resolved_id = analysis_id if analysis_id is not None else generate_analysis_id("analysis")
    validate_analysis_id(resolved_id)

    descriptor = inspect_iq_session(session_dir)
    manifest_sha256 = hashlib.sha256(descriptor.manifest_path.read_bytes()).hexdigest()

    psd_cfg = PsdConfig(
        sample_rate_hz=descriptor.sample_rate_hz,
        fft_size=fft_size,
        overlap_samples=overlap_samples,
        window_name="hann_periodic",
    )
    accumulator = BilateralPsdAccumulator(psd_cfg)
    time_stats = stream_verified_iq_to_psd_accumulator(
        descriptor, accumulator, chunk_bytes=chunk_bytes
    )
    psd_result = accumulator.finalize()

    is_synth = descriptor.provenance_origin == "synthetic"
    q_report = _evaluate_streaming_time_quality(
        time_stats,
        num_valid_blocks=psd_result.num_segments,
        center_frequency_hz=descriptor.center_frequency_hz,
        utc_start=descriptor.utc_start,
        is_synthetic=is_synth,
    )
    det_res = detect_experimental_candidates(
        psd_result,
        config=detector_config,
        quality_report=q_report,
        center_frequency_hz=descriptor.center_frequency_hz,
        utc_start=descriptor.utc_start,
        is_synthetic=is_synth,
    )
    completed_utc = datetime.now(timezone.utc).isoformat()

    return ScientificAnalysisResult(
        analysis_id=resolved_id,
        session_id=descriptor.session_id,
        created_at_utc=created_utc,
        completed_at_utc=completed_utc,
        psd=psd_result,
        detection=det_res,
        session=descriptor,
        capture_manifest_sha256=manifest_sha256,
        center_frequency_hz=descriptor.center_frequency_hz,
        ingestion_modality=descriptor.source_kind,
        scientific_origin=descriptor.provenance_origin,
        input_contract_version=descriptor.contract_version,
        source_session_ref=descriptor.session_dir.name,
    )


def run_scientific_analysis_on_samples(
    iq_samples: NDArray[np.complex128],
    *,
    sample_rate_hz: float,
    session_id: str,
    analysis_id: str | None = None,
    fft_size: int = SG001_FFT_SIZE,
    overlap_samples: int = 0,
    center_frequency_hz: float | None = None,
    utc_start: str | None = None,
    detector_config: ExperimentalDetectorConfig | None = None,
    has_discontinuity: bool = False,
    is_synthetic: bool = True,
) -> ScientificAnalysisResult:
    """Executa análise científica direta sobre amostras em memória para `analysis/1`."""
    created_utc = datetime.now(timezone.utc).isoformat()
    resolved_id = analysis_id if analysis_id is not None else generate_analysis_id("analysis")
    validate_analysis_id(resolved_id)

    psd_cfg = PsdConfig(
        sample_rate_hz=sample_rate_hz,
        fft_size=fft_size,
        overlap_samples=overlap_samples,
        window_name="hann_periodic",
    )
    psd_result = compute_bilateral_psd(iq_samples, psd_cfg)
    q_report = QualityEvaluator().evaluate(
        iq_samples=iq_samples,
        fft_size=fft_size,
        num_valid_blocks=psd_result.num_segments,
        has_discontinuity=has_discontinuity,
        center_frequency_hz=center_frequency_hz,
        utc_start=utc_start,
        is_synthetic=is_synthetic,
    )
    det_res = detect_experimental_candidates(
        psd_result,
        config=detector_config,
        quality_report=q_report,
        center_frequency_hz=center_frequency_hz,
        utc_start=utc_start,
        is_synthetic=is_synthetic,
    )
    completed_utc = datetime.now(timezone.utc).isoformat()

    return ScientificAnalysisResult(
        analysis_id=resolved_id,
        session_id=session_id,
        created_at_utc=created_utc,
        completed_at_utc=completed_utc,
        psd=psd_result,
        detection=det_res,
        session=None,
        capture_manifest_sha256=None,
        center_frequency_hz=center_frequency_hz,
        ingestion_modality="synthetic" if is_synthetic else "file_iq",
        scientific_origin="synthetic" if is_synthetic else "file_iq",
        input_contract_version="synthetic_direct",
        source_session_ref=session_id,
    )


def execute_managed_scientific_analysis(
    session_dir: Path,
    output_root: Path,
    *,
    analysis_id: str | None = None,
    reprocess_of: str | None = None,
    fft_size: int = SG001_FFT_SIZE,
    overlap_samples: int = 0,
    detector_config: ExperimentalDetectorConfig | None = None,
    chunk_bytes: int = DEFAULT_STREAM_CHUNK_BYTES,
    cancellation_token: CancellationToken | None = None,
    before_publish_hook: Callable[[Path], None] | None = None,
    after_markers_removed_hook: Callable[[Path], None] | None = None,
    after_publish_hook: Callable[[PublishedAnalysisPackage], None] | None = None,
) -> tuple[ScientificAnalysisResult, PublishedAnalysisPackage, LifecycleTracker]:
    """Executa análise científica `analysis/1` com ciclo de vida completo, lock e cancelamento.

    Fluxo operacional:
    1. Reserva exclusiva por `analysis_id` (`AnalysisLock` via `flock`).
    2. Validação de colisão e de `reprocess_of` (quando reprocessamento).
    3. `VALIDATING` -> `PROCESSING` (streaming com progresso) -> `EXPORTING` -> `PUBLISHING`.
    4. Reconciliação pós-publicação: somente após validação integral do pacote publicado
       (manifesto, artefatos, SHA-256 e coerência), preserva o pacote e registra estado
       terminal (`COMPLETED` ou `COMPLETED_AFTER_CANCEL_SIGNAL` se houver evidência de sinal).
    """
    resolved_id = analysis_id if analysis_id is not None else generate_analysis_id("analysis")
    validate_analysis_id(resolved_id)

    root = Path(output_root)
    root.mkdir(parents=True, exist_ok=True)

    if reprocess_of is not None:
        validate_analysis_id(reprocess_of)
        if reprocess_of == resolved_id:
            raise ValueError(
                "Reprocessamento exige novo analysis_id distinto de --reprocess-of."
            )
        prev_manifest = root / reprocess_of / "analysis-manifest.json"
        if not prev_manifest.is_file():
            raise FileNotFoundError(
                f"Análise anterior referenciada em --reprocess-of não encontrada: {prev_manifest}"
            )

    token = cancellation_token if cancellation_token is not None else CancellationToken()
    tracker: LifecycleTracker | None = None

    with AnalysisLock(root, resolved_id, run_token=f"run-{resolved_id}") as lock:
        final_dir = root / resolved_id
        if final_dir.exists() or final_dir.is_symlink():
            raise FileExistsError(
                f"Diretório de análise já existe (sobrescrita proibida): {final_dir}"
            )

        tracker = LifecycleTracker(
            root,
            analysis_id=resolved_id,
            session_id="pending",
            run_token=lock._run_token,
            parent_analysis_id=reprocess_of,
        )

        try:
            tracker.transition(LifecycleState.VALIDATING)
            token.check_cancelled()
            descriptor = inspect_iq_session(session_dir)
            tracker.session_id = descriptor.session_id
            manifest_sha256 = hashlib.sha256(descriptor.manifest_path.read_bytes()).hexdigest()
            token.check_cancelled()

            tracker.transition(LifecycleState.PROCESSING)
            created_utc = datetime.now(timezone.utc).isoformat()
            psd_cfg = PsdConfig(
                sample_rate_hz=descriptor.sample_rate_hz,
                fft_size=fft_size,
                overlap_samples=overlap_samples,
                window_name="hann_periodic",
            )
            accumulator = BilateralPsdAccumulator(psd_cfg)
            time_stats = stream_verified_iq_to_psd_accumulator(
                descriptor,
                accumulator,
                chunk_bytes=chunk_bytes,
                cancellation_token=token,
                progress_callback=lambda b, tb, s, ts: tracker.update_progress(
                    bytes_processed=b,
                    total_bytes=tb,
                    segments_processed=s,
                    total_segments=ts,
                ),
            )
            token.check_cancelled()
            psd_result = accumulator.finalize()

            is_synth = descriptor.provenance_origin == "synthetic"
            q_report = _evaluate_streaming_time_quality(
                time_stats,
                num_valid_blocks=psd_result.num_segments,
                center_frequency_hz=descriptor.center_frequency_hz,
                utc_start=descriptor.utc_start,
                is_synthetic=is_synth,
            )
            det_res = detect_experimental_candidates(
                psd_result,
                config=detector_config,
                quality_report=q_report,
                center_frequency_hz=descriptor.center_frequency_hz,
                utc_start=descriptor.utc_start,
                is_synthetic=is_synth,
            )
            completed_utc = datetime.now(timezone.utc).isoformat()

            sci_res = ScientificAnalysisResult(
                analysis_id=resolved_id,
                session_id=descriptor.session_id,
                created_at_utc=created_utc,
                completed_at_utc=completed_utc,
                psd=psd_result,
                detection=det_res,
                session=descriptor,
                capture_manifest_sha256=manifest_sha256,
                center_frequency_hz=descriptor.center_frequency_hz,
                ingestion_modality=descriptor.source_kind,
                scientific_origin=descriptor.provenance_origin,
                input_contract_version=descriptor.contract_version,
                source_session_ref=descriptor.session_dir.name,
            )

            pkg = publish_analysis_package(
                sci_res,
                root,
                cancellation_token=token,
                tracker=tracker,
                run_token=tracker.run_token,
                acquire_lock=False,  # lock já detido por este contexto
                before_publish_hook=before_publish_hook,
                after_markers_removed_hook=after_markers_removed_hook,
            )
            if after_publish_hook is not None:
                after_publish_hook(pkg)

            # Reconciliação pós-publicação: se sinal chegou após rename, preserva pacote!
            final_state = (
                LifecycleState.COMPLETED_AFTER_CANCEL_SIGNAL
                if token.is_cancelled
                else LifecycleState.COMPLETED
            )
            tracker.transition(
                final_state,
                reason=token.reason if token.is_cancelled else None,
                scientific_outcome=sci_res.detection.scientific_outcome.value,
                published_package_dir=pkg.package_dir.name,
            )
            return sci_res, pkg, tracker

        except AnalysisCancelledError as exc:
            # Somente declara COMPLETED_AFTER_CANCEL_SIGNAL se o pacote final for íntegro
            if final_dir.exists():
                try:
                    manifest = validate_published_analysis_package(
                        final_dir, expected_analysis_id=resolved_id
                    )
                except (OSError, ValueError) as val_exc:
                    with contextlib.suppress(OSError):
                        tracker.transition(
                            LifecycleState.FAILED,
                            reason=f"invalid_published_package_after_cancel: {val_exc}",
                        )
                else:
                    with contextlib.suppress(OSError):
                        tracker.transition(
                            LifecycleState.COMPLETED_AFTER_CANCEL_SIGNAL,
                            reason=str(exc),
                            scientific_outcome=str(manifest["scientific_outcome"]),
                            published_package_dir=final_dir.name,
                        )
            else:
                with contextlib.suppress(OSError):
                    tracker.transition(LifecycleState.CANCELLED, reason=str(exc))
            raise
        except Exception as exc:
            if final_dir.exists():
                try:
                    manifest = validate_published_analysis_package(
                        final_dir, expected_analysis_id=resolved_id
                    )
                except (OSError, ValueError) as val_exc:
                    with contextlib.suppress(OSError):
                        tracker.transition(
                            LifecycleState.FAILED,
                            reason=f"invalid_published_package: {val_exc} (original: {exc})",
                        )
                else:
                    # Pacote publicado é íntegro: preserva e diferencia sinal vs erro pós-rename
                    state_after_err = (
                        LifecycleState.COMPLETED_AFTER_CANCEL_SIGNAL
                        if token.is_cancelled
                        else LifecycleState.COMPLETED
                    )
                    # Mantém pacote final íntegro; reconciliação posterior ajustará o status
                    with contextlib.suppress(OSError):
                        tracker.transition(
                            state_after_err,
                            reason=f"post_publish_error: {exc}",
                            scientific_outcome=str(manifest["scientific_outcome"]),
                            published_package_dir=final_dir.name,
                        )
            else:
                with contextlib.suppress(OSError):
                    tracker.transition(LifecycleState.FAILED, reason=str(exc))
            raise

