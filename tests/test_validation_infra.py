"""Testes unitários da infraestrutura de validação (usando exclusivamente sementes DEV)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from spaceghost_spectrum.evaluation import (
    VAL_SEED_MAX,
    VAL_SEED_MIN,
    TrialEvaluation,
    summarize_evaluations,
)
from spaceghost_spectrum.experimental_detection import ExperimentalDetectorConfig
from spaceghost_spectrum.quality import ScientificOutcome


def _load_validation_module():
    script_path = Path("experiments/run_sg003_2b_validation.py").resolve()
    spec = importlib.util.spec_from_file_location("run_sg003_2b_validation", script_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    import sys

    sys.modules["run_sg003_2b_validation"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_val_scenario_manifest_has_850_unique_seeds_and_exact_group_counts() -> None:
    """Verifica apenas a estrutura do mapeamento sem executar nenhum dado VAL."""
    mod = _load_validation_module()
    specs = mod.build_val_scenario_specs()

    assert len(specs) == 850
    seeds = [s.seed for s in specs]
    assert len(set(seeds)) == 850
    assert all(VAL_SEED_MIN <= s <= VAL_SEED_MAX for s in seeds)

    counts: dict[str, int] = {}
    for s in specs:
        counts[s.group] = counts.get(s.group, 0) + 1
    assert counts == {
        "VAL-G1": 300,
        "VAL-G2": 100,
        "VAL-G3": 180,
        "VAL-G4": 180,
        "VAL-G5": 50,
        "VAL-G6": 40,
    }


def test_validation_runner_executes_cleanly_on_dev_seeds_only() -> None:
    """Valida a infraestrutura de execução usando exclusivamente sementes DEV (30_080_000+)."""
    mod = _load_validation_module()
    cfg = ExperimentalDetectorConfig()

    dev_specs = [
        mod.ValidationScenarioSpec(
            seed=30_080_000,
            group="DEV-G1",
            stratum="flat",
            has_target_signal=False,
            expected_center_hz=None,
            expected_width_hz=None,
            center_tolerance_hz=62.5,
        ),
        mod.ValidationScenarioSpec(
            seed=30_080_001,
            group="DEV-G3",
            stratum="tone",
            has_target_signal=True,
            expected_center_hz=2_000.0,
            expected_width_hz=None,
            center_tolerance_hz=62.5,
            tone_offset_hz=2_000.0,
            tone_snr_db=-6.0,
        ),
        mod.ValidationScenarioSpec(
            seed=30_080_002,
            group="DEV-G6",
            stratum="discontinuity",
            has_target_signal=False,
            expected_center_hz=None,
            expected_width_hz=None,
            center_tolerance_hz=62.5,
            compromised_kind="discontinuity",
        ),
    ]

    r_leg0, r_exp0 = mod.evaluate_spec_on_both_detectors(dev_specs[0], cfg)
    assert r_exp0.evaluation.outcome == ScientificOutcome.NO_CANDIDATE
    assert r_leg0.evaluation.outcome == ScientificOutcome.NO_CANDIDATE

    _, r_exp1 = mod.evaluate_spec_on_both_detectors(dev_specs[1], cfg)
    assert r_exp1.is_hit is True
    assert r_exp1.extra_spurious_candidates == 0

    r_leg2, r_exp2 = mod.evaluate_spec_on_both_detectors(dev_specs[2], cfg)
    assert r_leg2.evaluation.outcome == ScientificOutcome.INCONCLUSIVE
    assert r_exp2.evaluation.outcome == ScientificOutcome.INCONCLUSIVE


def test_extra_spurious_candidates_counted_separately() -> None:
    """Confirma associação de no máximo 1 candidato e contagem separada dos excedentes."""
    trial = TrialEvaluation(
        seed=30_080_010,
        family="DEV-G3",
        has_target_signal=True,
        outcome=ScientificOutcome.CANDIDATE,
        candidate_offsets_hz=(2_005.0, -3_500.0, 4_200.0),
        candidate_widths_hz=(None, None, None),
        detection_score=2.0,
        expected_center_hz=2_000.0,
        center_tolerance_hz=62.5,
    )
    summary = summarize_evaluations([trial])
    assert summary.tp == 1
    assert summary.extra_spurious_candidates == 2
