"""Detector espectral experimental versionado com baseline robusto e agrupamento de bins.

Este módulo (`robust_baseline_cluster/v1`) coexiste de forma independente do detector
legado `+10 dB` (`detection.py`) e do contrato provisório `spectrum/v1`.
Jamais recebe frequências esperadas, larguras ou verdade sintética como entrada.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from spaceghost_spectrum.psd import BilateralPsdResult
from spaceghost_spectrum.quality import (
    OperationalStatus,
    QualityEvaluator,
    QualityReport,
    ScientificOutcome,
)

EXPERIMENTAL_DETECTOR_VERSION = "robust_baseline_cluster/v1"
PSD_LOG_FLOOR = 1e-30
MAD_TO_SIGMA_NORMAL = 1.4826  # Fator de consistência assintótica MAD -> desvio padrão normal


@dataclass(frozen=True)
class ExperimentalDetectorConfig:
    """Parâmetros congeláveis do detector experimental (sem qualquer verdade de referência)."""

    search_min_hz: float = -6_000.0
    search_max_hz: float = 6_000.0
    mask_dc: bool = True
    dc_mask_half_width_hz: float = 62.5
    masked_intervals_hz: tuple[tuple[float, float], ...] = ()
    baseline_clip_sigma: float = 2.5
    baseline_iterations: int = 3
    cluster_join_z: float = 2.0
    narrow_peak_z_threshold: float = 5.5
    broad_min_bins: int = 3
    broad_integrated_z_threshold: float = 7.0
    min_unmasked_bins: int = 32

    def validate(self) -> None:
        """Valida invariantes numéricas da configuração do detector experimental."""
        if not (
            math.isfinite(self.search_min_hz)
            and math.isfinite(self.search_max_hz)
            and self.search_min_hz < self.search_max_hz
        ):
            raise ValueError("Faixa de busca inválida: exige search_min_hz < search_max_hz.")
        if not math.isfinite(self.dc_mask_half_width_hz) or self.dc_mask_half_width_hz < 0.0:
            raise ValueError("dc_mask_half_width_hz deve ser finito não negativo.")
        if not math.isfinite(self.baseline_clip_sigma) or self.baseline_clip_sigma <= 0.0:
            raise ValueError("baseline_clip_sigma deve ser finito positivo.")
        if self.baseline_iterations < 1:
            raise ValueError("baseline_iterations deve ser >= 1.")
        if not math.isfinite(self.cluster_join_z) or self.cluster_join_z <= 0.0:
            raise ValueError("cluster_join_z deve ser finito positivo.")
        if (
            not math.isfinite(self.narrow_peak_z_threshold)
            or self.narrow_peak_z_threshold < self.cluster_join_z
        ):
            raise ValueError("narrow_peak_z_threshold deve ser >= cluster_join_z.")
        if self.broad_min_bins < 2:
            raise ValueError("broad_min_bins deve ser >= 2.")
        if (
            not math.isfinite(self.broad_integrated_z_threshold)
            or self.broad_integrated_z_threshold <= 0.0
        ):
            raise ValueError("broad_integrated_z_threshold deve ser finito positivo.")
        if self.min_unmasked_bins < 8:
            raise ValueError("min_unmasked_bins deve ser >= 8.")


@dataclass(frozen=True)
class SpectralCandidate:
    """Candidato espectral descritivo (sem classificação astrofísica)."""

    candidate_id: str
    feature_class: str  # "narrow" | "broad"
    center_offset_hz: float
    peak_offset_hz: float
    width_hz: float | None
    width_definition: str
    num_bins: int
    peak_z_score: float
    integrated_z_score: float
    peak_excess_db: float
    start_offset_hz: float
    end_offset_hz: float


@dataclass(frozen=True)
class ExperimentalDetectionResult:
    """Resultado completo do detector experimental integrado ao QualityEvaluator."""

    detector_version: str
    scientific_outcome: ScientificOutcome
    operational_status: OperationalStatus
    quality_report: QualityReport
    candidates: tuple[SpectralCandidate, ...]
    baseline_db: NDArray[np.float64]
    robust_sigma_db: float
    max_detection_score: float
    valid_mask: NDArray[np.bool_]
    config: ExperimentalDetectorConfig


def build_search_mask(
    offset_hz: NDArray[np.float64],
    config: ExperimentalDetectorConfig,
) -> NDArray[np.bool_]:
    """Constrói máscara booleana dos bins elegíveis (faixa de busca, DC e máscaras explícitas)."""
    mask = (offset_hz >= config.search_min_hz) & (offset_hz <= config.search_max_hz)
    if config.mask_dc:
        mask &= np.abs(offset_hz) > config.dc_mask_half_width_hz
    for low_hz, high_hz in config.masked_intervals_hz:
        lo, hi = (low_hz, high_hz) if low_hz <= high_hz else (high_hz, low_hz)
        mask &= ~((offset_hz >= lo) & (offset_hz <= hi))
    return mask


def estimate_robust_linear_baseline_db(
    offset_hz: NDArray[np.float64],
    psd_db: NDArray[np.float64],
    valid_mask: NDArray[np.bool_],
    *,
    clip_sigma: float = 2.5,
    iterations: int = 3,
) -> tuple[NDArray[np.float64], float]:
    """Estima baseline linear robusto em dB via ajuste iterativo com sigma-clipping (MAD).

    A regressão linear de grau 1 corrige inclinações suaves do piso de ruído sem absorver
    perfis espectrais largos localizados, enquanto o sigma-clipping iterativo exclui picos
    estreitos e excessos largos da estimativa do piso de ruído.
    """
    valid_idx = np.flatnonzero(valid_mask)
    if valid_idx.size < 4:
        raise ValueError("Bins válidos insuficientes para estimativa robusta de baseline.")

    f_valid = offset_hz[valid_idx]
    f_mean = float(np.mean(f_valid))
    f_span = float(np.max(f_valid) - np.min(f_valid))
    scale_f = f_span / 2.0 if f_span > 0.0 else 1.0
    x_all = (offset_hz - f_mean) / scale_f

    inlier_mask = valid_mask.copy()
    slope = 0.0
    intercept = float(np.median(psd_db[inlier_mask]))

    for _ in range(iterations):
        idx = np.flatnonzero(inlier_mask)
        if idx.size < 4:
            break
        x = x_all[idx]
        y = psd_db[idx]
        # Mínimos quadrados de grau 1 sobre os inliers atuais
        x_m = float(np.mean(x))
        y_m = float(np.mean(y))
        denom = float(np.sum((x - x_m) ** 2))
        slope = float(np.sum((x - x_m) * (y - y_m)) / denom) if denom > 0.0 else 0.0
        intercept = y_m - slope * x_m

        residuals = psd_db - (intercept + slope * x_all)
        res_inliers = residuals[inlier_mask]
        med_r = float(np.median(res_inliers))
        mad = float(np.median(np.abs(res_inliers - med_r)))
        sigma = MAD_TO_SIGMA_NORMAL * mad
        if sigma <= 0.0 or not math.isfinite(sigma):
            break

        # Recorta apenas desvios extremos em relação ao baseline atual (mantendo >= 50% dos válidos)
        updated = valid_mask & (np.abs(residuals - med_r) <= clip_sigma * sigma)
        if int(np.sum(updated)) < max(4, int(0.5 * valid_idx.size)):
            break
        inlier_mask = updated

    baseline_db = (intercept + slope * x_all).astype(np.float64)
    final_res = psd_db[inlier_mask] - baseline_db[inlier_mask]
    med_final = float(np.median(final_res))
    # Centraliza o baseline na mediana dos resíduos inliers para eliminar viés de cauda
    baseline_db = baseline_db + med_final
    robust_sigma_db = float(MAD_TO_SIGMA_NORMAL * np.median(np.abs(final_res - med_final)))
    return baseline_db, robust_sigma_db


def _estimate_cluster_center_and_width(
    cluster_indices: NDArray[np.intp],
    offset_hz: NDArray[np.float64],
    psd_linear: NDArray[np.float64],
    baseline_linear: NDArray[np.float64],
) -> tuple[float, float | None, str]:
    """Estima centro ponderado em excesso linear e largura FWHM equivalente quando mensurável."""
    freqs = offset_hz[cluster_indices]
    excess_lin = np.maximum(psd_linear[cluster_indices] - baseline_linear[cluster_indices], 0.0)
    total_excess = float(np.sum(excess_lin))

    if total_excess <= 0.0:
        center_hz = float(np.mean(freqs))
    else:
        center_hz = float(np.sum(freqs * excess_lin) / total_excess)

    if cluster_indices.size < 2 or total_excess <= 0.0:
        return (
            center_hz,
            None,
            "unresolvable_single_bin: largura não estimada para feição de 1 bin",
        )

    # Segundo momento ponderado pelo excesso linear -> FWHM equivalente gaussiana
    variance_hz2 = float(np.sum(excess_lin * (freqs - center_hz) ** 2) / total_excess)
    if variance_hz2 <= 0.0 or not math.isfinite(variance_hz2):
        return (
            center_hz,
            None,
            "unresolvable_zero_variance: variância espectral nula no cluster",
        )
    fwhm_equiv = float(2.0 * math.sqrt(2.0 * math.log(2.0)) * math.sqrt(variance_hz2))
    return center_hz, fwhm_equiv, "excess_linear_second_moment_fwhm_equivalent"


def detect_experimental_candidates(
    psd_result: BilateralPsdResult,
    *,
    config: ExperimentalDetectorConfig | None = None,
    quality_report: QualityReport | None = None,
    iq_samples: NDArray[np.complex128] | None = None,
    has_discontinuity: bool = False,
    center_frequency_hz: float | None = None,
    utc_start: str | None = None,
    is_synthetic: bool = False,
) -> ExperimentalDetectionResult:
    """Executa detecção experimental cega (baseline robusto + agrupamento de bins).

    Integra obrigatoriamente o `QualityEvaluator` antes da decisão científica.
    Nunca recebe frequências esperadas, larguras ou verdade sintética como entrada.
    """
    cfg = config if config is not None else ExperimentalDetectorConfig()
    cfg.validate()

    offset_hz = psd_result.offset_hz
    psd_linear = psd_result.psd_linear
    valid_mask = build_search_mask(offset_hz, cfg)

    # Avalia qualidade antes da decisão científica
    if quality_report is None:
        quality_report = QualityEvaluator().evaluate(
            iq_samples=iq_samples,
            fft_size=psd_result.fft_size,
            num_valid_blocks=psd_result.num_segments,
            has_discontinuity=has_discontinuity,
            center_frequency_hz=center_frequency_hz,
            utc_start=utc_start,
            is_synthetic=is_synthetic,
        )

    empty_baseline = np.zeros_like(offset_hz, dtype=np.float64)
    if not quality_report.is_scientifically_valid:
        return ExperimentalDetectionResult(
            detector_version=EXPERIMENTAL_DETECTOR_VERSION,
            scientific_outcome=ScientificOutcome.INCONCLUSIVE,
            operational_status=quality_report.operational_status,
            quality_report=quality_report,
            candidates=(),
            baseline_db=empty_baseline,
            robust_sigma_db=0.0,
            max_detection_score=0.0,
            valid_mask=valid_mask,
            config=cfg,
        )

    if int(np.sum(valid_mask)) < cfg.min_unmasked_bins or not np.all(
        np.isfinite(psd_linear[valid_mask])
    ):
        return ExperimentalDetectionResult(
            detector_version=EXPERIMENTAL_DETECTOR_VERSION,
            scientific_outcome=ScientificOutcome.INCONCLUSIVE,
            operational_status=OperationalStatus.FAILED,
            quality_report=quality_report,
            candidates=(),
            baseline_db=empty_baseline,
            robust_sigma_db=0.0,
            max_detection_score=0.0,
            valid_mask=valid_mask,
            config=cfg,
        )

    psd_db = 10.0 * np.log10(np.maximum(psd_linear, PSD_LOG_FLOOR))
    baseline_db, robust_sigma_db = estimate_robust_linear_baseline_db(
        offset_hz,
        psd_db,
        valid_mask,
        clip_sigma=cfg.baseline_clip_sigma,
        iterations=cfg.baseline_iterations,
    )

    if not math.isfinite(robust_sigma_db) or robust_sigma_db <= 0.0:
        return ExperimentalDetectionResult(
            detector_version=EXPERIMENTAL_DETECTOR_VERSION,
            scientific_outcome=ScientificOutcome.INCONCLUSIVE,
            operational_status=OperationalStatus.FAILED,
            quality_report=quality_report,
            candidates=(),
            baseline_db=baseline_db,
            robust_sigma_db=0.0,
            max_detection_score=0.0,
            valid_mask=valid_mask,
            config=cfg,
        )

    excess_db = psd_db - baseline_db
    z_scores = excess_db / robust_sigma_db
    baseline_linear = np.power(10.0, baseline_db / 10.0)

    # Agrupamento de bins contíguos válidos com z >= cluster_join_z
    active = valid_mask & (z_scores >= cfg.cluster_join_z)
    clusters: list[NDArray[np.intp]] = []
    start_idx: int | None = None
    for idx in range(active.size):
        if active[idx] and start_idx is None:
            start_idx = idx
        elif not active[idx] and start_idx is not None:
            clusters.append(np.arange(start_idx, idx, dtype=np.intp))
            start_idx = None
    if start_idx is not None:
        clusters.append(np.arange(start_idx, active.size, dtype=np.intp))

    # Score global normalizado pelo limiar para construção de curva ROC em DEV
    max_narrow_ratio = float(np.max(z_scores[valid_mask]) / cfg.narrow_peak_z_threshold)
    max_broad_ratio = 0.0

    candidates: list[SpectralCandidate] = []
    for c_idx, cluster in enumerate(clusters):
        peak_local = int(np.argmax(z_scores[cluster]))
        peak_bin = int(cluster[peak_local])
        peak_z = float(z_scores[peak_bin])
        integrated_z = float(np.sum(z_scores[cluster]) / math.sqrt(cluster.size))

        is_narrow_hit = peak_z >= cfg.narrow_peak_z_threshold
        is_broad_hit = (
            cluster.size >= cfg.broad_min_bins
            and integrated_z >= cfg.broad_integrated_z_threshold
        )
        if cluster.size >= cfg.broad_min_bins:
            max_broad_ratio = max(max_broad_ratio, integrated_z / cfg.broad_integrated_z_threshold)

        if not (is_narrow_hit or is_broad_hit):
            continue

        center_hz, width_hz, width_def = _estimate_cluster_center_and_width(
            cluster, offset_hz, psd_linear, baseline_linear
        )
        feature_class = "broad" if cluster.size >= cfg.broad_min_bins else "narrow"
        candidates.append(
            SpectralCandidate(
                candidate_id=f"cand-{c_idx:03d}",
                feature_class=feature_class,
                center_offset_hz=center_hz,
                peak_offset_hz=float(offset_hz[peak_bin]),
                width_hz=width_hz,
                width_definition=width_def,
                num_bins=int(cluster.size),
                peak_z_score=peak_z,
                integrated_z_score=integrated_z,
                peak_excess_db=float(excess_db[peak_bin]),
                start_offset_hz=float(offset_hz[int(cluster[0])]),
                end_offset_hz=float(offset_hz[int(cluster[-1])]),
            )
        )

    # Ordena candidatos por relevância estatística decrescente (max(peak_z, integrated_z))
    candidates.sort(key=lambda c: max(c.peak_z_score, c.integrated_z_score), reverse=True)
    max_score = max(max_narrow_ratio, max_broad_ratio)
    outcome = ScientificOutcome.CANDIDATE if candidates else ScientificOutcome.NO_CANDIDATE

    return ExperimentalDetectionResult(
        detector_version=EXPERIMENTAL_DETECTOR_VERSION,
        scientific_outcome=outcome,
        operational_status=quality_report.operational_status,
        quality_report=quality_report,
        candidates=tuple(candidates),
        baseline_db=baseline_db,
        robust_sigma_db=robust_sigma_db,
        max_detection_score=max_score,
        valid_mask=valid_mask,
        config=cfg,
    )
