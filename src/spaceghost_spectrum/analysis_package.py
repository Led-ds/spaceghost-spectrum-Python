"""Exportação, validação e publicação atômica do pacote científico `analysis/1`.

Implementa os produtos previstos no Documento Mestre (`RA21-DM-001` §7.1/§7.3) e
Caderno Técnico (`RA21-CT-002` §5.4/§6):
- `analysis-manifest.json` (`schema_version = "analysis/1"`)
- `spectrum.csv` (PSD bilateral em `normalized_iq_power_per_hz`, nunca dBm/K/Jy)
- `quality.json` (`schema_version = "quality/1"`)
- `candidates.json` (`schema_version = "candidates/1"`)

A publicação utiliza diretório de staging no mesmo filesystem seguido de rename atômico,
garantindo que pacotes parciais nunca sejam expostos como concluídos e que análises
anteriores jamais sejam sobrescritas.
"""

from __future__ import annotations

import contextlib
import csv
import fcntl
import hashlib
import json
import math
import os
import re
import secrets
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import matplotlib
import numpy as np
import scipy

from spaceghost_spectrum import __version__
from spaceghost_spectrum.experimental_detection import (
    EXPERIMENTAL_DETECTOR_VERSION,
    ExperimentalDetectionResult,
)
from spaceghost_spectrum.lifecycle import (
    STAGING_LOCK_FILE,
    STAGING_OWNER_FILE,
    AnalysisLock,
    CancellationToken,
    LifecycleState,
    LifecycleTracker,
    fsync_directory,
)
from spaceghost_spectrum.models import IqSessionDescriptor
from spaceghost_spectrum.psd import PSD_ESTIMATOR_VERSION, PSD_UNITS, BilateralPsdResult
from spaceghost_spectrum.quality import ScientificOutcome

SCHEMA_VERSION_ANALYSIS_V1 = "analysis/1"
SCHEMA_VERSION_CANDIDATES_V1 = "candidates/1"
SCHEMA_VERSION_QUALITY_V1 = "quality/1"
SPECTRUM_CSV_SCHEMA = "spectrum_csv/1"
HI_REST_FREQUENCY_HZ = 1_420_405_800.0

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,254}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

_VALIDATED_BASELINE_NOTE = (
    "Validação estatística SG-PROTO-003.2 (commit 64fe64b) aplica-se exclusivamente à "
    "configuração congelada (fs=16 kHz, fft_size=256, num_blocks=32, overlap=0) e às "
    "famílias sintéticas avaliadas; configurações distintas não herdam essa alegação."
)


@dataclass(frozen=True)
class ScientificAnalysisResult:
    """Resultado consolidado de uma análise científica para publicação em `analysis/1`."""

    analysis_id: str
    session_id: str
    created_at_utc: str
    completed_at_utc: str
    psd: BilateralPsdResult
    detection: ExperimentalDetectionResult
    session: IqSessionDescriptor | None
    capture_manifest_sha256: str | None
    center_frequency_hz: float | None
    ingestion_modality: str  # "file_iq" | "synthetic"
    scientific_origin: str  # "synthetic" | "file_iq"
    input_contract_version: str
    source_session_ref: str


@dataclass(frozen=True)
class PublishedAnalysisPackage:
    """Referência a um pacote `analysis/1` publicado atomicamente."""

    analysis_id: str
    package_dir: Path
    manifest_path: Path
    spectrum_csv_path: Path
    quality_json_path: Path
    candidates_json_path: Path


def generate_analysis_id(prefix: str = "analysis") -> str:
    """Gera identificador único e seguro para evitar colisões sem sobrescrever execuções."""
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    nonce = secrets.token_hex(4)
    candidate = f"{prefix}-{ts}-{nonce}"
    validate_analysis_id(candidate)
    return candidate


def validate_analysis_id(analysis_id: str) -> None:
    """Valida que `analysis_id` é um identificador seguro (sem path traversal ou barras)."""
    if not isinstance(analysis_id, str) or not _SAFE_ID_RE.match(analysis_id):
        raise ValueError(
            f"analysis_id inválido ou inseguro: {analysis_id!r} "
            "(use apenas letras, dígitos, '.', '_' e '-')."
        )


