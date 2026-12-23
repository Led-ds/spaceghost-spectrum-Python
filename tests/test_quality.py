"""Testes unitários do QualityEvaluator e separação operacional vs. científica."""

from __future__ import annotations

import numpy as np

from spaceghost_spectrum.detection import detect_spectral_candidate
from spaceghost_spectrum.dsp import compute_averaged_spectrum
from spaceghost_spectrum.models import DspParams, SimulationParams, SpectrumResult
from spaceghost_spectrum.quality import (
    OperationalStatus,
    QualityEvaluator,
    QualityThresholds,
    ScientificOutcome,
)
from spaceghost_spectrum.simulation import generate_iq_samples


def test_quality_evaluator_valid_candidate_and_no_candidate() -> None:
    evaluator = QualityEvaluator()
    dsp_params = DspParams(sample_rate_hz=16_000.0, fft_size=256, num_blocks=32)

    # Caso com candidato válido
    sim_pos = generate_iq_samples(
        SimulationParams(
            sample_rate_hz=16_000.0,
            num_samples=32 * 256,
            seed=30_000_010,
            noise_power=0.04,
            tone_offset_hz=2_000.0,
            tone_amplitude=0.10,
        )
    )
    spec_pos = compute_averaged_spectrum(sim_pos.iq_samples, dsp_params)
    det_pos = detect_spectral_candidate(spec_pos.offset_hz, spec_pos.power_db_relative)
    rep_pos = evaluator.evaluate(
        iq_samples=sim_pos.iq_samples,
        spectrum=spec_pos,
        detection=det_pos,
        fft_size=256,
        is_synthetic=True,
    )
    assert rep_pos.is_scientifically_valid
    assert rep_pos.operational_status == OperationalStatus.OK
    assert rep_pos.scientific_outcome == ScientificOutcome.CANDIDATE
    assert rep_pos.to_dict()["scientific_outcome"] == "CANDIDATE"

    # Caso válido sem candidato
    sim_neg = generate_iq_samples(
        SimulationParams(
            sample_rate_hz=16_000.0,
            num_samples=32 * 256,
            seed=30_000_011,
            noise_power=0.04,
        )
    )
    spec_neg = compute_averaged_spectrum(sim_neg.iq_samples, dsp_params)
    det_neg = detect_spectral_candidate(spec_neg.offset_hz, spec_neg.power_db_relative)
    rep_neg = evaluator.evaluate(
        iq_samples=sim_neg.iq_samples,
        spectrum=spec_neg,
        detection=det_neg,
        fft_size=256,
        is_synthetic=True,
    )
    assert rep_neg.is_scientifically_valid
    assert rep_neg.scientific_outcome == ScientificOutcome.NO_CANDIDATE


def test_quality_evaluator_returns_inconclusive_on_invalid_or_degenerate_data() -> None:
    evaluator = QualityEvaluator(QualityThresholds(min_valid_blocks=4))

    # 1. Sinal integralmente nulo -> INCONCLUSIVE (jamais NO_CANDIDATE)
    rep_zero = evaluator.evaluate(
        iq_samples=np.zeros(1_024, dtype=np.complex128),
        fft_size=256,
        num_valid_blocks=4,
    )
    assert not rep_zero.is_scientifically_valid
    assert rep_zero.operational_status == OperationalStatus.FAILED
    assert rep_zero.scientific_outcome == ScientificOutcome.INCONCLUSIVE
    assert any(i.code == "ALL_ZERO_SIGNAL" for i in rep_zero.issues)

    # 2. Amostras não finitas (NaN/Inf) -> INCONCLUSIVE
    non_finite = np.ones(1_024, dtype=np.complex128)
    non_finite[10] = complex(float("nan"), 0.0)
    rep_nan = evaluator.evaluate(iq_samples=non_finite, fft_size=256, num_valid_blocks=4)
    assert rep_nan.scientific_outcome == ScientificOutcome.INCONCLUSIVE
    assert any(i.code == "NON_FINITE_SAMPLES" for i in rep_nan.issues)

    # 3. Dados insuficientes -> INCONCLUSIVE
    rep_short = evaluator.evaluate(
        iq_samples=np.ones(100, dtype=np.complex128) * 0.1,
        fft_size=256,
        num_valid_blocks=0,
    )
    assert rep_short.scientific_outcome == ScientificOutcome.INCONCLUSIVE
    assert any(i.code == "INSUFFICIENT_DATA" for i in rep_short.issues)

    # 4. Descontinuidade entre segmentos -> INCONCLUSIVE
    rep_gap = evaluator.evaluate(
        iq_samples=generate_iq_samples(
            SimulationParams(sample_rate_hz=16_000.0, num_samples=1_024, seed=1, noise_power=0.04)
        ).iq_samples,
        fft_size=256,
        num_valid_blocks=4,
        has_discontinuity=True,
    )
    assert rep_gap.scientific_outcome == ScientificOutcome.INCONCLUSIVE
    assert any(i.code == "SEGMENT_DISCONTINUITY" for i in rep_gap.issues)


def test_quality_evaluator_invalid_spectral_reference_and_digital_clipping_distinction() -> None:
    evaluator = QualityEvaluator()

    # Referência espectral inválida (mediana <= 0)
    bad_spec = SpectrumResult(
        sample_rate_hz=16_000.0,
        fft_size=4,
        num_blocks=1,
        frequency_resolution_hz=4_000.0,
        offset_hz=np.array([-8_000.0, -4_000.0, 0.0, 4_000.0]),
        power_linear=np.array([0.0, 0.0, 0.0, 0.0]),
        median_power_linear=0.0,
        power_db_relative=np.array([0.0, 0.0, 0.0, 0.0]),
        window_name="hann_periodic",
        fft_normalization="test",
        db_reference="test",
    )
    rep_ref = evaluator.evaluate(spectrum=bad_spec, num_valid_blocks=1)
    assert rep_ref.scientific_outcome == ScientificOutcome.INCONCLUSIVE
    assert any(i.code == "INVALID_SPECTRAL_REFERENCE" for i in rep_ref.issues)

    # Indício severo de clipping digital (>= 10%) -> INCONCLUSIVE sem afirmar saturação analógica
    iq_clip = np.clip(
        generate_iq_samples(
            SimulationParams(sample_rate_hz=16_000.0, num_samples=2_048, seed=9, noise_power=4.0)
        ).iq_samples.real,
        -1.0,
        1.0,
    ) + 1j * np.zeros(2_048)
    rep_clip = evaluator.evaluate(iq_samples=iq_clip, fft_size=256, num_valid_blocks=8)
    assert rep_clip.scientific_outcome == ScientificOutcome.INCONCLUSIVE
    clip_issues = [i for i in rep_clip.issues if i.code == "SEVERE_DIGITAL_CLIPPING"]
    assert len(clip_issues) == 1
    assert "não comprova saturação analógica" in clip_issues[0].message
