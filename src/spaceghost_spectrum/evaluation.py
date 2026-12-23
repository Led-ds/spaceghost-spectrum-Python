"""Avaliação estatística, intervalos de confiança, curva ROC e proteção de sementes DEV/VAL."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.stats import beta

from spaceghost_spectrum.quality import ScientificOutcome

# Faixas disjuntas congeladas no protocolo SG-003.2
DEV_SEED_MIN = 30_000_000
DEV_SEED_MAX = 30_099_999
VAL_SEED_MIN = 40_000_000
VAL_SEED_MAX = 40_099_999


def validate_dev_seed(seed: int) -> None:
    """Garante que a semente pertence exclusivamente ao conjunto DEV (protege VAL)."""
    if VAL_SEED_MIN <= seed <= VAL_SEED_MAX:
        raise ValueError(
            f"Semente {seed} pertence ao conjunto reservado VAL ({VAL_SEED_MIN}..{VAL_SEED_MAX}) "
            "e não pode ser utilizada em desenvolvimento/calibração."
        )
    if not (DEV_SEED_MIN <= seed <= DEV_SEED_MAX):
        raise ValueError(
            f"Semente {seed} fora da faixa DEV ({DEV_SEED_MIN}..{DEV_SEED_MAX})."
        )


@dataclass(frozen=True)
class ConfidenceInterval:
    """Intervalo de confiança exato de Clopper-Pearson (bilateral e limite superior unilateral)."""

    successes: int
    trials: int
    proportion: float
    ci_lower_95: float
    ci_upper_95: float
    one_sided_upper_95: float


def clopper_pearson_ci(successes: int, trials: int, alpha: float = 0.05) -> ConfidenceInterval:
    """Calcula intervalo de confiança exato de Clopper-Pearson para proporção binomial."""
    if trials < 0 or successes < 0 or successes > trials:
        raise ValueError(f"Parâmetros binomiais inválidos: successes={successes}, trials={trials}.")
    if trials == 0:
        return ConfidenceInterval(0, 0, float("nan"), 0.0, 1.0, 1.0)

    prop = successes / trials
    lower = (
        0.0
        if successes == 0
        else float(beta.ppf(alpha / 2.0, successes, trials - successes + 1))
    )
    upper = (
        1.0
        if successes == trials
        else float(beta.ppf(1.0 - alpha / 2.0, successes + 1, trials - successes))
    )
    one_sided_upper = (
        1.0
        if successes == trials
        else float(beta.ppf(1.0 - alpha, successes + 1, trials - successes))
    )
    return ConfidenceInterval(
        successes=successes,
        trials=trials,
        proportion=prop,
        ci_lower_95=lower,
        ci_upper_95=upper,
        one_sided_upper_95=one_sided_upper,
    )


@dataclass(frozen=True)
class TrialEvaluation:
    """Registro de uma realização individual para cálculo de métricas (somente no avaliador)."""

    seed: int
    family: str
    has_target_signal: bool
    outcome: ScientificOutcome
    candidate_offsets_hz: tuple[float, ...]
    candidate_widths_hz: tuple[float | None, ...]
    detection_score: float
    expected_center_hz: float | None = None
    expected_width_hz: float | None = None
    center_tolerance_hz: float = 62.5


@dataclass(frozen=True)
class StatisticalSummary:
    """Métricas estatísticas consolidadas com denominadores explícitos."""

    n_total: int
    n_inconclusive: int
    inconclusive_rate: float
    n_neg_valid: int
    n_pos_valid: int
    tp: int
    fn: int
    tn: int
    fp_negative_spectra: int
    mislocalized_positives: int
    extra_spurious_candidates: int
    fpr_per_spectrum: ConfidenceInterval
    tpr_recovery: ConfidenceInterval
    specificity: ConfidenceInterval
    precision: ConfidenceInterval
    median_center_error_hz: float | None
    p95_center_error_hz: float | None
    iqr_center_error_hz: float | None
    std_center_error_hz: float | None
    median_width_error_hz: float | None
    p95_width_error_hz: float | None
    iqr_width_error_hz: float | None
    std_width_error_hz: float | None


def summarize_evaluations(trials: list[TrialEvaluation]) -> StatisticalSummary:
    """Calcula métricas por espectro completo (nunca conta candidato mal localizado como TP).

    Regras científicas:
    - Realizações `INCONCLUSIVE` são contabilizadas separadamente (nunca como `TN` aprovado).
    - Em uma realização positiva, associa-se no máximo 1 candidato (menor erro dentro de
      `center_tolerance_hz`); candidatos excedentes contam em `extra_spurious_candidates`.
    - Um candidato incorreto em realização positiva conta como `mislocalized_positives` (e `FN`).
    """
    n_total = len(trials)
    n_inconclusive = 0
    n_neg_valid = 0
    n_pos_valid = 0
    tp = 0
    fn = 0
    tn = 0
    fp_neg = 0
    mislocalized = 0
    extra_spurious = 0
    center_errors: list[float] = []
    width_errors: list[float] = []

    for t in trials:
        if t.outcome == ScientificOutcome.INCONCLUSIVE:
            n_inconclusive += 1
            continue

        if not t.has_target_signal:
            n_neg_valid += 1
            if t.outcome == ScientificOutcome.CANDIDATE:
                fp_neg += 1
                extra_spurious += len(t.candidate_offsets_hz)
            else:
                tn += 1
        else:
            n_pos_valid += 1
            if (
                t.outcome == ScientificOutcome.CANDIDATE
                and t.expected_center_hz is not None
                and len(t.candidate_offsets_hz) > 0
            ):
                # Regra determinística: associa no máximo 1 candidato (o de menor erro absoluto)
                errors = [abs(c - t.expected_center_hz) for c in t.candidate_offsets_hz]
                best_idx = int(np.argmin(errors))
                best_err = float(errors[best_idx])
                if best_err <= t.center_tolerance_hz:
                    tp += 1
                    extra_spurious += max(0, len(t.candidate_offsets_hz) - 1)
                    center_errors.append(best_err)
                    if (
                        t.expected_width_hz is not None
                        and best_idx < len(t.candidate_widths_hz)
                        and t.candidate_widths_hz[best_idx] is not None
                    ):
                        width_errors.append(
                            abs(float(t.candidate_widths_hz[best_idx]) - t.expected_width_hz)
                        )
                else:
                    fn += 1
                    mislocalized += 1
                    extra_spurious += len(t.candidate_offsets_hz)
            else:
                fn += 1

    # Precisão considera falsos positivos em espectros negativos + candidatos mal localizados
    fp_for_precision = fp_neg + mislocalized
    return StatisticalSummary(
        n_total=n_total,
        n_inconclusive=n_inconclusive,
        inconclusive_rate=(n_inconclusive / n_total) if n_total > 0 else float("nan"),
        n_neg_valid=n_neg_valid,
        n_pos_valid=n_pos_valid,
        tp=tp,
        fn=fn,
        tn=tn,
        fp_negative_spectra=fp_neg,
        mislocalized_positives=mislocalized,
        extra_spurious_candidates=extra_spurious,
        fpr_per_spectrum=clopper_pearson_ci(fp_neg, n_neg_valid),
        tpr_recovery=clopper_pearson_ci(tp, n_pos_valid),
        specificity=clopper_pearson_ci(tn, n_neg_valid),
        precision=clopper_pearson_ci(tp, tp + fp_for_precision),
        median_center_error_hz=(
            float(np.median(center_errors)) if center_errors else None
        ),
        p95_center_error_hz=(
            float(np.percentile(center_errors, 95)) if center_errors else None
        ),
        iqr_center_error_hz=(
            float(np.percentile(center_errors, 75) - np.percentile(center_errors, 25))
            if center_errors
            else None
        ),
        std_center_error_hz=(
            float(np.std(center_errors, ddof=0)) if center_errors else None
        ),
        median_width_error_hz=(
            float(np.median(width_errors)) if width_errors else None
        ),
        p95_width_error_hz=(
            float(np.percentile(width_errors, 95)) if width_errors else None
        ),
        iqr_width_error_hz=(
            float(np.percentile(width_errors, 75) - np.percentile(width_errors, 25))
            if width_errors
            else None
        ),
        std_width_error_hz=(
            float(np.std(width_errors, ddof=0)) if width_errors else None
        ),
    )


@dataclass(frozen=True)
class RocCurveResult:
    """Curva ROC empírica por espectro completo (FPR vs. TPR) e área sob a curva (AUC)."""

    thresholds: tuple[float, ...]
    fpr: tuple[float, ...]
    tpr: tuple[float, ...]
    auc: float


def compute_roc_curve(
    negative_scores: list[float],
    positive_scores: list[float],
) -> RocCurveResult:
    """Calcula curva ROC empírica e AUC a partir de scores máximos por espectro completo."""
    if not negative_scores or not positive_scores:
        raise ValueError("negative_scores e positive_scores devem ser não vazios para curva ROC.")

    neg = np.asarray(negative_scores, dtype=np.float64)
    pos = np.asarray(positive_scores, dtype=np.float64)
    unique_th = np.sort(np.unique(np.concatenate([neg, pos])))[::-1]
    thresholds = np.concatenate([[float("inf")], unique_th, [float("-inf")]])

    fpr_list: list[float] = []
    tpr_list: list[float] = []
    for th in thresholds:
        fpr_list.append(float(np.mean(neg >= th)))
        tpr_list.append(float(np.mean(pos >= th)))

    # Regra do trapézio (compatível com NumPy 2.x)
    auc = float(np.trapezoid(tpr_list, fpr_list))
    return RocCurveResult(
        thresholds=tuple(float(v) for v in thresholds),
        fpr=tuple(fpr_list),
        tpr=tuple(tpr_list),
        auc=auc,
    )