def _is_finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _get_git_commit() -> str | None:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], text=True, stderr=subprocess.DEVNULL
        ).strip()
    except Exception:
        return None


def _build_limitations(result: ScientificAnalysisResult) -> list[str]:
    """Constrói lista explícita de limitações científicas preservadas no pacote."""
    lims = [
        "Contrato analysis/1 proposto (RA21-DM-001 §7.3 / RA21-CT-002); "
        "pendente de ratificação conjunta com o consumidor Java (Impossibles-Observatory).",
        "PSD expressa em unidades digitais normalizadas por Hz (normalized_iq_power_per_hz); "
        "não representa unidades físicas calibradas (dBm, Kelvin ou Jansky).",
        "Não representa detecção astronômica confirmada de hidrogênio neutro (HI 21 cm).",
        _VALIDATED_BASELINE_NOTE,
        "Estimativa de FWHM por segundo momento possui dispersão crescente em perfis largos "
        "de baixo excesso espectral (ex.: peak_excess_ratio <= 1,5), sujeitos a fragmentação.",
    ]
    if (
        result.psd.sample_rate_hz != 16_000.0
        or result.psd.fft_size != 256
        or result.psd.num_segments != 32
        or result.psd.overlap_samples != 0
    ):
        lims.append(
            "Configuração DSP difere da baseline validada no SG-PROTO-003.2 "
            "(fs=16 kHz, N=256, M=32, overlap=0); desempenho estatístico não homologado aqui."
        )
    if result.center_frequency_hz is None:
        lims.append(
            "center_frequency_hz desconhecida (null): eixo frequency_hz em spectrum.csv "
            "opera em Hz relativos à banda base (frequency_axis_kind=relative_baseband_hz)."
        )
    return lims


def build_quality_v1_payload(result: ScientificAnalysisResult) -> dict[str, Any]:
    """Constrói o payload `quality/1` preservando máscaras, métricas e motivos de inconclusão."""
    q = result.detection.quality_report
    valid_mask = result.detection.valid_mask
    total_bins = int(valid_mask.size)
    unmasked_bins = int(np.sum(valid_mask))
    masked_bins = total_bins - unmasked_bins
    cfg = result.detection.config

    inconclusive_reasons = [i.message for i in q.issues if i.severity == "error"]
    if (
        result.detection.scientific_outcome == ScientificOutcome.INCONCLUSIVE
        and not inconclusive_reasons
    ):
        inconclusive_reasons.append(
            "Critérios mínimos de qualidade ou bins não mascarados não atendidos."
        )

    payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION_QUALITY_V1,
        "analysis_id": result.analysis_id,
        "operational_status": result.detection.operational_status.value,
        "scientific_outcome": result.detection.scientific_outcome.value,
        "is_scientifically_valid": q.is_scientifically_valid,
        "mask_summary": {
            "total_bins": total_bins,
            "unmasked_bins": unmasked_bins,
            "masked_bins": masked_bins,
            "mask_dc": bool(cfg.mask_dc),
            "dc_mask_half_width_hz": float(cfg.dc_mask_half_width_hz),
        },
        "metrics": dict(q.metrics),
        "issues": [
            {"code": i.code, "severity": i.severity, "message": i.message} for i in q.issues
        ],
        "metadata_limitations": list(q.metadata_limitations),
        "inconclusive_reasons": inconclusive_reasons,
    }
    validate_quality_v1_payload(payload)
    return payload


