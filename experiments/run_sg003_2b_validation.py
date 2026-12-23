"""Executor da validação estatística independente congelada — SG-003.2.B.

Executa exatamente as 850 realizações VAL mapeadas em
`docs/protocols/SG-003.2_statistical_protocol.md` sobre o detector legado (+10 dB) e o
detector experimental congelado (`robust_baseline_cluster/v1`), sem qualquer recalibração.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import platform
import subprocess
import sys
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import matplotlib
import numpy as np
import scipy
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from numpy.typing import NDArray

from spaceghost_spectrum import __version__
from spaceghost_spectrum.detection import detect_spectral_candidate
from spaceghost_spectrum.dsp import compute_averaged_spectrum
from spaceghost_spectrum.evaluation import (
    VAL_SEED_MAX,
    VAL_SEED_MIN,
    StatisticalSummary,
    TrialEvaluation,
    compute_roc_curve,
    summarize_evaluations,
)
from spaceghost_spectrum.experimental_detection import (
    EXPERIMENTAL_DETECTOR_VERSION,
    ExperimentalDetectorConfig,
    detect_experimental_candidates,
)
from spaceghost_spectrum.models import DspParams
from spaceghost_spectrum.psd import PSD_ESTIMATOR_VERSION, PsdConfig, compute_bilateral_psd
from spaceghost_spectrum.quality import OperationalStatus, QualityEvaluator, ScientificOutcome
from spaceghost_spectrum.simulation import (
    BroadProfileSpec,
    SyntheticScenarioConfig,
    generate_synthetic_scenario,
)

FS_HZ = 16_000.0
FFT_SIZE = 256
NUM_BLOCKS = 32
NUM_SAMPLES = FFT_SIZE * NUM_BLOCKS
NOISE_POWER = 0.04


@dataclass(frozen=True)
class ValidationScenarioSpec:
    """Especificação determinística de uma realização individual do conjunto VAL."""

    seed: int
    group: str
    stratum: str
    has_target_signal: bool
    expected_center_hz: float | None
    expected_width_hz: float | None
    center_tolerance_hz: float
    spectral_slope_db: float = 0.0
    tone_offset_hz: float | None = None
    tone_snr_db: float | None = None
    broad_center_hz: float | None = None
    broad_fwhm_hz: float | None = None
    broad_excess_ratio: float | None = None
    dc_offset_real: float = 0.0
    compromised_kind: str | None = None  # null | nan | inf | short | discontinuity | clipping


@dataclass(frozen=True)
class TrialRecord:
    """Registro individual para exportação CSV e agregação estatística."""

    spec: ValidationScenarioSpec
    operational_status: OperationalStatus
    evaluation: TrialEvaluation
    associated_offset_hz: float | None
    center_error_hz: float | None
    associated_width_hz: float | None
    width_error_hz: float | None
    extra_spurious_candidates: int
    is_hit: bool


def build_val_scenario_specs() -> tuple[ValidationScenarioSpec, ...]:
    """Constrói o mapeamento determinístico completo das 850 realizações VAL sem sobreposição."""
    specs: list[ValidationScenarioSpec] = []

    # VAL-G1: 300 controles negativos de ruído plano (40_000_000..40_000_299)
    for i in range(300):
        specs.append(
            ValidationScenarioSpec(
                seed=40_000_000 + i,
                group="VAL-G1",
                stratum="flat_noise",
                has_target_signal=False,
                expected_center_hz=None,
                expected_width_hz=None,
                center_tolerance_hz=62.5,
            )
        )

    # VAL-G2: 100 controles negativos inclinados (50 em +6 dB, 50 em -6 dB)
    for i in range(50):
        specs.append(
            ValidationScenarioSpec(
                seed=40_010_000 + i,
                group="VAL-G2",
                stratum="slope_+6dB",
                has_target_signal=False,
                expected_center_hz=None,
                expected_width_hz=None,
                center_tolerance_hz=62.5,
                spectral_slope_db=6.0,
            )
        )
    for i in range(50):
        specs.append(
            ValidationScenarioSpec(
                seed=40_010_050 + i,
                group="VAL-G2",
                stratum="slope_-6dB",
                has_target_signal=False,
                expected_center_hz=None,
                expected_width_hz=None,
                center_tolerance_hz=62.5,
                spectral_slope_db=-6.0,
            )
        )

    # VAL-G3: 180 tons (SNR in [-12, -9, -6] x freq in [+2000, -2000, +2031.25] x 20)
    g3_idx = 0
    for snr_db in (-12.0, -9.0, -6.0):
        for offset_hz in (2_000.0, -2_000.0, 2_031.25):
            stratum = f"snr_{int(snr_db)}dB_f_{offset_hz:+.2f}Hz"
            for _ in range(20):
                specs.append(
                    ValidationScenarioSpec(
                        seed=40_020_000 + g3_idx,
                        group="VAL-G3",
                        stratum=stratum,
                        has_target_signal=True,
                        expected_center_hz=offset_hz,
                        expected_width_hz=None,
                        center_tolerance_hz=62.5,
                        tone_offset_hz=offset_hz,
                        tone_snr_db=snr_db,
                    )
                )
                g3_idx += 1

    # VAL-G4: 180 perfis largos (excess in [1.5, 2.5, 4.0] x FWHM in [250, 500, 1000] x (10+10))
    g4_idx = 0
    for excess in (1.5, 2.5, 4.0):
        for fwhm in (250.0, 500.0, 1_000.0):
            tol = max(62.5, 0.5 * fwhm)
            for center_hz in (-1_500.0, 1_500.0):
                stratum = f"ex_{excess:.1f}_fwhm_{int(fwhm)}Hz_c_{int(center_hz):+d}Hz"
                for _ in range(10):
                    specs.append(
                        ValidationScenarioSpec(
                            seed=40_030_000 + g4_idx,
                            group="VAL-G4",
                            stratum=stratum,
                            has_target_signal=True,
                            expected_center_hz=center_hz,
                            expected_width_hz=fwhm,
                            center_tolerance_hz=tol,
                            broad_center_hz=center_hz,
                            broad_fwhm_hz=fwhm,
                            broad_excess_ratio=excess,
                        )
                    )
                    g4_idx += 1

    # VAL-G5: 50 controles negativos com componente DC 0.15 + 0j
    for i in range(50):
        specs.append(
            ValidationScenarioSpec(
                seed=40_040_000 + i,
                group="VAL-G5",
                stratum="dc_0.15",
                has_target_signal=False,
                expected_center_hz=None,
                expected_width_hz=None,
                center_tolerance_hz=62.5,
                dc_offset_real=0.15,
            )
        )

    # VAL-G6: 40 comprometidas (8 nulos, 4 NaN, 4 Inf, 8 curtos, 8 descontinuidade, 8 clipping)
    g6_kinds = (
        ["zero"] * 8
        + ["nan"] * 4
        + ["inf"] * 4
        + ["short"] * 8
        + ["discontinuity"] * 8
        + ["clipping"] * 8
    )
    for i, kind in enumerate(g6_kinds):
        specs.append(
            ValidationScenarioSpec(
                seed=40_050_000 + i,
                group="VAL-G6",
                stratum=f"compromised_{kind}",
                has_target_signal=False,
                expected_center_hz=None,
                expected_width_hz=None,
                center_tolerance_hz=62.5,
                compromised_kind=kind,
            )
        )

    seeds = [s.seed for s in specs]
    if len(specs) != 850 or len(set(seeds)) != 850:
        raise RuntimeError("Mapeamento VAL inválido: contagem ou unicidade violada.")
    if any(not (VAL_SEED_MIN <= s <= VAL_SEED_MAX) for s in seeds):
        raise RuntimeError("Mapeamento VAL contém semente fora da faixa reservada.")
    return tuple(specs)


def synthesize_signal_for_spec(spec: ValidationScenarioSpec) -> tuple[NDArray[np.complex128], bool]:
    """Gera o vetor I/Q sintético e a flag `has_discontinuity` para uma especificação."""
    if spec.compromised_kind is not None:
        kind = spec.compromised_kind
        if kind == "zero":
            return np.zeros(NUM_SAMPLES, dtype=np.complex128), False
        if kind == "short":
            out = generate_synthetic_scenario(
                SyntheticScenarioConfig(
                    f"val_{spec.seed}", FS_HZ, 100, spec.seed, noise_power=NOISE_POWER
                )
            )
            return out.iq_samples, False
        if kind in ("nan", "inf"):
            out = generate_synthetic_scenario(
                SyntheticScenarioConfig(
                    f"val_{spec.seed}", FS_HZ, NUM_SAMPLES, spec.seed, noise_power=NOISE_POWER
                )
            )
            arr = out.iq_samples.copy()
            arr[128] = complex(float("nan") if kind == "nan" else float("inf"), 0.0)
            arr.setflags(write=False)
            return arr, False
        if kind == "discontinuity":
            out = generate_synthetic_scenario(
                SyntheticScenarioConfig(
                    f"val_{spec.seed}", FS_HZ, NUM_SAMPLES, spec.seed, noise_power=NOISE_POWER
                )
            )
            return out.iq_samples, True
        if kind == "clipping":
            out = generate_synthetic_scenario(
                SyntheticScenarioConfig(
                    f"val_{spec.seed}", FS_HZ, NUM_SAMPLES, spec.seed, noise_power=4.0
                )
            )
            arr = (
                np.clip(out.iq_samples.real, -1.0, 1.0)
                + 1j * np.clip(out.iq_samples.imag, -1.0, 1.0)
            ).astype(np.complex128)
            arr.setflags(write=False)
            return arr, False
        raise ValueError(f"Tipo comprometido desconhecido: {kind!r}")

    broad = (
        BroadProfileSpec(
            center_offset_hz=spec.broad_center_hz,
            fwhm_hz=spec.broad_fwhm_hz,
            peak_excess_ratio=spec.broad_excess_ratio,
        )
        if (
            spec.broad_center_hz is not None
            and spec.broad_fwhm_hz is not None
            and spec.broad_excess_ratio is not None
        )
        else None
    )
    out = generate_synthetic_scenario(
        SyntheticScenarioConfig(
            scenario_id=f"val_{spec.seed}",
            sample_rate_hz=FS_HZ,
            num_samples=NUM_SAMPLES,
            seed=spec.seed,
            noise_power=NOISE_POWER,
            spectral_slope_db=spec.spectral_slope_db,
            tone_offset_hz=spec.tone_offset_hz,
            tone_snr_db=spec.tone_snr_db,
            broad_profile=broad,
            dc_offset=complex(spec.dc_offset_real, 0.0),
        )
    )
    return out.iq_samples, False


def _build_trial_record(
    spec: ValidationScenarioSpec,
    op_status: OperationalStatus,
    outcome: ScientificOutcome,
    cand_offsets: tuple[float, ...],
    cand_widths: tuple[float | None, ...],
    detection_score: float,
) -> TrialRecord:
    """Aplica a regra determinística de associação de candidatos (exclusivamente no avaliador)."""
    eval_obj = TrialEvaluation(
        seed=spec.seed,
        family=spec.group,
        has_target_signal=spec.has_target_signal,
        outcome=outcome,
        candidate_offsets_hz=cand_offsets,
        candidate_widths_hz=cand_widths,
        detection_score=detection_score,
        expected_center_hz=spec.expected_center_hz,
        expected_width_hz=spec.expected_width_hz,
        center_tolerance_hz=spec.center_tolerance_hz,
    )

    assoc_off: float | None = None
    center_err: float | None = None
    assoc_w: float | None = None
    width_err: float | None = None
    extra_spurious = 0
    is_hit = False

    if outcome == ScientificOutcome.CANDIDATE:
        if not spec.has_target_signal:
            extra_spurious = len(cand_offsets)
        elif spec.expected_center_hz is not None and cand_offsets:
            errors = [abs(c - spec.expected_center_hz) for c in cand_offsets]
            best_idx = int(np.argmin(errors))
            best_err = float(errors[best_idx])
            if best_err <= spec.center_tolerance_hz:
                is_hit = True
                assoc_off = float(cand_offsets[best_idx])
                center_err = best_err
                assoc_w = cand_widths[best_idx]
                if spec.expected_width_hz is not None and assoc_w is not None:
                    width_err = abs(assoc_w - spec.expected_width_hz)
                extra_spurious = max(0, len(cand_offsets) - 1)
            else:
                extra_spurious = len(cand_offsets)

    return TrialRecord(
        spec=spec,
        operational_status=op_status,
        evaluation=eval_obj,
        associated_offset_hz=assoc_off,
        center_error_hz=center_err,
        associated_width_hz=assoc_w,
        width_error_hz=width_err,
        extra_spurious_candidates=extra_spurious,
        is_hit=is_hit,
    )


def evaluate_spec_on_both_detectors(
    spec: ValidationScenarioSpec,
    exp_config: ExperimentalDetectorConfig,
) -> tuple[TrialRecord, TrialRecord]:
    """Avalia ambos os detectores sobre exatamente a mesma realização sintética."""
    iq, has_disc = synthesize_signal_for_spec(spec)
    q_eval = QualityEvaluator()
    dsp_params = DspParams(sample_rate_hz=FS_HZ, fft_size=FFT_SIZE, num_blocks=NUM_BLOCKS)
    psd_cfg = PsdConfig(sample_rate_hz=FS_HZ, fft_size=FFT_SIZE, overlap_samples=0)

    is_computable = (
        iq.size >= NUM_SAMPLES
        and bool(np.all(np.isfinite(iq.real)))
        and bool(np.all(np.isfinite(iq.imag)))
        and float(np.max(np.abs(iq))) > 0.0
    )

    # 1. Detector legado (+10 dB) integrado com QualityEvaluator
    if is_computable:
        spec_res = compute_averaged_spectrum(iq[:NUM_SAMPLES], dsp_params)
        det_leg = detect_spectral_candidate(spec_res.offset_hz, spec_res.power_db_relative)
        q_leg = q_eval.evaluate(
            iq_samples=iq,
            spectrum=spec_res,
            detection=det_leg,
            fft_size=FFT_SIZE,
            has_discontinuity=has_disc,
            is_synthetic=True,
        )
        leg_cands = (
            (det_leg.candidate_offset_hz,)
            if (
                q_leg.scientific_outcome == ScientificOutcome.CANDIDATE
                and det_leg.candidate_offset_hz is not None
            )
            else ()
        )
        rec_leg = _build_trial_record(
            spec,
            q_leg.operational_status,
            q_leg.scientific_outcome,
            leg_cands,
            (None,) * len(leg_cands),
            float(det_leg.peak_power_db_relative),
        )
    else:
        q_leg = q_eval.evaluate(
            iq_samples=iq,
            fft_size=FFT_SIZE,
            num_valid_blocks=0,
            has_discontinuity=has_disc,
            is_synthetic=True,
        )
        rec_leg = _build_trial_record(
            spec,
            q_leg.operational_status,
            q_leg.scientific_outcome,
            (),
            (),
            float("nan"),
        )

    # 2. Detector experimental congelado (robust_baseline_cluster/v1)
    if (
        iq.size >= FFT_SIZE
        and bool(np.all(np.isfinite(iq.real)))
        and bool(np.all(np.isfinite(iq.imag)))
    ):
        psd_res = compute_bilateral_psd(iq, psd_cfg)
        det_exp = detect_experimental_candidates(
            psd_res,
            config=exp_config,
            iq_samples=iq,
            has_discontinuity=has_disc,
            is_synthetic=True,
        )
        exp_cands = tuple(c.center_offset_hz for c in det_exp.candidates)
        exp_widths = tuple(c.width_hz for c in det_exp.candidates)
        rec_exp = _build_trial_record(
            spec,
            det_exp.operational_status,
            det_exp.scientific_outcome,
            exp_cands,
            exp_widths,
            float(det_exp.max_detection_score),
        )
    else:
        q_exp = q_eval.evaluate(
            iq_samples=iq,
            fft_size=FFT_SIZE,
            num_valid_blocks=0,
            has_discontinuity=has_disc,
            is_synthetic=True,
        )
        rec_exp = _build_trial_record(
            spec,
            q_exp.operational_status,
            q_exp.scientific_outcome,
            (),
            (),
            float("nan"),
        )

    return rec_leg, rec_exp


def evaluate_acceptance_criteria(records: list[TrialRecord]) -> dict[str, Any]:
    """Verifica os 6 critérios obrigatórios de aceite do protocolo SG-PROTO-003.2."""
    by_group: dict[str, list[TrialRecord]] = {}
    for rec in records:
        by_group.setdefault(rec.spec.group, []).append(rec)

    g1 = summarize_evaluations([r.evaluation for r in by_group.get("VAL-G1", [])])
    g2 = summarize_evaluations([r.evaluation for r in by_group.get("VAL-G2", [])])
    g3_target = summarize_evaluations(
        [
            r.evaluation
            for r in by_group.get("VAL-G3", [])
            if r.spec.tone_snr_db is not None and r.spec.tone_snr_db >= -9.0
        ]
    )
    g4_target = summarize_evaluations(
        [
            r.evaluation
            for r in by_group.get("VAL-G4", [])
            if r.spec.broad_excess_ratio is not None and r.spec.broad_excess_ratio >= 2.5
        ]
    )
    g5 = summarize_evaluations([r.evaluation for r in by_group.get("VAL-G5", [])])
    g6 = summarize_evaluations([r.evaluation for r in by_group.get("VAL-G6", [])])

    criteria = {
        "VAL-G1": {
            "passed": (
                g1.n_neg_valid == 300
                and g1.n_inconclusive == 0
                and g1.fp_negative_spectra == 0
                and g1.fpr_per_spectrum.one_sided_upper_95 <= 0.01
            ),
            "observed": (
                f"FP={g1.fp_negative_spectra}/{g1.n_neg_valid} "
                f"(inc={g1.n_inconclusive}, U95={g1.fpr_per_spectrum.one_sided_upper_95:.4%})"
            ),
            "rule": "0 FP em 300 válidas; U95 unilateral Clopper-Pearson <= 1,0%",
        },
        "VAL-G2": {
            "passed": (
                g2.n_neg_valid == 100
                and g2.n_inconclusive == 0
                and g2.fp_negative_spectra <= 2
            ),
            "observed": (
                f"FP={g2.fp_negative_spectra}/{g2.n_neg_valid} "
                f"(inc={g2.n_inconclusive}, FPR={g2.fpr_per_spectrum.proportion:.2%}, "
                f"IC95=[{g2.fpr_per_spectrum.ci_lower_95:.2%}, "
                f"{g2.fpr_per_spectrum.ci_upper_95:.2%}])"
            ),
            "rule": "FP <= 2 em 100 análises válidas",
        },
        "VAL-G3": {
            "passed": g3_target.n_pos_valid == 120 and g3_target.tp >= 114,
            "observed": (
                f"TP={g3_target.tp}/120 (válidas={g3_target.n_pos_valid}, "
                f"TPR={g3_target.tpr_recovery.proportion:.2%})"
            ),
            "rule": "TP >= 114 nos 120 casos com SNR >= -9 dB",
        },
        "VAL-G4": {
            "passed": g4_target.n_pos_valid == 120 and g4_target.tp >= 108,
            "observed": (
                f"TP={g4_target.tp}/120 (válidas={g4_target.n_pos_valid}, "
                f"TPR={g4_target.tpr_recovery.proportion:.2%})"
            ),
            "rule": "TP >= 108 nos 120 casos com peak_excess_ratio >= 2,5",
        },
        "VAL-G5": {
            "passed": (
                g5.n_neg_valid == 50
                and g5.n_inconclusive == 0
                and g5.fp_negative_spectra == 0
            ),
            "observed": f"FP={g5.fp_negative_spectra}/{g5.n_neg_valid} (inc={g5.n_inconclusive})",
            "rule": "0 FP em 50 análises válidas",
        },
        "VAL-G6": {
            "passed": g6.n_total == 40 and g6.n_inconclusive == 40,
            "observed": f"INCONCLUSIVE={g6.n_inconclusive}/{g6.n_total}",
            "rule": "40/40 resultados INCONCLUSIVE",
        },
    }

    has_invalid_neg = any(
        s.n_inconclusive > 0 for s in (g1, g2, g5)
    )
    if all(c["passed"] for c in criteria.values()):
        verdict = "APROVADO"
    elif has_invalid_neg:
        verdict = "INCONCLUSIVO"
    else:
        verdict = "REPROVADO"

    return {"verdict": verdict, "criteria": criteria}


def _summary_to_jsonable(s: StatisticalSummary) -> dict[str, Any]:
    def _clean(val: Any) -> Any:
        if isinstance(val, float) and not math.isfinite(val):
            return None
        return val

    d = asdict(s)
    for k, v in list(d.items()):
        if isinstance(v, dict):
            d[k] = {sk: _clean(sv) for sk, sv in v.items()}
        else:
            d[k] = _clean(v)
    return d


def _write_trials_csv(records: list[TrialRecord], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "seed",
        "group",
        "stratum",
        "has_target_signal",
        "expected_center_hz",
        "expected_width_hz",
        "center_tolerance_hz",
        "operational_status",
        "scientific_outcome",
        "num_candidates",
        "associated_offset_hz",
        "center_error_hz",
        "associated_width_hz",
        "width_error_hz",
        "extra_spurious_candidates",
        "is_hit",
        "detection_score",
    ]
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for r in records:
            score = r.evaluation.detection_score
            writer.writerow(
                {
                    "seed": r.spec.seed,
                    "group": r.spec.group,
                    "stratum": r.spec.stratum,
                    "has_target_signal": r.spec.has_target_signal,
                    "expected_center_hz": r.spec.expected_center_hz,
                    "expected_width_hz": r.spec.expected_width_hz,
                    "center_tolerance_hz": r.spec.center_tolerance_hz,
                    "operational_status": r.operational_status.value,
                    "scientific_outcome": r.evaluation.outcome.value,
                    "num_candidates": len(r.evaluation.candidate_offsets_hz),
                    "associated_offset_hz": r.associated_offset_hz,
                    "center_error_hz": r.center_error_hz,
                    "associated_width_hz": r.associated_width_hz,
                    "width_error_hz": r.width_error_hz,
                    "extra_spurious_candidates": r.extra_spurious_candidates,
                    "is_hit": r.is_hit,
                    "detection_score": score if math.isfinite(score) else "",
                }
            )


def _render_charts(
    leg_by_group: dict[str, StatisticalSummary],
    exp_by_group: dict[str, StatisticalSummary],
    roc_leg: Any,
    roc_exp: Any,
    out_dir: Path,
) -> tuple[Path, Path]:
    # 1. Gráfico comparativo por cenário
    comp_path = out_dir / "scenario_comparison.png"
    fig = Figure(figsize=(10.5, 4.8), dpi=150)
    FigureCanvasAgg(fig)
    ax = fig.subplots(1, 1)

    labels = [
        "G1 Neg Plano\n(FPR)",
        "G2 Neg ±6dB\n(FPR)",
        "G5 DC Isolado\n(FPR)",
        "G3 Tons\n(TPR total)",
        "G4 Largos\n(TPR total)",
        "G6 Comprom.\n(Inconcl.)",
    ]
    leg_vals = [
        leg_by_group["VAL-G1"].fpr_per_spectrum.proportion,
        leg_by_group["VAL-G2"].fpr_per_spectrum.proportion,
        leg_by_group["VAL-G5"].fpr_per_spectrum.proportion,
        leg_by_group["VAL-G3"].tpr_recovery.proportion,
        leg_by_group["VAL-G4"].tpr_recovery.proportion,
        leg_by_group["VAL-G6"].inconclusive_rate,
    ]
    exp_vals = [
        exp_by_group["VAL-G1"].fpr_per_spectrum.proportion,
        exp_by_group["VAL-G2"].fpr_per_spectrum.proportion,
        exp_by_group["VAL-G5"].fpr_per_spectrum.proportion,
        exp_by_group["VAL-G3"].tpr_recovery.proportion,
        exp_by_group["VAL-G4"].tpr_recovery.proportion,
        exp_by_group["VAL-G6"].inconclusive_rate,
    ]
    x = np.arange(len(labels))
    width = 0.36
    ax.bar(x - width / 2, leg_vals, width, label="Legado (+10 dB)", color="#7f8c8d")
    ax.bar(
        x + width / 2,
        exp_vals,
        width,
        label="Experimental (robust_baseline_cluster/v1)",
        color="#1f4e79",
    )
    ax.set_xticks(x)
    ax.set_xticklabels(labels, fontsize=9)
    ax.set_ylim(0.0, 1.12)
    ax.set_ylabel("Proporção (0 a 1)")
    ax.set_title("SG-003.2.B — Validação Independente VAL (850 realizações sintéticas)")
    ax.grid(axis="y", linestyle=":", alpha=0.5)
    ax.legend(loc="upper right", fontsize=8.5)
    fig.tight_layout()
    fig.savefig(comp_path, format="png")

    # 2. Curva ROC (G1+G2 vs G3+G4, pontuação contínua)
    roc_path = out_dir / "roc_curve.png"
    fig2 = Figure(figsize=(6.8, 5.4), dpi=150)
    FigureCanvasAgg(fig2)
    ax2 = fig2.subplots(1, 1)
    ax2.plot(
        roc_leg.fpr,
        roc_leg.tpr,
        color="#7f8c8d",
        linewidth=1.6,
        label=f"Legado (+10 dB) AUC={roc_leg.auc:.4f}",
    )
    ax2.plot(
        roc_exp.fpr,
        roc_exp.tpr,
        color="#1f4e79",
        linewidth=1.8,
        label=f"Experimental v1 AUC={roc_exp.auc:.4f}",
    )
    ax2.plot([0, 1], [0, 1], color="#cccccc", linestyle="--", linewidth=1.0)
    ax2.set_xlabel("Taxa de Falsos Positivos por Espectro (G1 + G2)")
    ax2.set_ylabel("Taxa de Verdadeiros Positivos (G3 + G4)")
    ax2.set_title("SG-003.2.B — Curva ROC (Pontuação Contínua, Conjunto VAL)")
    ax2.grid(True, linestyle=":", alpha=0.5)
    ax2.legend(loc="lower right", fontsize=9)
    fig2.tight_layout()
    fig2.savefig(roc_path, format="png")

    return comp_path, roc_path


def run_validation(output_dir: Path, protocol_path: Path) -> dict[str, Any]:
    """Executa a rodada única congelada sobre as 850 realizações VAL e gera todos os artefatos."""
    specs = build_val_scenario_specs()
    exp_config = ExperimentalDetectorConfig()
    exp_config.validate()

    leg_records: list[TrialRecord] = []
    exp_records: list[TrialRecord] = []
    for spec in specs:
        r_leg, r_exp = evaluate_spec_on_both_detectors(spec, exp_config)
        leg_records.append(r_leg)
        exp_records.append(r_exp)

    def _summarize_groups_and_strata(
        recs: list[TrialRecord],
    ) -> tuple[dict[str, StatisticalSummary], dict[str, StatisticalSummary]]:
        groups: dict[str, list[TrialEvaluation]] = {}
        strata: dict[str, list[TrialEvaluation]] = {}
        for r in recs:
            groups.setdefault(r.spec.group, []).append(r.evaluation)
            strata.setdefault(f"{r.spec.group}::{r.spec.stratum}", []).append(r.evaluation)
        return (
            {k: summarize_evaluations(v) for k, v in groups.items()},
            {k: summarize_evaluations(v) for k, v in strata.items()},
        )

    leg_groups, leg_strata = _summarize_groups_and_strata(leg_records)
    exp_groups, exp_strata = _summarize_groups_and_strata(exp_records)

    # ROC sobre pontuação contínua (G1+G2 negativos vs G3+G4 positivos válidos)
    neg_leg_scores = [
        r.evaluation.detection_score
        for r in leg_records
        if r.spec.group in ("VAL-G1", "VAL-G2") and math.isfinite(r.evaluation.detection_score)
    ]
    pos_leg_scores = [
        r.evaluation.detection_score
        for r in leg_records
        if r.spec.group in ("VAL-G3", "VAL-G4") and math.isfinite(r.evaluation.detection_score)
    ]
    neg_exp_scores = [
        r.evaluation.detection_score
        for r in exp_records
        if r.spec.group in ("VAL-G1", "VAL-G2") and math.isfinite(r.evaluation.detection_score)
    ]
    pos_exp_scores = [
        r.evaluation.detection_score
        for r in exp_records
        if r.spec.group in ("VAL-G3", "VAL-G4") and math.isfinite(r.evaluation.detection_score)
    ]
    roc_leg = compute_roc_curve(neg_leg_scores, pos_leg_scores)
    roc_exp = compute_roc_curve(neg_exp_scores, pos_exp_scores)

    acceptance_exp = evaluate_acceptance_criteria(exp_records)
    acceptance_leg = evaluate_acceptance_criteria(leg_records)

    output_dir.mkdir(parents=True, exist_ok=True)
    csv_leg_path = output_dir / "trials_legacy_10db.csv"
    csv_exp_path = output_dir / "trials_experimental_v1.csv"
    _write_trials_csv(leg_records, csv_leg_path)
    _write_trials_csv(exp_records, csv_exp_path)
    comp_png, roc_png = _render_charts(leg_groups, exp_groups, roc_leg, roc_exp, output_dir)

    git_commit = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    protocol_sha256 = hashlib.sha256(protocol_path.read_bytes()).hexdigest()

    summary_doc = {
        "protocol_id": "SG-PROTO-003.2",
        "protocol_version": "1.0.0-ratified-frozen",
        "protocol_sha256": protocol_sha256,
        "git_commit_frozen": git_commit,
        "total_trials": len(specs),
        "verdict_experimental": acceptance_exp["verdict"],
        "verdict_legacy": acceptance_leg["verdict"],
        "acceptance_experimental": acceptance_exp,
        "acceptance_legacy": acceptance_leg,
        "roc_auc_g1g2_vs_g3g4": {
            "legacy_10db": roc_leg.auc,
            "experimental_v1": roc_exp.auc,
        },
        "by_group": {
            "legacy_10db": {k: _summary_to_jsonable(v) for k, v in leg_groups.items()},
            "experimental_v1": {k: _summary_to_jsonable(v) for k, v in exp_groups.items()},
        },
        "by_stratum": {
            "legacy_10db": {k: _summary_to_jsonable(v) for k, v in leg_strata.items()},
            "experimental_v1": {k: _summary_to_jsonable(v) for k, v in exp_strata.items()},
        },
    }
    summary_path = output_dir / "statistical_summary.json"
    summary_path.write_text(
        json.dumps(summary_doc, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )

    # Relatório científico Markdown
    lines = [
        "# Relatório de Validação Estatística Independente — SG-003.2.B",
        "",
        f"- **Parecer final (`robust_baseline_cluster/v1`):** **{acceptance_exp['verdict']}**",
        f"- **Parecer comparativo (legado `+10 dB`):** {acceptance_leg['verdict']}",
        f"- **Commit congelado:** `{git_commit}`",
        f"- **SHA-256 do protocolo:** `{protocol_sha256}`",
        (
            "- **Total de realizações VAL:** `850` "
            "(sementes `40_000_000..40_050_039`, sem sobreposição)"
        ),
        (
            f"- **ROC AUC (`G1+G2` vs `G3+G4`, pontuação contínua):** "
            f"Legado=`{roc_leg.auc:.4f}` | Experimental=`{roc_exp.auc:.4f}`"
        ),
        "",
        (
            "> **Aviso:** artefatos experimentais sobre dados sintéticos; "
            "não representam contrato `Analysis/1` nem detecção real de H I 21 cm."
        ),
        "",
        "## Matriz de Critérios Obrigatórios (`robust_baseline_cluster/v1`)",
        "",
        "| Grupo | Critério | Observado | Status |",
        "|---|---|---|---|",
    ]
    for grp, info in acceptance_exp["criteria"].items():
        status = "PASS" if info["passed"] else "FAIL"
        lines.append(f"| {grp} | {info['rule']} | {info['observed']} | **{status}** |")

    lines.extend(
        [
            "",
            "## Resumo Comparativo por Grupo (Legado vs. Experimental)",
            "",
            "| Grupo | N | Legado (Válidas / FP ou TP / Inc / Extra) "
            "| Experimental (Válidas / FP ou TP / Inc / Extra) |",
            "|---|---|---|---|",
        ]
    )
    for grp in ("VAL-G1", "VAL-G2", "VAL-G3", "VAL-G4", "VAL-G5", "VAL-G6"):
        sl = leg_groups[grp]
        se = exp_groups[grp]
        if grp in ("VAL-G1", "VAL-G2", "VAL-G5"):
            l_txt = (
                f"val={sl.n_neg_valid}, FP={sl.fp_negative_spectra} "
                f"(FPR={sl.fpr_per_spectrum.proportion:.2%}), inc={sl.n_inconclusive}, "
                f"extra={sl.extra_spurious_candidates}"
            )
            e_txt = (
                f"val={se.n_neg_valid}, FP={se.fp_negative_spectra} "
                f"(FPR={se.fpr_per_spectrum.proportion:.2%}), inc={se.n_inconclusive}, "
                f"extra={se.extra_spurious_candidates}"
            )
        elif grp in ("VAL-G3", "VAL-G4"):
            l_txt = (
                f"val={sl.n_pos_valid}, TP={sl.tp} "
                f"(TPR={sl.tpr_recovery.proportion:.2%}), inc={sl.n_inconclusive}, "
                f"extra={sl.extra_spurious_candidates}"
            )
            e_txt = (
                f"val={se.n_pos_valid}, TP={se.tp} "
                f"(TPR={se.tpr_recovery.proportion:.2%}), inc={se.n_inconclusive}, "
                f"extra={se.extra_spurious_candidates}"
            )
        else:
            l_txt = f"inc={sl.n_inconclusive}/{sl.n_total}"
            e_txt = f"inc={se.n_inconclusive}/{se.n_total}"
        lines.append(f"| {grp} | {sl.n_total} | {l_txt} | {e_txt} |")

    report_path = output_dir / "validation_report.md"
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    # Manifesto da execução com hashes SHA-256 dos artefatos produzidos
    artifacts = {}
    for p in (report_path, summary_path, csv_leg_path, csv_exp_path, comp_png, roc_png):
        artifacts[p.name] = {
            "path": str(p),
            "bytes": p.stat().st_size,
            "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
        }

    manifest_doc = {
        "schema_note": "Manifesto experimental SG-003.2.B (NÃO substitui Analysis/1).",
        "executed_utc": datetime.now(timezone.utc).isoformat(),
        "package_version": __version__,
        "detector_version": EXPERIMENTAL_DETECTOR_VERSION,
        "psd_estimator_version": PSD_ESTIMATOR_VERSION,
        "git_commit_frozen": git_commit,
        "protocol_file": str(protocol_path),
        "protocol_sha256": protocol_sha256,
        "environment": {
            "python": sys.version.split()[0],
            "platform": platform.platform(),
            "numpy": np.__version__,
            "scipy": scipy.__version__,
            "matplotlib": matplotlib.__version__,
        },
        "detector_config": asdict(exp_config),
        "seed_ranges": {
            "VAL-G1": [40_000_000, 40_000_299],
            "VAL-G2": [40_010_000, 40_010_099],
            "VAL-G3": [40_020_000, 40_020_179],
            "VAL-G4": [40_030_000, 40_030_179],
            "VAL-G5": [40_040_000, 40_040_049],
            "VAL-G6": [40_050_000, 40_050_039],
        },
        "verdict_experimental": acceptance_exp["verdict"],
        "artifacts": artifacts,
    }
    manifest_path = output_dir / "execution_manifest.json"
    manifest_path.write_text(
        json.dumps(manifest_doc, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    return summary_doc


def main() -> int:
    """Ponto de entrada CLI do executor congelado SG-003.2.B."""
    parser = argparse.ArgumentParser(description="Validação independente congelada SG-003.2.B.")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("outputs/sg003_2b_validation"),
        help="Diretório de saída dos artefatos experimentais.",
    )
    parser.add_argument(
        "--protocol",
        type=Path,
        default=Path("docs/protocols/SG-003.2_statistical_protocol.md"),
        help="Caminho do protocolo ratificado.",
    )
    args = parser.parse_args()
    summary = run_validation(args.output_dir, args.protocol)
    print(f"SG-003.2.B concluído | Parecer Experimental: {summary['verdict_experimental']}")
    print(f"Parecer Legado (+10 dB): {summary['verdict_legacy']}")
    print(
        f"ROC AUC (G1+G2 vs G3+G4): Legado={summary['roc_auc_g1g2_vs_g3g4']['legacy_10db']:.4f} | "
        f"Experimental={summary['roc_auc_g1g2_vs_g3g4']['experimental_v1']:.4f}"
    )
    for grp, info in summary["acceptance_experimental"]["criteria"].items():
        print(f"  [{grp}] {'PASS' if info['passed'] else 'FAIL'} | {info['observed']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
