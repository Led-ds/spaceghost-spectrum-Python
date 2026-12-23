"""Adaptadores de saída: contrato provisório spectrum/v1, artefatos brutos e PNG headless."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure

from spaceghost_spectrum.models import ExperimentCaseResult, IqAnalysisResult

SCHEMA_VERSION_SPECTRUM_V1 = "spectrum/v1"
SOURCE_KIND_SYNTHETIC = "synthetic"
SOURCE_KIND_FILE_IQ = "file_iq"
SUPPORTED_SPECTRUM_V1_SOURCE_KINDS = frozenset({SOURCE_KIND_SYNTHETIC, SOURCE_KIND_FILE_IQ})


def _is_finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def build_spectrum_v1_payload(
    result: ExperimentCaseResult | IqAnalysisResult,
) -> dict[str, Any]:
    """Monta o dicionário exclusivamente derivado conforme contrato provisório spectrum/v1."""
    if isinstance(result, ExperimentCaseResult):
        session_id = result.spec.session_id
        source_kind = SOURCE_KIND_SYNTHETIC
        center_frequency_hz = result.spec.center_frequency_hz
    else:
        session_id = result.session.session_id
        source_kind = result.session.source_kind
        center_frequency_hz = result.session.center_frequency_hz

    payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION_SPECTRUM_V1,
        "session_id": session_id,
        "source_kind": source_kind,
        "sample_rate_hz": float(result.spectrum.sample_rate_hz),
        "fft_size": int(result.spectrum.fft_size),
        "offset_hz": [float(v) for v in result.spectrum.offset_hz.tolist()],
        "power_db_relative": [float(v) for v in result.spectrum.power_db_relative.tolist()],
        "candidate_offset_hz": (
            float(result.detection.candidate_offset_hz)
            if result.detection.candidate_offset_hz is not None
            else None
        ),
        "center_frequency_hz": (
            float(center_frequency_hz) if center_frequency_hz is not None else None
        ),
    }
    validate_spectrum_v1_payload(payload)
    return payload


def validate_spectrum_v1_payload(payload: dict[str, Any]) -> None:
    """Valida estritamente tipos, unidades, monotonicidade, dimensões e finitude de spectrum/v1."""
    expected_keys = {
        "schema_version",
        "session_id",
        "source_kind",
        "sample_rate_hz",
        "fft_size",
        "offset_hz",
        "power_db_relative",
        "candidate_offset_hz",
        "center_frequency_hz",
    }
    if set(payload.keys()) != expected_keys:
        missing = sorted(expected_keys - set(payload.keys()))
        extra = sorted(set(payload.keys()) - expected_keys)
        raise ValueError(f"Chaves inválidas para spectrum/v1. Faltando={missing}, Extras={extra}.")

    if payload["schema_version"] != SCHEMA_VERSION_SPECTRUM_V1:
        raise ValueError(f"schema_version deve ser '{SCHEMA_VERSION_SPECTRUM_V1}'.")
    if not isinstance(payload["session_id"], str) or not payload["session_id"].strip():
        raise ValueError("session_id deve ser uma string não vazia.")
    if payload["source_kind"] not in SUPPORTED_SPECTRUM_V1_SOURCE_KINDS:
        raise ValueError(
            f"source_kind deve ser um de {sorted(SUPPORTED_SPECTRUM_V1_SOURCE_KINDS)}."
        )

    sample_rate_hz = payload["sample_rate_hz"]
    if not _is_finite_number(sample_rate_hz) or sample_rate_hz <= 0.0:
        raise ValueError("sample_rate_hz deve ser um número finito positivo.")

    fft_size = payload["fft_size"]
    if not isinstance(fft_size, int) or isinstance(fft_size, bool) or fft_size <= 0:
        raise ValueError("fft_size deve ser um inteiro positivo.")

    offset_hz = payload["offset_hz"]
    power_db = payload["power_db_relative"]
    if not isinstance(offset_hz, list) or not isinstance(power_db, list):
        raise ValueError("offset_hz e power_db_relative devem ser listas.")
    if len(offset_hz) != fft_size or len(power_db) != fft_size:
        raise ValueError("offset_hz e power_db_relative devem ter comprimento igual a fft_size.")

    if not all(_is_finite_number(v) for v in offset_hz):
        raise ValueError("offset_hz contém valores não numéricos ou não finitos.")
    if not all(_is_finite_number(v) for v in power_db):
        raise ValueError("power_db_relative contém valores não numéricos ou não finitos.")
    if len(offset_hz) > 1 and any(b <= a for a, b in zip(offset_hz, offset_hz[1:], strict=False)):
        raise ValueError("offset_hz deve estar em ordem estritamente crescente.")

    candidate = payload["candidate_offset_hz"]
    if candidate is not None and not _is_finite_number(candidate):
        raise ValueError("candidate_offset_hz deve ser um número finito ou null.")

    center_freq = payload["center_frequency_hz"]
    if center_freq is not None and not _is_finite_number(center_freq):
        raise ValueError("center_frequency_hz deve ser um número finito ou null.")


def export_spectrum_json(
    result: ExperimentCaseResult | IqAnalysisResult,
    output_path: Path,
) -> Path:
    """Exporta o arquivo spectrum.json validado sem permitir NaN/Infinity."""
    payload = build_spectrum_v1_payload(result)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(payload, indent=2, allow_nan=False) + "\n"
    output_path.write_text(serialized, encoding="utf-8")
    return output_path


def export_iq_analysis_metadata(result: IqAnalysisResult, output_path: Path) -> Path:
    """Exporta metadados de proveniência, segmentos e integridade da análise de sessão I/Q."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    sess = result.session
    dsp = result.dsp_params
    spec = result.spectrum
    det = result.detection
    metadata = {
        "session_id": sess.session_id,
        "source_kind": sess.source_kind,
        "input_contract_version": sess.contract_version,
        "provenance": {
            "ingestion_modality": sess.source_kind,
            "scientific_origin": sess.provenance_origin,
            "disclaimer": (
                "Análise derivada em potência relativa à mediana (spectrum/v1). "
                "Não representa calibração física (dBm/K) nem confirmação de HI 21 cm."
            ),
        },
        "source_session": {
            "session_dir": str(sess.session_dir),
            "manifest_file": sess.manifest_path.name,
            "collection_file": (
                sess.collection_path.name if sess.collection_path is not None else None
            ),
            "data_file": sess.segments[0].data_path.name,
            "meta_file": sess.segments[0].meta_path.name,
            "segment_count": len(sess.segments),
            "segments": [
                {
                    "index": seg.index,
                    "name": seg.name,
                    "data": seg.data_path.name,
                    "meta": seg.meta_path.name,
                    "session_sample_offset": seg.session_sample_offset,
                    "sample_count": seg.sample_count,
                    "byte_count": seg.byte_count,
                    "sha256_verified": seg.expected_sha256,
                    "sha512_verified": seg.expected_sha512,
                }
                for seg in sess.segments
            ],
            "datatype": sess.datatype,
            "total_samples": sess.total_samples,
            "total_bytes": sess.total_bytes,
            "sha256_verified": sess.sha256,
            "sha512_verified": sess.sha512,
            "utc_start": sess.utc_start,
            "center_frequency_hz": sess.center_frequency_hz,
            "gain_db": sess.gain_db,
            "pointing": sess.pointing,
        },
        "dsp_params": {
            "sample_rate_hz": dsp.sample_rate_hz,
            "fft_size": dsp.fft_size,
            "num_blocks": dsp.num_blocks,
            "overlap_samples": dsp.overlap_samples,
            "window_name": dsp.window_name,
            "chunk_bytes": result.chunk_bytes,
            "samples_used": result.samples_used,
            "samples_discarded_tail": result.samples_discarded_tail,
            "frequency_resolution_hz": spec.frequency_resolution_hz,
            "fft_normalization": spec.fft_normalization,
            "db_reference": spec.db_reference,
            "median_power_linear": spec.median_power_linear,
        },
        "detection_summary": {
            "threshold_db_relative": det.threshold_db_relative,
            "detected": det.detected,
            "candidate_offset_hz": det.candidate_offset_hz,
            "peak_offset_hz": det.peak_offset_hz,
            "peak_power_db_relative": det.peak_power_db_relative,
        },
        "limitations": [
            "Contrato de saída provisório spectrum/v1 (não substitui Analysis/1).",
            "Potência expressa em dB relativos à mediana linear, nunca dBm ou Kelvin.",
            "Limiar experimental fixo sem caracterização estatística formal (PFA/ROC/CFAR).",
            "Sem remoção automática de DC, mitigação de RFI ou correção Doppler.",
        ],
    }
    output_path.write_text(json.dumps(metadata, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return output_path


def render_iq_spectrum_png(result: IqAnalysisResult, output_path: Path) -> Path:
    """Gera gráfico PNG headless (Agg) para o espectro de uma sessão I/Q importada."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig = Figure(figsize=(10.5, 4.2), dpi=150)
    FigureCanvasAgg(fig)
    ax = fig.subplots(1, 1)

    offset_hz = result.spectrum.offset_hz
    power_db = result.spectrum.power_db_relative
    threshold_db = result.detection.threshold_db_relative

    ax.plot(offset_hz, power_db, color="#1f4e79", linewidth=1.2, label="Potência relativa (dB)")
    ax.axhline(0.0, color="#666666", linestyle=":", linewidth=0.9, label="Mediana (0 dB)")
    ax.axhline(
        threshold_db,
        color="#c0392b",
        linestyle="--",
        linewidth=1.0,
        label=f"Limiar experimental (+{threshold_db:.1f} dB)",
    )

    if result.detection.candidate_offset_hz is not None:
        cand_hz = result.detection.candidate_offset_hz
        peak_db = result.detection.peak_power_db_relative
        ax.axvline(cand_hz, color="#27ae60", linestyle="-.", linewidth=1.0, alpha=0.8)
        ax.scatter(
            [cand_hz],
            [peak_db],
            color="#27ae60",
            s=45,
            zorder=5,
            label=f"Candidato: {cand_hz:+.1f} Hz ({peak_db:+.2f} dB)",
        )
        status_text = f"Candidato: {cand_hz:+.1f} Hz ({peak_db:+.2f} dB)"
    else:
        peak_db = result.detection.peak_power_db_relative
        status_text = f"Sem candidato (pico máximo: {peak_db:+.2f} dB)"

    ax.set_title(
        f"SpaceGhost-Spectrum — Sessão I/Q CU8 '{result.session.session_id}' | {status_text}",
        fontsize=10.5,
        loc="left",
    )
    ax.set_xlabel("Deslocamento de frequência relativo ao centro (Hz)", fontsize=10)
    ax.set_ylabel("Potência rel. mediana (dB)", fontsize=9.5)
    ax.grid(True, linestyle=":", alpha=0.45)
    ax.legend(loc="upper right", fontsize=8.5, framealpha=0.9)
    fig.tight_layout()
    fig.savefig(output_path, format="png")
    return output_path


def export_preserved_inputs(result: ExperimentCaseResult, case_dir: Path) -> tuple[Path, Path]:
    """Preserva amostras I/Q originais (.npz) e metadados (.json) fora do contrato derivado."""
    case_dir.mkdir(parents=True, exist_ok=True)
    samples_path = case_dir / "raw_iq_samples.npz"
    np.savez(samples_path, iq_samples=result.signal.iq_samples)

    sim = result.signal.params
    dsp = result.dsp_params
    spec_res = result.spectrum
    det = result.detection
    metadata = {
        "case_id": result.spec.case_id,
        "session_id": result.spec.session_id,
        "label": result.spec.label,
        "disclaimer": (
            "Dados sintéticos para validação de pipeline DSP (SG-001). "
            "Não representam detecção real de hidrogênio neutro (HI 21 cm)."
        ),
        "simulation_params": {
            "sample_rate_hz": sim.sample_rate_hz,
            "num_samples": sim.num_samples,
            "seed": sim.seed,
            "noise_power_linear": sim.noise_power,
            "tone_offset_hz": sim.tone_offset_hz,
            "tone_amplitude": sim.tone_amplitude,
            "tone_power_linear": sim.tone_power,
            "time_domain_snr_db": sim.time_domain_snr_db,
            "tone_initial_phase_rad": sim.tone_initial_phase_rad,
        },
        "dsp_params": {
            "sample_rate_hz": dsp.sample_rate_hz,
            "fft_size": dsp.fft_size,
            "num_blocks": dsp.num_blocks,
            "overlap_samples": dsp.overlap_samples,
            "window_name": dsp.window_name,
            "frequency_resolution_hz": spec_res.frequency_resolution_hz,
            "fft_normalization": spec_res.fft_normalization,
            "db_reference": spec_res.db_reference,
            "median_power_linear": spec_res.median_power_linear,
        },
        "detection_summary": {
            "threshold_db_relative": det.threshold_db_relative,
            "detected": det.detected,
            "candidate_offset_hz": det.candidate_offset_hz,
            "peak_offset_hz": det.peak_offset_hz,
            "peak_power_db_relative": det.peak_power_db_relative,
        },
    }
    metadata_path = case_dir / "experiment_metadata.json"
    metadata_path.write_text(
        json.dumps(metadata, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    return samples_path, metadata_path


def render_sg001_comparison_png(
    results: tuple[ExperimentCaseResult, ...],
    output_path: Path,
) -> Path:
    """Gera gráfico comparativo PNG em modo headless (backend Agg, sem GUI)."""
    if not results:
        raise ValueError("É necessário ao menos um resultado para gerar o gráfico.")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    num_cases = len(results)
    fig = Figure(figsize=(11.0, 3.4 * num_cases), dpi=150)
    FigureCanvasAgg(fig)
    axes = fig.subplots(num_cases, 1, sharex=True)
    if num_cases == 1:
        axes = [axes]

    for ax, res in zip(axes, results, strict=True):
        offset_hz = res.spectrum.offset_hz
        power_db = res.spectrum.power_db_relative
        threshold_db = res.detection.threshold_db_relative

        ax.plot(offset_hz, power_db, color="#1f4e79", linewidth=1.2, label="Potência relativa (dB)")
        ax.axhline(0.0, color="#666666", linestyle=":", linewidth=0.9, label="Mediana (0 dB)")
        ax.axhline(
            threshold_db,
            color="#c0392b",
            linestyle="--",
            linewidth=1.0,
            label=f"Limiar experimental (+{threshold_db:.1f} dB)",
        )

        if res.detection.candidate_offset_hz is not None:
            cand_hz = res.detection.candidate_offset_hz
            peak_db = res.detection.peak_power_db_relative
            ax.axvline(cand_hz, color="#27ae60", linestyle="-.", linewidth=1.0, alpha=0.8)
            ax.scatter(
                [cand_hz],
                [peak_db],
                color="#27ae60",
                s=45,
                zorder=5,
                label=f"Candidato: {cand_hz:+.1f} Hz ({peak_db:+.2f} dB)",
            )
            status_text = f"Candidato detectado em {cand_hz:+.1f} Hz ({peak_db:+.2f} dB)"
        else:
            peak_db = res.detection.peak_power_db_relative
            status_text = f"Sem candidato (pico máximo: {peak_db:+.2f} dB)"

        ax.set_title(f"{res.spec.label}  |  {status_text}", fontsize=10, loc="left")
        ax.set_ylabel("Potência rel. mediana (dB)", fontsize=9)
        ax.grid(True, linestyle=":", alpha=0.45)
        ax.legend(loc="upper right", fontsize=8, framealpha=0.9)

    axes[-1].set_xlabel("Deslocamento de frequência relativo ao centro (Hz)", fontsize=10)
    fig.suptitle(
        "SpaceGhost-Spectrum — SG-001 (Simulação Sintética I/Q; NÃO é detecção real de HI 21 cm)",
        fontsize=11.5,
        fontweight="bold",
        y=0.99,
    )
    fig.tight_layout(rect=(0.0, 0.0, 1.0, 0.965))
    fig.savefig(output_path, format="png")
    return output_path