def build_candidates_v1_payload(result: ScientificAnalysisResult) -> dict[str, Any]:
    """Constrói o payload `candidates/1` (sempre vazio se `scientific_outcome != CANDIDATE`)."""
    det = result.detection
    cfg = det.config
    # Invariante científica: jamais publicar candidatos válidos quando qualidade falha
    effective_candidates = (
        det.candidates if det.scientific_outcome == ScientificOutcome.CANDIDATE else ()
    )
    cf = result.center_frequency_hz

    cand_list = []
    for c in effective_candidates:
        abs_freq = float(cf + c.center_offset_hz) if cf is not None else None
        metric_val = max(c.peak_z_score, c.integrated_z_score)
        flags: list[str] = []
        if c.width_hz is None:
            flags.append("WIDTH_UNRESOLVABLE")
        if result.scientific_origin == "synthetic":
            flags.append("SYNTHETIC_DATA_NOT_HI_OBSERVATION")
        cand_list.append(
            {
                "candidate_id": c.candidate_id,
                "feature_class": c.feature_class,
                "center_offset_hz": float(c.center_offset_hz),
                "center_frequency_hz": abs_freq,
                "peak_offset_hz": float(c.peak_offset_hz),
                "center_estimator": "excess_linear_weighted_centroid",
                "width_hz": float(c.width_hz) if c.width_hz is not None else None,
                "width_definition": c.width_definition,
                "num_bins": int(c.num_bins),
                "detection_metric": float(metric_val),
                "metric_unit": "robust_z_score_sigma",
                "peak_z_score": float(c.peak_z_score),
                "integrated_z_score": float(c.integrated_z_score),
                "peak_excess_db": float(c.peak_excess_db),
                "start_offset_hz": float(c.start_offset_hz),
                "end_offset_hz": float(c.end_offset_hz),
                "flags": flags,
            }
        )

    payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION_CANDIDATES_V1,
        "analysis_id": result.analysis_id,
        "detector_version": EXPERIMENTAL_DETECTOR_VERSION,
        "scientific_outcome": det.scientific_outcome.value,
        "candidate_count": len(cand_list),
        "search_region_hz": [float(cfg.search_min_hz), float(cfg.search_max_hz)],
        "baseline_method": "iterative_mad_clipped_linear_regression_db",
        "detector_config": asdict(cfg),
        "candidates": cand_list,
        "limitations": _build_limitations(result),
    }
    validate_candidates_v1_payload(payload)
    return payload


def _serialize_spectrum_csv(result: ScientificAnalysisResult, path: Path) -> None:
    """Grava `spectrum.csv` com cabeçalho versionado, PSD linear e flag `is_valid`."""
    psd = result.psd
    valid_mask = result.detection.valid_mask
    cf = result.center_frequency_hz

    with path.open("w", encoding="utf-8", newline="") as fh:
        fh.write(
            f"# schema={SPECTRUM_CSV_SCHEMA} "
            f"estimator={psd.estimator_version} "
            f"units={psd.units} "
            f"scale=linear "
            f"window={psd.window_name} "
            f"fft_size={psd.fft_size} "
            f"overlap_samples={psd.overlap_samples}\n"
        )
        writer = csv.writer(fh)
        writer.writerow(["frequency_hz", "offset_hz", "spectral_value", "is_valid"])
        for off, val, mask_ok in zip(
            psd.offset_hz.tolist(),
            psd.psd_linear.tolist(),
            valid_mask.tolist(),
            strict=True,
        ):
            is_finite = math.isfinite(off) and math.isfinite(val)
            freq_hz = (cf + off) if cf is not None else off
            is_valid = bool(mask_ok and is_finite)
            # Valores não finitos jamais são convertidos silenciosamente em zero
            spec_str = f"{val:.12e}" if is_finite else ""
            writer.writerow([f"{freq_hz:.6f}", f"{off:.6f}", spec_str, str(is_valid).lower()])


def validate_quality_v1_payload(payload: dict[str, Any]) -> None:
    """Valida estritamente o payload `quality/1`."""
    required = {
        "schema_version",
        "analysis_id",
        "operational_status",
        "scientific_outcome",
        "is_scientifically_valid",
        "mask_summary",
        "metrics",
        "issues",
        "metadata_limitations",
        "inconclusive_reasons",
    }
    if set(payload.keys()) != required:
        raise ValueError("Chaves inválidas no payload quality/1.")
    if payload["schema_version"] != SCHEMA_VERSION_QUALITY_V1:
        raise ValueError("schema_version de quality.json deve ser 'quality/1'.")
    if payload["scientific_outcome"] not in {"CANDIDATE", "NO_CANDIDATE", "INCONCLUSIVE"}:
        raise ValueError("scientific_outcome inválido em quality/1.")
    if not payload["is_scientifically_valid"] and payload["scientific_outcome"] != "INCONCLUSIVE":
        raise ValueError("Dados inválidos devem produzir scientific_outcome='INCONCLUSIVE'.")


