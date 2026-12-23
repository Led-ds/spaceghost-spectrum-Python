"""Testes do módulo de avaliação estatística, Clopper-Pearson, ROC e proteção DEV/VAL."""

from __future__ import annotations

import math

import pytest

from spaceghost_spectrum.evaluation import (
    DEV_SEED_MIN,
    VAL_SEED_MIN,
    TrialEvaluation,
    clopper_pearson_ci,
    compute_roc_curve,
    summarize_evaluations,
    validate_dev_seed,
)
from spaceghost_spectrum.quality import ScientificOutcome


def test_dev_seed_guard_blocks_val_seeds() -> None:
    validate_dev_seed(DEV_SEED_MIN)
    validate_dev_seed(30_050_000)

    with pytest.raises(ValueError, match="VAL"):
        validate_dev_seed(VAL_SEED_MIN)
    with pytest.raises(ValueError, match="VAL"):
        validate_dev_seed(40_000_299)
    with pytest.raises(ValueError, match="DEV"):
        validate_dev_seed(12345)


def test_clopper_pearson_300_zero_false_positives_under_one_percent() -> None:
    ci = clopper_pearson_ci(0, 300, alpha=0.05)
    assert ci.proportion == 0.0
    assert ci.ci_lower_95 == 0.0
    assert math.isclose(ci.one_sided_upper_95, 1.0 - 0.05 ** (1.0 / 300.0), rel_tol=1e-9)
    assert ci.one_sided_upper_95 < 0.01


def test_summarize_evaluations_mislocalized_positive_not_counted_as_tp_and_inconclusive_isolated(
) -> None:
    trials = [
        # 1 negativo aprovado (TN)
        TrialEvaluation(30_000_001, "neg", False, ScientificOutcome.NO_CANDIDATE, (), (), 0.4),
        # 1 negativo falso positivo (FP)
        TrialEvaluation(
            30_000_002, "neg", False, ScientificOutcome.CANDIDATE, (1200.0,), (None,), 1.2
        ),
        # 1 negativo inconclusivo (NÃO deve contar como TN!)
        TrialEvaluation(30_000_003, "neg", False, ScientificOutcome.INCONCLUSIVE, (), (), 0.0),
        # 1 positivo corretamente localizado (TP)
        TrialEvaluation(
            30_000_004,
            "pos",
            True,
            ScientificOutcome.CANDIDATE,
            (2010.0,),
            (480.0,),
            2.1,
            expected_center_hz=2000.0,
            expected_width_hz=500.0,
            center_tolerance_hz=62.5,
        ),
        # 1 positivo com candidato fora da tolerância -> NÃO é TP!
        TrialEvaluation(
            30_000_005,
            "pos",
            True,
            ScientificOutcome.CANDIDATE,
            (-4000.0,),
            (None,),
            1.5,
            expected_center_hz=2000.0,
            center_tolerance_hz=62.5,
        ),
    ]

    summary = summarize_evaluations(trials)
    assert summary.n_total == 5
    assert summary.n_inconclusive == 1
    assert math.isclose(summary.inconclusive_rate, 0.2, rel_tol=1e-12)
    assert summary.n_neg_valid == 2
    assert summary.tn == 1
    assert summary.fp_negative_spectra == 1
    assert summary.n_pos_valid == 2
    assert summary.tp == 1
    assert summary.fn == 1
    assert summary.mislocalized_positives == 1
    assert math.isclose(summary.fpr_per_spectrum.proportion, 0.5, rel_tol=1e-12)
    assert math.isclose(summary.tpr_recovery.proportion, 0.5, rel_tol=1e-12)
    assert math.isclose(summary.specificity.proportion, 0.5, rel_tol=1e-12)
    assert math.isclose(summary.precision.proportion, 1.0 / 3.0, rel_tol=1e-12)
    assert math.isclose(summary.median_center_error_hz or -1.0, 10.0, rel_tol=1e-12)
    assert math.isclose(summary.median_width_error_hz or -1.0, 20.0, rel_tol=1e-12)


def test_roc_curve_perfect_separation() -> None:
    roc = compute_roc_curve([0.1, 0.2, 0.3], [1.5, 2.0, 3.0])
    assert math.isclose(roc.auc, 1.0, rel_tol=1e-12)