def validate_candidates_v1_payload(payload: dict[str, Any]) -> None:
    """Valida estritamente o payload `candidates/1` e a finitude dos valores numéricos."""
    required = {
        "schema_version",
        "analysis_id",
        "detector_version",
        "scientific_outcome",
        "candidate_count",
        "search_region_hz",
        "baseline_method",
        "detector_config",
        "candidates",
        "limitations",
    }
    if set(payload.keys()) != required:
        raise ValueError("Chaves inválidas no payload candidates/1.")
    if payload["schema_version"] != SCHEMA_VERSION_CANDIDATES_V1:
        raise ValueError("schema_version de candidates.json deve ser 'candidates/1'.")
    if payload["candidate_count"] != len(payload["candidates"]):
        raise ValueError("candidate_count diverge do comprimento de candidates[].")
    if payload["scientific_outcome"] != "CANDIDATE" and payload["candidate_count"] > 0:
        raise ValueError(
            "Não é permitido publicar candidatos quando scientific_outcome != CANDIDATE."
        )
    for c in payload["candidates"]:
        for key in (
            "center_offset_hz",
            "peak_offset_hz",
            "detection_metric",
            "peak_z_score",
            "integrated_z_score",
            "peak_excess_db",
            "start_offset_hz",
            "end_offset_hz",
        ):
            if not _is_finite_number(c[key]):
                raise ValueError(f"Valor não finito em candidates[].{key}.")
        if c["width_hz"] is not None and not _is_finite_number(c["width_hz"]):
            raise ValueError("width_hz deve ser finito ou null.")
        if c["center_frequency_hz"] is not None and not _is_finite_number(c["center_frequency_hz"]):
            raise ValueError("center_frequency_hz deve ser finito ou null.")


def validate_analysis_manifest_v1(manifest: dict[str, Any]) -> None:
    """Valida estritamente o manifesto `analysis/1`, caminhos relativos e hashes SHA-256."""
    required = {
        "schema_version",
        "analysis_id",
        "session_id",
        "operational_status",
        "scientific_outcome",
        "created_at_utc",
        "completed_at_utc",
        "provenance",
        "parameters",
        "references",
        "quality",
        "result",
        "artifacts",
        "limitations",
    }
    if set(manifest.keys()) != required:
        missing = sorted(required - set(manifest.keys()))
        extra = sorted(set(manifest.keys()) - required)
        raise ValueError(f"Manifesto analysis/1 inválido: Faltando={missing}, Extras={extra}.")
    if manifest["schema_version"] != SCHEMA_VERSION_ANALYSIS_V1:
        raise ValueError("schema_version deve ser 'analysis/1'.")
    validate_analysis_id(manifest["analysis_id"])

    params = manifest["parameters"]
    if params["units"] != PSD_UNITS:
        raise ValueError(f"Unidade inválida em analysis/1: {params['units']!r}.")
    if params["estimator_version"] != PSD_ESTIMATOR_VERSION:
        raise ValueError("estimator_version inválido em analysis/1.")
    if params["detector_version"] != EXPERIMENTAL_DETECTOR_VERSION:
        raise ValueError("detector_version inválido em analysis/1.")
    if not _is_finite_number(params["sample_rate_hz"]) or params["sample_rate_hz"] <= 0.0:
        raise ValueError("sample_rate_hz deve ser finito positivo.")

    artifacts = manifest["artifacts"]
    if not isinstance(artifacts, list) or len(artifacts) < 3:
        raise ValueError(
            "analysis/1 deve referenciar spectrum.csv, quality.json e candidates.json."
        )
    seen_paths: set[str] = set()
    for art in artifacts:
        rel_path = art.get("path")
        if not isinstance(rel_path, str) or not _SAFE_FILENAME_RE.match(rel_path):
            raise ValueError(f"Caminho de artefato inseguro em analysis/1: {rel_path!r}.")
        if rel_path == "analysis-manifest.json":
            raise ValueError("Manifesto não deve incluir auto-hash de analysis-manifest.json.")
        if rel_path in seen_paths:
            raise ValueError(f"Artefato duplicado em analysis/1: {rel_path!r}.")
        seen_paths.add(rel_path)
        if not isinstance(art.get("sha256"), str) or not _SHA256_RE.match(art["sha256"]):
            raise ValueError(f"SHA-256 inválido para artefato {rel_path!r}.")
        if not isinstance(art.get("byte_count"), int) or art["byte_count"] <= 0:
            raise ValueError(f"byte_count inválido para artefato {rel_path!r}.")

    expected_products = {"spectrum.csv", "quality.json", "candidates.json"}
    if not expected_products.issubset(seen_paths):
        raise ValueError(
            f"Produtos obrigatórios ausentes: {sorted(expected_products - seen_paths)}."
        )


def validate_published_analysis_package(
    package_dir: Path,
    *,
    expected_analysis_id: str | None = None,
) -> dict[str, Any]:
    """Valida integralmente um pacote `analysis/1` publicado em disco.

    Verifica schemas, coerência cruzada de `analysis_id` e `scientific_outcome`, tamanhos
    exatos, hashes SHA-256 de todos os artefatos referenciados e formato de `spectrum.csv`.
    Jamais confia apenas na existência de `analysis-manifest.json`.
    """
    pkg = Path(package_dir)
    if pkg.is_symlink() or not pkg.is_dir():
        raise ValueError(f"Diretório de pacote inválido ou symlink: {pkg}")

    manifest_path = pkg / "analysis-manifest.json"
    if manifest_path.is_symlink() or not manifest_path.is_file():
        raise FileNotFoundError(f"Manifesto ausente ou inválido em {pkg}")

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Manifesto JSON corrompido em {manifest_path}: {exc}") from exc
    if not isinstance(manifest, dict):
        raise ValueError("analysis-manifest.json deve conter um objeto JSON.")

    validate_analysis_manifest_v1(manifest)
    if expected_analysis_id is not None and manifest["analysis_id"] != expected_analysis_id:
        raise ValueError(
            f"analysis_id do manifesto ({manifest['analysis_id']!r}) diverge do esperado "
            f"({expected_analysis_id!r})."
        )

    resolved_pkg = pkg.resolve()
    for art in manifest["artifacts"]:
        rel_name = art["path"]
        art_path = pkg / rel_name
        if art_path.is_symlink() or not art_path.is_file():
            raise ValueError(f"Artefato ausente ou symlink: {rel_name}")
        if art_path.resolve().parent != resolved_pkg:
            raise ValueError(f"Artefato escapa do diretório do pacote: {rel_name}")

        raw_bytes = art_path.read_bytes()
        if len(raw_bytes) != art["byte_count"]:
            raise ValueError(
                f"Tamanho divergente em {rel_name}: lidos {len(raw_bytes)} B, "
                f"esperados {art['byte_count']} B."
            )
        actual_sha256 = hashlib.sha256(raw_bytes).hexdigest()
        if actual_sha256 != art["sha256"]:
            raise ValueError(
                f"SHA-256 divergente em {rel_name}: calculado={actual_sha256}, "
                f"esperado={art['sha256']}."
            )

    quality_doc = json.loads((pkg / "quality.json").read_text(encoding="utf-8"))
    validate_quality_v1_payload(quality_doc)
    candidates_doc = json.loads((pkg / "candidates.json").read_text(encoding="utf-8"))
    validate_candidates_v1_payload(candidates_doc)

    # Coerência cruzada entre manifesto, quality.json e candidates.json
    if (
        quality_doc["analysis_id"] != manifest["analysis_id"]
        or candidates_doc["analysis_id"] != manifest["analysis_id"]
    ):
        raise ValueError("Inconsistência de analysis_id entre manifesto, quality e candidates.")
    if (
        quality_doc["scientific_outcome"] != manifest["scientific_outcome"]
        or candidates_doc["scientific_outcome"] != manifest["scientific_outcome"]
        or manifest["result"]["scientific_outcome"] != manifest["scientific_outcome"]
    ):
        raise ValueError("Inconsistência de scientific_outcome entre os produtos do pacote.")
    if candidates_doc["candidate_count"] != manifest["result"]["candidate_count"]:
        raise ValueError("Inconsistência de candidate_count entre manifesto e candidates.json.")

    # Verifica cabeçalho versionado e contagem de bins em spectrum.csv
    csv_lines = (pkg / "spectrum.csv").read_text(encoding="utf-8").splitlines()
    if len(csv_lines) < 2 or not csv_lines[0].startswith(f"# schema={SPECTRUM_CSV_SCHEMA} "):
        raise ValueError("Cabeçalho versionado inválido em spectrum.csv.")
    expected_rows = int(manifest["parameters"]["fft_size"])
    data_rows = len(csv_lines) - 2
    if data_rows != expected_rows:
        raise ValueError(
            f"Contagem de linhas em spectrum.csv ({data_rows}) diverge de fft_size={expected_rows}."
        )

    return manifest


def _fsync_file(path: Path) -> None:
    with path.open("rb") as fh:
        os.fsync(fh.fileno())


def _write_json_strict(path: Path, payload: dict[str, Any]) -> None:
    serialized = json.dumps(payload, indent=2, allow_nan=False) + "\n"
    path.write_text(serialized, encoding="utf-8")
    _fsync_file(path)


def publish_analysis_package(
    result: ScientificAnalysisResult,
    output_root: Path,
    *,
    cancellation_token: CancellationToken | None = None,
    tracker: LifecycleTracker | None = None,
    run_token: str | None = None,
    acquire_lock: bool = True,
    before_publish_hook: Callable[[Path], None] | None = None,
    after_markers_removed_hook: Callable[[Path], None] | None = None,
    after_publish_hook: Callable[[Path], None] | None = None,
) -> PublishedAnalysisPackage:
    """Grava produtos `analysis/1` em staging no mesmo filesystem e publica atomicamente.

    Garantias operacionais:
    - Exclusão mútua entre processos via `AnalysisLock` (`fcntl.flock`) por `analysis_id`.
    - Proteção contra colisão: levanta `FileExistsError` se `<output_root>/<analysis_id>` existir
      (inclusive diretório vazio ou arquivo inesperado), preservando resultados anteriores.
    - Marcador de propriedade `.staging-owner.json` e `.staging.lock` durante staging para
      recuperação conservadora de diretórios abandonados (removidos antes do `rename`).
    - Ponto de publicação definitivo: `staging_dir.rename(final_dir)`. Cancelamentos antes
      deste ponto removem o staging; sinais ou falhas após este ponto preservam o pacote
      publicado reconciliando o estado em disco.
    """
    validate_analysis_id(result.analysis_id)
    root = Path(output_root)
    root.mkdir(parents=True, exist_ok=True)
    effective_run_token = (
        run_token or (tracker.run_token if tracker is not None else secrets.token_hex(8))
    )

    lock_cm = (
        AnalysisLock(root, result.analysis_id, effective_run_token)
        if acquire_lock
        else contextlib.nullcontext()
    )

    with lock_cm:
        final_dir = root / result.analysis_id
        if final_dir.exists() or final_dir.is_symlink():
            raise FileExistsError(
                f"Destino de análise já existe (sobrescrita proibida): {final_dir}"
            )

        if cancellation_token is not None:
            cancellation_token.check_cancelled()
        if tracker is not None:
            tracker.transition(LifecycleState.EXPORTING)

        staging_dir = root / f".tmp-analysis-{result.analysis_id}-{secrets.token_hex(6)}"
        staging_dir.mkdir(parents=True, exist_ok=False)
        if tracker is not None:
            # Registra o nome exato do staging no status operacional para permitir recuperação
            # segura mesmo se houver SIGKILL na janela entre remoção de marcadores e rename
            tracker.set_staging_dir_name(staging_dir.name)
        staging_lock_fd: int | None = None
        published = False

        try:
            # Registra prova de propriedade e lock vivo do staging para recuperação segura
            owner_path = staging_dir / STAGING_OWNER_FILE
            lock_path = staging_dir / STAGING_LOCK_FILE
            staging_lock_fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o644)
            fcntl.flock(staging_lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            owner_path.write_text(
                json.dumps(
                    {
                        "analysis_id": result.analysis_id,
                        "run_token": effective_run_token,
                        "created_at_utc": datetime.now(timezone.utc).isoformat(),
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            _fsync_file(owner_path)

            spectrum_path = staging_dir / "spectrum.csv"
            quality_path = staging_dir / "quality.json"
            candidates_path = staging_dir / "candidates.json"
            manifest_path = staging_dir / "analysis-manifest.json"

            # 1. Grava os três produtos científicos verificando cancelamento entre arquivos
            _serialize_spectrum_csv(result, spectrum_path)
            _fsync_file(spectrum_path)
            if cancellation_token is not None:
                cancellation_token.check_cancelled()

            quality_payload = build_quality_v1_payload(result)
            _write_json_strict(quality_path, quality_payload)
            if cancellation_token is not None:
                cancellation_token.check_cancelled()

            candidates_payload = build_candidates_v1_payload(result)
            _write_json_strict(candidates_path, candidates_payload)
            if cancellation_token is not None:
                cancellation_token.check_cancelled()

            # 2. Calcula hashes SHA-256 dos produtos gravados
            def _art_entry(
                p: Path, media_type: str, desc: str, units: str | None
            ) -> dict[str, Any]:
                raw = p.read_bytes()
                return {
                    "path": p.name,
                    "media_type": media_type,
                    "sha256": hashlib.sha256(raw).hexdigest(),
                    "byte_count": len(raw),
                    "description": desc,
                    "units": units,
                }

            artifacts = [
                _art_entry(
                    spectrum_path,
                    "text/csv",
                    "PSD bilateral média linear (janela Hann periódica)",
                    result.psd.units,
                ),
                _art_entry(
                    quality_path,
                    "application/json",
                    "Relatório de qualidade científica, máscaras e alertas",
                    None,
                ),
                _art_entry(
                    candidates_path,
                    "application/json",
                    "Candidatos espectrais descritivos (sem classificação astrofísica)",
                    "Hz / robust_z_score_sigma",
                ),
            ]

            # 3. Monta e valida analysis-manifest.json
            cfg_dict = asdict(result.detection.config)
            config_sha256 = hashlib.sha256(
                json.dumps(
                    {
                        "sample_rate_hz": result.psd.sample_rate_hz,
                        "fft_size": result.psd.fft_size,
                        "overlap_samples": result.psd.overlap_samples,
                        "window_name": result.psd.window_name,
                        "detector_config": cfg_dict,
                    },
                    sort_keys=True,
                    allow_nan=False,
                ).encode("utf-8")
            ).hexdigest()

            sess = result.session
            segment_hashes = (
                [
                    {
                        "index": seg.index,
                        "name": seg.name,
                        "sha256": seg.expected_sha256,
                        "sha512": seg.expected_sha512,
                    }
                    for seg in sess.segments
                ]
                if sess is not None
                else []
            )

            q = result.detection.quality_report
            dc_policy = (
                f"masked_within_plus_minus_{result.detection.config.dc_mask_half_width_hz}Hz"
                if result.detection.config.mask_dc
                else "none"
            )
            manifest_payload: dict[str, Any] = {
                "schema_version": SCHEMA_VERSION_ANALYSIS_V1,
                "analysis_id": result.analysis_id,
                "session_id": result.session_id,
                "operational_status": result.detection.operational_status.value,
                "scientific_outcome": result.detection.scientific_outcome.value,
                "created_at_utc": result.created_at_utc,
                "completed_at_utc": result.completed_at_utc,
                "provenance": {
                    "source_session_ref": result.source_session_ref,
                    "input_contract_version": result.input_contract_version,
                    "ingestion_modality": result.ingestion_modality,
                    "scientific_origin": result.scientific_origin,
                    "capture_manifest_sha256": result.capture_manifest_sha256,
                    "raw_data_sha256": sess.sha256 if sess is not None else None,
                    "raw_data_sha512": sess.sha512 if sess is not None else None,
                    "segment_count": len(sess.segments) if sess is not None else 0,
                    "segment_hashes": segment_hashes,
                    "software": {
                        "name": "spaceghost-spectrum",
                        "version": __version__,
                        "git_commit": _get_git_commit(),
                    },
                    "dependencies": {
                        "python": sys.version.split()[0],
                        "numpy": np.__version__,
                        "scipy": scipy.__version__,
                        "matplotlib": matplotlib.__version__,
                    },
                },
                "parameters": {
                    "sample_rate_hz": float(result.psd.sample_rate_hz),
                    "fft_size": int(result.psd.fft_size),
                    "overlap_samples": int(result.psd.overlap_samples),
                    "step_samples": int(result.psd.step_samples),
                    "window_name": result.psd.window_name,
                    "dc_policy": dc_policy,
                    "estimator_version": result.psd.estimator_version,
                    "normalization": result.psd.normalization,
                    "averaging": "linear_power_mean",
                    "units": result.psd.units,
                    "bin_spacing_hz": float(result.psd.bin_spacing_hz),
                    "enbw_bins": float(result.psd.enbw_bins),
                    "enbw_hz": float(result.psd.enbw_hz),
                    "samples_processed": int(result.psd.samples_processed),
                    "samples_discarded_tail": int(result.psd.samples_discarded_tail),
                    "valid_windows": int(result.psd.num_segments),
                    "search_region_hz": [
                        float(result.detection.config.search_min_hz),
                        float(result.detection.config.search_max_hz),
                    ],
                    "detector_version": EXPERIMENTAL_DETECTOR_VERSION,
                    "detector_config": cfg_dict,
                    "config_sha256": config_sha256,
                },
                "references": {
                    "center_frequency_hz": (
                        float(result.center_frequency_hz)
                        if result.center_frequency_hz is not None
                        else None
                    ),
                    "frequency_axis_kind": (
                        "absolute_observed_hz"
                        if result.center_frequency_hz is not None
                        else "relative_baseband_hz"
                    ),
                    "frequency_reference": (
                        "TOPOCENTRIC_UNCORRECTED"
                        if result.center_frequency_hz is not None
                        else "UNKNOWN"
                    ),
                    "rest_frequency_hz": HI_REST_FREQUENCY_HZ,
                    "doppler_correction": "NONE",
                },
                "quality": {
                    "is_scientifically_valid": q.is_scientifically_valid,
                    "quality_status": result.detection.operational_status.value,
                    "warnings": [i.code for i in q.issues if i.severity == "warning"],
                    "errors": [i.code for i in q.issues if i.severity == "error"],
                    "effective_segments": int(result.psd.num_segments),
                    "excluded_segments": 0,
                    "mask_summary": quality_payload["mask_summary"],
                },
                "result": {
                    "scientific_outcome": result.detection.scientific_outcome.value,
                    "candidate_count": int(candidates_payload["candidate_count"]),
                    "detector_version": EXPERIMENTAL_DETECTOR_VERSION,
                },
                "artifacts": artifacts,
                "limitations": _build_limitations(result),
            }
            validate_analysis_manifest_v1(manifest_payload)
            _write_json_strict(manifest_path, manifest_payload)

            if before_publish_hook is not None:
                before_publish_hook(staging_dir)

            # 4. Última verificação cooperativa antes do ponto definitivo de publicação
            if cancellation_token is not None:
                cancellation_token.check_cancelled()
            if tracker is not None:
                tracker.transition(LifecycleState.PUBLISHING)

            # Remove marcadores internos de staging antes do rename para manter pacote canônico
            owner_path.unlink(missing_ok=True)
            if staging_lock_fd is not None:
                os.close(staging_lock_fd)
                staging_lock_fd = None
            lock_path.unlink(missing_ok=True)
            fsync_directory(staging_dir)

            if after_markers_removed_hook is not None:
                after_markers_removed_hook(staging_dir)

            if final_dir.exists() or final_dir.is_symlink():
                raise FileExistsError(f"Destino de análise já existe: {final_dir}")

            # PONTO DE PUBLICAÇÃO DEFINITIVO (rename atômico POSIX no mesmo filesystem)
            staging_dir.rename(final_dir)
            published = True
            fsync_directory(root)
            if tracker is not None:
                tracker.set_staging_dir_name(None)

            if after_publish_hook is not None:
                after_publish_hook(final_dir)
        except Exception:
            if staging_lock_fd is not None:
                os.close(staging_lock_fd)
                staging_lock_fd = None
            if not published:
                shutil.rmtree(staging_dir, ignore_errors=True)
            raise

    return PublishedAnalysisPackage(
        analysis_id=result.analysis_id,
        package_dir=final_dir,
        manifest_path=final_dir / "analysis-manifest.json",
        spectrum_csv_path=final_dir / "spectrum.csv",
        quality_json_path=final_dir / "quality.json",
        candidates_json_path=final_dir / "candidates.json",
    )
