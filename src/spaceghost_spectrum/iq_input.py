"""Adaptador de entrada isolado para sessões SigMF CU8 do Herculoids-Capture.

Suporta os contratos `0.1.0-provisional` (legado, segmento único) e `capture/1`
(segmento único e multissegmento com `recording.sigmf-collection`), com verificação
incremental de integridade (SHA-256/SHA-512 por segmento e global) e leitura em streaming.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from spaceghost_spectrum.dsp import LinearPowerSpectrumAccumulator
from spaceghost_spectrum.lifecycle import CancellationToken
from spaceghost_spectrum.models import (
    IqSegmentDescriptor,
    IqSessionDescriptor,
    LoadedIqSession,
)
from spaceghost_spectrum.psd import BilateralPsdAccumulator

HERCULOIDS_CONTRACT_VERSION = "0.1.0-provisional"
HERCULOIDS_CAPTURE_V1_CONTRACT = "capture/1"
SUPPORTED_CONTRACT_VERSIONS = frozenset(
    {HERCULOIDS_CONTRACT_VERSION, HERCULOIDS_CAPTURE_V1_CONTRACT}
)
SIGMF_EXPECTED_VERSION = "1.2.0"
CU8_DATATYPE = "cu8"
CU8_BYTES_PER_SAMPLE = 2
CU8_OFFSET = 127.5
CU8_SCALE = 127.5
DEFAULT_STREAM_CHUNK_BYTES = 65_536  # 64 KiB = 32.768 amostras complexas por bloco de leitura
SUPPORTED_SOURCE_KINDS = frozenset({"file_iq"})

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_SHA512_RE = re.compile(r"^[0-9a-f]{128}$")
_SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,254}$")
_CAPTURE_V1_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")

_MANIFEST_PROVISIONAL_KEYS = frozenset(
    {
        "contract_version",
        "session_id",
        "source_kind",
        "utc_start",
        "center_frequency_hz",
        "gain_db",
        "sample_rate_hz",
        "pointing",
        "datatype",
        "iq_encoding",
        "total_samples",
        "total_bytes",
        "integrity",
        "status",
        "files",
    }
)
_MANIFEST_CAPTURE_V1_KEYS = _MANIFEST_PROVISIONAL_KEYS | frozenset({"segments"})
_SEGMENT_REQUIRED_KEYS = frozenset(
    {
        "index",
        "name",
        "data",
        "meta",
        "session_sample_offset",
        "sample_count",
        "byte_count",
        "sha256",
        "sha512",
    }
)
_IQ_ENCODING_REQUIRED_KEYS = frozenset({"format", "bytes_per_sample", "order", "offset", "scale"})
_INTEGRITY_REQUIRED_KEYS = frozenset(
    {"algorithm", "recording_data_sha256", "recording_data_sha512"}
)
_FILES_PROVISIONAL_KEYS = frozenset({"data", "meta", "manifest"})
_FILES_CAPTURE_V1_ALLOWED_KEYS = frozenset({"data", "meta", "collection", "manifest"})
_POINTING_ALLOWED_KEYS = frozenset({"ra_deg", "dec_deg", "az_deg", "el_deg", "frame"})


def _is_finite_number(value: Any) -> bool:
    """Verifica se o valor é int/float (não bool) finito."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _is_non_negative_int(value: Any) -> bool:
    """Verifica se o valor é inteiro não negativo (excluindo bool)."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _is_positive_int(value: Any) -> bool:
    """Verifica se o valor é inteiro estritamente positivo (excluindo bool)."""
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _resolve_safe_session_file(session_dir: Path, filename: Any, label: str) -> Path:
    """Valida e resolve nome de arquivo relativo estritamente contido em `session_dir`.

    Rejeita caminhos absolutos, separadores de diretório, `..`, symlinks e qualquer
    referência que escape do diretório autorizado da sessão.
    """
    if not isinstance(filename, str) or not filename:
        raise ValueError(f"Nome de arquivo inválido para {label}: {filename!r}.")
    if (
        Path(filename).is_absolute()
        or "/" in filename
        or "\\" in filename
        or ".." in filename
        or not _SAFE_FILENAME_RE.match(filename)
    ):
        raise ValueError(
            f"Caminho inseguro rejeitado para {label}: {filename!r} "
            "(apenas nomes relativos simples dentro do diretório da sessão são permitidos)."
        )

    candidate = session_dir / filename
    if candidate.is_symlink():
        raise ValueError(f"Link simbólico não permitido para {label}: {candidate}.")

    resolved_root = session_dir.resolve()
    resolved_candidate = candidate.resolve()
    if resolved_candidate.parent != resolved_root:
        raise ValueError(
            f"Referência para {label} escapa do diretório autorizado da sessão: {filename!r}."
        )
    if not candidate.is_file():
        raise FileNotFoundError(f"Arquivo obrigatório ausente ({label}): {candidate}")
    return candidate


def decode_cu8_bytes(
    raw_bytes: bytes | bytearray | memoryview | NDArray[np.uint8],
    *,
    offset: float = CU8_OFFSET,
    scale: float = CU8_SCALE,
) -> NDArray[np.complex128]:
    """Converte bytes intercalados CU8 ([I_0, Q_0, I_1, Q_1, ...]) em I/Q complex128 normalizado.

    Convenção contratual do Herculoids-Capture (SigMF cu8):
        I[n] = (raw[2n]     - 127.5) / 127.5
        Q[n] = (raw[2n + 1] - 127.5) / 127.5
        z[n] = I[n] + 1j * Q[n]

    O vetor resultante é marcado como somente leitura.
    """
    if not _is_finite_number(offset):
        raise ValueError("offset de decodificação CU8 deve ser um número finito.")
    if not _is_finite_number(scale) or scale <= 0.0:
        raise ValueError("scale de decodificação CU8 deve ser um número finito positivo.")

    if isinstance(raw_bytes, np.ndarray):
        if raw_bytes.ndim != 1 or raw_bytes.dtype != np.uint8:
            raise ValueError("Array bruto CU8 deve ser 1D com dtype uint8.")
        raw = raw_bytes
    else:
        raw = np.frombuffer(raw_bytes, dtype=np.uint8)

    if raw.size == 0:
        raise ValueError("Dados binários CU8 vazios: nenhuma amostra disponível.")
    if raw.size % CU8_BYTES_PER_SAMPLE != 0:
        raise ValueError(
            f"Arquivo CU8 truncado ou desalinhado: {raw.size} bytes "
            f"(não é múltiplo de {CU8_BYTES_PER_SAMPLE} bytes por amostra complexa)."
        )

    i_comp = (raw[0::2].astype(np.float64) - float(offset)) / float(scale)
    q_comp = (raw[1::2].astype(np.float64) - float(offset)) / float(scale)
    iq = (i_comp + 1j * q_comp).astype(np.complex128)
    iq.setflags(write=False)
    return iq


def _load_json_object_and_sha512(path: Path, label: str) -> tuple[dict[str, Any], str]:
    """Lê um arquivo JSON como objeto e retorna `(dict, sha512_hex_dos_bytes)`."""
    if not path.is_file():
        raise FileNotFoundError(f"Arquivo obrigatório ausente ({label}): {path}")
    raw_bytes = path.read_bytes()
    sha512_hex = hashlib.sha512(raw_bytes).hexdigest()
    try:
        parsed = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"JSON inválido em {label} ({path}): {exc}") from exc
    if not isinstance(parsed, dict):
        raise ValueError(f"Conteúdo de {label} ({path}) deve ser um objeto JSON.")
    return parsed, sha512_hex


def _validate_common_manifest_fields(manifest: dict[str, Any], contract_version: str) -> None:
    """Valida campos comuns entre `0.1.0-provisional` e `capture/1`."""
    session_id = manifest["session_id"]
    if not isinstance(session_id, str) or not session_id.strip():
        raise ValueError("manifest.session_id deve ser uma string não vazia.")
    if contract_version == HERCULOIDS_CAPTURE_V1_CONTRACT and not _CAPTURE_V1_SESSION_ID_RE.match(
        session_id
    ):
        raise ValueError(f"manifest.session_id inválido para capture/1: {session_id!r}.")

    if manifest["source_kind"] not in SUPPORTED_SOURCE_KINDS:
        raise ValueError(
            f"manifest.source_kind não suportado: {manifest['source_kind']!r} "
            f"(esperado um de {sorted(SUPPORTED_SOURCE_KINDS)})."
        )
    if manifest["status"] != "completed":
        raise ValueError(
            f"Sessão não finalizada (status={manifest['status']!r}); "
            "apenas sessões 'completed' podem ser importadas."
        )

    if not _is_finite_number(manifest["sample_rate_hz"]) or manifest["sample_rate_hz"] <= 0.0:
        raise ValueError("manifest.sample_rate_hz deve ser um número finito positivo.")

    center_freq = manifest["center_frequency_hz"]
    if center_freq is not None and (not _is_finite_number(center_freq) or center_freq < 0.0):
        raise ValueError("manifest.center_frequency_hz deve ser null ou número finito >= 0.")

    utc_start = manifest["utc_start"]
    if utc_start is not None and (not isinstance(utc_start, str) or not utc_start.strip()):
        raise ValueError("manifest.utc_start deve ser null ou string ISO-8601 não vazia.")

    gain_db = manifest["gain_db"]
    if gain_db is not None and not _is_finite_number(gain_db):
        raise ValueError("manifest.gain_db deve ser null ou número finito.")

    pointing = manifest["pointing"]
    if pointing is not None:
        if not isinstance(pointing, dict):
            raise ValueError("manifest.pointing deve ser null ou um objeto JSON.")
        extra_p = set(pointing.keys()) - _POINTING_ALLOWED_KEYS
        if extra_p:
            raise ValueError(f"manifest.pointing contém chaves não permitidas: {sorted(extra_p)}.")
        for key in ("ra_deg", "dec_deg", "az_deg", "el_deg"):
            val = pointing.get(key)
            if val is not None and not _is_finite_number(val):
                raise ValueError(f"manifest.pointing.{key} deve ser null ou número finito.")
        frame = pointing.get("frame")
        if frame is not None and not isinstance(frame, str):
            raise ValueError("manifest.pointing.frame deve ser null ou string.")

    if manifest["datatype"] != CU8_DATATYPE:
        raise ValueError(
            f"Formato não suportado em manifest.datatype: {manifest['datatype']!r} "
            f"(esperado {CU8_DATATYPE!r})."
        )

    iq_enc = manifest["iq_encoding"]
    if not isinstance(iq_enc, dict) or set(iq_enc.keys()) != _IQ_ENCODING_REQUIRED_KEYS:
        raise ValueError("manifest.iq_encoding possui estrutura inválida.")
    if (
        iq_enc["format"] != CU8_DATATYPE
        or iq_enc["bytes_per_sample"] != CU8_BYTES_PER_SAMPLE
        or isinstance(iq_enc["bytes_per_sample"], bool)
        or iq_enc["order"] != "interleaved_iq"
        or not _is_finite_number(iq_enc["offset"])
        or not math.isclose(float(iq_enc["offset"]), CU8_OFFSET, rel_tol=0.0, abs_tol=1e-12)
        or not _is_finite_number(iq_enc["scale"])
        or not math.isclose(float(iq_enc["scale"]), CU8_SCALE, rel_tol=0.0, abs_tol=1e-12)
    ):
        raise ValueError(f"manifest.iq_encoding incompatível com convenção CU8: {iq_enc!r}.")

    total_samples = manifest["total_samples"]
    total_bytes = manifest["total_bytes"]
    if not _is_positive_int(total_samples):
        raise ValueError("manifest.total_samples deve ser um inteiro positivo.")
    if not _is_positive_int(total_bytes) or total_bytes != total_samples * CU8_BYTES_PER_SAMPLE:
        raise ValueError(
            f"Inconsistência em manifest: total_bytes ({total_bytes}) != "
            f"total_samples ({total_samples}) * {CU8_BYTES_PER_SAMPLE}."
        )

    integrity = manifest["integrity"]
    if not isinstance(integrity, dict) or set(integrity.keys()) != _INTEGRITY_REQUIRED_KEYS:
        raise ValueError("manifest.integrity possui estrutura inválida.")
    if integrity["algorithm"] != "sha256":
        raise ValueError(f"Algoritmo de integridade não suportado: {integrity['algorithm']!r}.")
    if not isinstance(integrity["recording_data_sha256"], str) or not _SHA256_RE.match(
        integrity["recording_data_sha256"]
    ):
        raise ValueError(
            "manifest.integrity.recording_data_sha256 deve ser hex SHA-256 (64 chars)."
        )
    if not isinstance(integrity["recording_data_sha512"], str) or not _SHA512_RE.match(
        integrity["recording_data_sha512"]
    ):
        raise ValueError(
            "manifest.integrity.recording_data_sha512 deve ser hex SHA-512 (128 chars)."
        )


def _validate_manifest_structure(manifest: dict[str, Any]) -> str:
    """Identifica a versão contratual e valida as chaves de topo de `manifest.json`."""
    contract_version = manifest.get("contract_version")
    if contract_version not in SUPPORTED_CONTRACT_VERSIONS:
        raise ValueError(
            f"contract_version não suportada: {contract_version!r} "
            f"(suportadas: {sorted(SUPPORTED_CONTRACT_VERSIONS)})."
        )

    expected_keys = (
        _MANIFEST_PROVISIONAL_KEYS
        if contract_version == HERCULOIDS_CONTRACT_VERSION
        else _MANIFEST_CAPTURE_V1_KEYS
    )
    keys = set(manifest.keys())
    if keys != expected_keys:
        missing = sorted(expected_keys - keys)
        extra = sorted(keys - expected_keys)
        raise ValueError(
            f"manifest.json incompatível com contrato {contract_version}. "
            f"Faltando={missing}, Extras={extra}."
        )

    _validate_common_manifest_fields(manifest, str(contract_version))
    return str(contract_version)


def _validate_sigmf_meta(
    sigmf_meta: dict[str, Any],
    manifest: dict[str, Any],
    *,
    expected_data_sha512: str,
    is_first_segment: bool,
    meta_label: str,
) -> str | None:
    """Valida metadados SigMF 1.2.0 de um segmento e retorna `core:description` se presente."""
    global_obj = sigmf_meta.get("global")
    captures = sigmf_meta.get("captures")
    annotations = sigmf_meta.get("annotations")

    if not isinstance(global_obj, dict):
        raise ValueError(f"{meta_label} deve conter objeto 'global'.")
    if not isinstance(captures, list) or len(captures) == 0 or not isinstance(captures[0], dict):
        raise ValueError(f"{meta_label} deve conter lista 'captures' não vazia.")
    if not isinstance(annotations, list):
        raise ValueError(f"{meta_label} deve conter lista 'annotations'.")

    if global_obj.get("core:datatype") != CU8_DATATYPE:
        raise ValueError(
            f"SigMF core:datatype incompatível em {meta_label}: "
            f"{global_obj.get('core:datatype')!r} (esperado {CU8_DATATYPE!r})."
        )
    if global_obj.get("core:version") != SIGMF_EXPECTED_VERSION:
        raise ValueError(
            f"SigMF core:version incompatível em {meta_label}: "
            f"{global_obj.get('core:version')!r} (esperado {SIGMF_EXPECTED_VERSION!r})."
        )

    sigmf_sr = global_obj.get("core:sample_rate")
    if not _is_finite_number(sigmf_sr) or not math.isclose(
        float(sigmf_sr), float(manifest["sample_rate_hz"]), rel_tol=1e-12, abs_tol=0.0
    ):
        raise ValueError(
            f"Inconsistência de sample_rate entre {meta_label} ({sigmf_sr!r}) "
            f"e manifest.json ({manifest['sample_rate_hz']!r})."
        )

    if global_obj.get("core:sha512") != expected_data_sha512:
        raise ValueError(
            f"Inconsistência de core:sha512 entre {meta_label} e o manifesto da sessão."
        )

    first_capture = captures[0]
    if first_capture.get("core:sample_start") != 0 or isinstance(
        first_capture.get("core:sample_start"), bool
    ):
        raise ValueError(f"{meta_label} captures[0].core:sample_start deve ser 0.")

    sigmf_freq = first_capture.get("core:frequency")
    manifest_freq = manifest["center_frequency_hz"]
    if (sigmf_freq is None) != (manifest_freq is None):
        raise ValueError(
            f"Inconsistência de frequência central entre {meta_label} e manifest.json."
        )
    if sigmf_freq is not None and (
        not _is_finite_number(sigmf_freq)
        or not math.isclose(float(sigmf_freq), float(manifest_freq), rel_tol=1e-12, abs_tol=0.0)
    ):
        raise ValueError(
            f"Frequência central diverge entre {meta_label} ({sigmf_freq!r}) "
            f"e manifest.json ({manifest_freq!r})."
        )

    sigmf_dt = first_capture.get("core:datetime")
    manifest_dt = manifest["utc_start"]
    if is_first_segment:
        if sigmf_dt != manifest_dt:
            raise ValueError(
                f"Inconsistência de utc_start / core:datetime entre {meta_label} e manifest.json."
            )
    elif sigmf_dt is not None:
        # Conforme contrato HC-004.A, utc_start só é gravado no segmento 0 para não inventar tempos
        raise ValueError(
            f"{meta_label} não deve declarar core:datetime em segmentos subsequentes ao índice 0."
        )

    description = global_obj.get("core:description")
    return str(description) if isinstance(description, str) and description.strip() else None


def _validate_sigmf_collection(
    collection_path: Path,
    segments: tuple[IqSegmentDescriptor, ...],
) -> None:
    """Valida `recording.sigmf-collection` (SigMF 1.2.0) contra a ordem e hashes dos segmentos."""
    coll_doc, _ = _load_json_object_and_sha512(collection_path, collection_path.name)
    collection_obj = coll_doc.get("collection")
    if not isinstance(collection_obj, dict):
        raise ValueError(f"Estrutura SigMF inválida em {collection_path.name}: falta 'collection'.")
    if collection_obj.get("core:version") != SIGMF_EXPECTED_VERSION:
        raise ValueError(
            f"Versão SigMF incompatível em {collection_path.name}: "
            f"{collection_obj.get('core:version')!r} (esperado {SIGMF_EXPECTED_VERSION!r})."
        )

    streams = collection_obj.get("core:streams")
    if not isinstance(streams, list) or len(streams) != len(segments):
        raise ValueError(
            f"Contagem de core:streams em {collection_path.name} incompatível com segments[] "
            f"(esperado {len(segments)})."
        )

    for idx, (stream_entry, seg) in enumerate(zip(streams, segments, strict=True)):
        if not isinstance(stream_entry, dict):
            raise ValueError(f"core:streams[{idx}] em {collection_path.name} deve ser um objeto.")
        if stream_entry.get("name") != seg.name:
            raise ValueError(
                f"core:streams[{idx}].name ({stream_entry.get('name')!r}) diverge de "
                f"segments[{idx}].name ({seg.name!r})."
            )
        if stream_entry.get("hash") != seg.meta_sha512:
            raise ValueError(
                f"core:streams[{idx}].hash diverge do SHA-512 real de {seg.meta_path.name}."
            )


def _infer_provenance_origin(description: str | None) -> str:
    """Preserva indicação explícita de origem sintética sem presumir observação real."""
    if description is not None and "sintet" in description.lower() or (
        description is not None and "synthetic" in description.lower()
    ):
        return "synthetic"
    return "file_iq"


def _build_provisional_segments(
    session_dir: Path,
    manifest: dict[str, Any],
) -> tuple[tuple[IqSegmentDescriptor, ...], Path | None, str | None]:
    """Valida `files` e `.sigmf-meta` do contrato legado `0.1.0-provisional`."""
    files = manifest["files"]
    if not isinstance(files, dict) or set(files.keys()) != _FILES_PROVISIONAL_KEYS:
        raise ValueError("manifest.files possui estrutura inválida.")
    if (
        files["data"] != "recording.sigmf-data"
        or files["meta"] != "recording.sigmf-meta"
        or files["manifest"] != "manifest.json"
    ):
        raise ValueError(f"manifest.files incompatível com nomes contratuais: {files!r}.")

    data_path = _resolve_safe_session_file(session_dir, files["data"], "recording.sigmf-data")
    meta_path = _resolve_safe_session_file(session_dir, files["meta"], "recording.sigmf-meta")
    sigmf_meta, meta_sha512 = _load_json_object_and_sha512(meta_path, meta_path.name)

    expected_sha256 = str(manifest["integrity"]["recording_data_sha256"])
    expected_sha512 = str(manifest["integrity"]["recording_data_sha512"])
    description = _validate_sigmf_meta(
        sigmf_meta,
        manifest,
        expected_data_sha512=expected_sha512,
        is_first_segment=True,
        meta_label=meta_path.name,
    )

    segment = IqSegmentDescriptor(
        index=0,
        name="recording",
        data_path=data_path,
        meta_path=meta_path,
        session_sample_offset=0,
        sample_count=int(manifest["total_samples"]),
        byte_count=int(manifest["total_bytes"]),
        expected_sha256=expected_sha256,
        expected_sha512=expected_sha512,
        meta_sha512=meta_sha512,
    )
    return (segment,), None, description


def _build_capture_v1_segments(
    session_dir: Path,
    manifest: dict[str, Any],
) -> tuple[tuple[IqSegmentDescriptor, ...], Path | None, str | None]:
    """Valida `segments[]`, `files`, `.sigmf-meta` por segmento e coleção em `capture/1`."""
    raw_segments = manifest["segments"]
    if not isinstance(raw_segments, list) or len(raw_segments) == 0:
        raise ValueError("manifest.segments deve ser uma lista não vazia em capture/1.")

    files = manifest["files"]
    if not isinstance(files, dict) or not set(files.keys()).issubset(
        _FILES_CAPTURE_V1_ALLOWED_KEYS
    ):
        raise ValueError(f"manifest.files possui chaves não permitidas em capture/1: {files!r}.")
    if files.get("manifest") != "manifest.json":
        raise ValueError("manifest.files.manifest deve ser 'manifest.json'.")

    seen_names: set[str] = set()
    seen_data_files: set[str] = set()
    seen_meta_files: set[str] = set()
    segments: list[IqSegmentDescriptor] = []
    expected_offset = 0
    accumulated_samples = 0
    accumulated_bytes = 0
    first_description: str | None = None

    for expected_idx, item in enumerate(raw_segments):
        if not isinstance(item, dict) or set(item.keys()) != _SEGMENT_REQUIRED_KEYS:
            raise ValueError(f"Segmento [{expected_idx}] possui estrutura inválida em capture/1.")

        seg_index = item["index"]
        if not _is_non_negative_int(seg_index) or seg_index != expected_idx:
            raise ValueError(
                f"Índice de segmento fora de ordem: esperado {expected_idx}, "
                f"recebido {seg_index!r}."
            )

        seg_name = item["name"]
        if not isinstance(seg_name, str) or not seg_name.strip():
            raise ValueError(f"Nome inválido no segmento [{expected_idx}].")
        if seg_name in seen_names:
            raise ValueError(f"Nome de segmento duplicado: {seg_name!r}.")
        seen_names.add(seg_name)

        data_name = item["data"]
        meta_name = item["meta"]
        if data_name in seen_data_files:
            raise ValueError(f"Arquivo de dados duplicado entre segmentos: {data_name!r}.")
        if meta_name in seen_meta_files:
            raise ValueError(f"Arquivo de metadados duplicado entre segmentos: {meta_name!r}.")
        seen_data_files.add(str(data_name))
        seen_meta_files.add(str(meta_name))

        data_path = _resolve_safe_session_file(
            session_dir, data_name, f"segments[{expected_idx}].data"
        )
        meta_path = _resolve_safe_session_file(
            session_dir, meta_name, f"segments[{expected_idx}].meta"
        )

        seg_offset = item["session_sample_offset"]
        if not _is_non_negative_int(seg_offset) or seg_offset != expected_offset:
            raise ValueError(
                f"Descontinuidade em segments[{expected_idx}].session_sample_offset: "
                f"esperado {expected_offset}, recebido {seg_offset!r}."
            )

        sample_count = item["sample_count"]
        byte_count = item["byte_count"]
        if not _is_positive_int(sample_count):
            raise ValueError(f"segments[{expected_idx}].sample_count deve ser inteiro positivo.")
        if not _is_positive_int(byte_count) or byte_count != sample_count * CU8_BYTES_PER_SAMPLE:
            raise ValueError(
                f"Inconsistência em segments[{expected_idx}]: byte_count ({byte_count}) != "
                f"sample_count ({sample_count}) * {CU8_BYTES_PER_SAMPLE}."
            )

        seg_sha256 = item["sha256"]
        seg_sha512 = item["sha512"]
        if not isinstance(seg_sha256, str) or not _SHA256_RE.match(seg_sha256):
            raise ValueError(f"segments[{expected_idx}].sha256 inválido.")
        if not isinstance(seg_sha512, str) or not _SHA512_RE.match(seg_sha512):
            raise ValueError(f"segments[{expected_idx}].sha512 inválido.")

        sigmf_meta, meta_sha512 = _load_json_object_and_sha512(meta_path, meta_path.name)
        desc = _validate_sigmf_meta(
            sigmf_meta,
            manifest,
            expected_data_sha512=seg_sha512,
            is_first_segment=(expected_idx == 0),
            meta_label=meta_path.name,
        )
        if expected_idx == 0:
            first_description = desc

        segments.append(
            IqSegmentDescriptor(
                index=expected_idx,
                name=seg_name,
                data_path=data_path,
                meta_path=meta_path,
                session_sample_offset=seg_offset,
                sample_count=sample_count,
                byte_count=byte_count,
                expected_sha256=seg_sha256,
                expected_sha512=seg_sha512,
                meta_sha512=meta_sha512,
            )
        )
        expected_offset += sample_count
        accumulated_samples += sample_count
        accumulated_bytes += byte_count

    if accumulated_samples != int(manifest["total_samples"]):
        raise ValueError(
            f"Soma de sample_count dos segmentos ({accumulated_samples}) diverge de "
            f"manifest.total_samples ({manifest['total_samples']})."
        )
    if accumulated_bytes != int(manifest["total_bytes"]):
        raise ValueError(
            f"Soma de byte_count dos segmentos ({accumulated_bytes}) diverge de "
            f"manifest.total_bytes ({manifest['total_bytes']})."
        )

    segments_tuple = tuple(segments)
    collection_path: Path | None = None

    if len(segments_tuple) == 1:
        if files.get("data") != segments_tuple[0].data_path.name or (
            files.get("meta") != segments_tuple[0].meta_path.name
        ):
            raise ValueError(
                "Sessão capture/1 de segmento único deve declarar files.data e files.meta "
                "coerentes com segments[0]."
            )
        if "collection" in files:
            collection_path = _resolve_safe_session_file(
                session_dir, files["collection"], "manifest.files.collection"
            )
            _validate_sigmf_collection(collection_path, segments_tuple)
    else:
        if "collection" not in files:
            raise ValueError(
                "Sessão capture/1 multissegmento deve declarar manifest.files.collection."
            )
        if "data" in files or "meta" in files:
            raise ValueError(
                "Sessão capture/1 multissegmento não deve declarar files.data/files.meta "
                "de segmento único."
            )
        collection_path = _resolve_safe_session_file(
            session_dir, files["collection"], "manifest.files.collection"
        )
        _validate_sigmf_collection(collection_path, segments_tuple)

    return segments_tuple, collection_path, first_description


def inspect_iq_session(session_dir: Path) -> IqSessionDescriptor:
    """Inspeciona e valida metadados, caminhos, segmentos e coleção SigMF sem carregar os dados I/Q.

    Normaliza tanto `0.1.0-provisional` quanto `capture/1` (segmento único ou multissegmento)
    para um único modelo interno `IqSessionDescriptor`.
    """
    resolved_dir = Path(session_dir)
    if not resolved_dir.is_dir():
        raise FileNotFoundError(f"Diretório de sessão inexistente: {resolved_dir}")

    manifest_path = _resolve_safe_session_file(resolved_dir, "manifest.json", "manifest.json")
    manifest, _ = _load_json_object_and_sha512(manifest_path, "manifest.json")
    contract_version = _validate_manifest_structure(manifest)

    if contract_version == HERCULOIDS_CONTRACT_VERSION:
        segments, collection_path, description = _build_provisional_segments(resolved_dir, manifest)
    else:
        segments, collection_path, description = _build_capture_v1_segments(resolved_dir, manifest)

    iq_enc = manifest["iq_encoding"]
    return IqSessionDescriptor(
        session_id=str(manifest["session_id"]),
        source_kind=str(manifest["source_kind"]),
        contract_version=contract_version,
        session_dir=resolved_dir,
        manifest_path=manifest_path,
        collection_path=collection_path,
        sample_rate_hz=float(manifest["sample_rate_hz"]),
        center_frequency_hz=(
            float(manifest["center_frequency_hz"])
            if manifest["center_frequency_hz"] is not None
            else None
        ),
        utc_start=str(manifest["utc_start"]) if manifest["utc_start"] is not None else None,
        gain_db=float(manifest["gain_db"]) if manifest["gain_db"] is not None else None,
        pointing=dict(manifest["pointing"]) if manifest["pointing"] is not None else None,
        datatype=str(manifest["datatype"]),
        iq_offset=float(iq_enc["offset"]),
        iq_scale=float(iq_enc["scale"]),
        total_samples=int(manifest["total_samples"]),
        total_bytes=int(manifest["total_bytes"]),
        sha256=str(manifest["integrity"]["recording_data_sha256"]),
        sha512=str(manifest["integrity"]["recording_data_sha512"]),
        segments=segments,
        provenance_origin=_infer_provenance_origin(description),
    )


def stream_verified_iq_to_accumulator(
    descriptor: IqSessionDescriptor,
    accumulator: LinearPowerSpectrumAccumulator,
    *,
    fft_size: int,
    max_blocks: int | None = None,
    chunk_bytes: int = DEFAULT_STREAM_CHUNK_BYTES,
) -> tuple[int, int]:
    """Lê segmentos CU8 em streaming, valida SHA-256/SHA-512 e acumula blocos FFT em passada única.

    Invariantes garantidas:
    - Os exatos bytes alimentados aos hashes são os bytes decodificados para o DSP.
    - Amostras remanescentes (< `fft_size`) são preservadas entre chunks e segmentos contínuos.
    - A cauda incompleta é descartada apenas ao final da sessão.
    - Todos os segmentos e o hash global concatenado são verificados integralmente; qualquer
      truncamento ou divergência de hash levanta `ValueError` antes da conclusão.
    """
    if not _is_positive_int(chunk_bytes) or chunk_bytes < CU8_BYTES_PER_SAMPLE:
        raise ValueError("chunk_bytes deve ser um inteiro >= 2.")
    # Garante leitura alinhada a pares de bytes (I, Q)
    aligned_chunk_bytes = chunk_bytes - (chunk_bytes % CU8_BYTES_PER_SAMPLE)

    global_sha256 = hashlib.sha256()
    global_sha512 = hashlib.sha512()
    global_bytes_read = 0

    # Buffer de continuidade entre chunks/segmentos: sempre menor que fft_size amostras
    carry_iq = np.empty(0, dtype=np.complex128)
    blocks_fed = 0

    for seg in descriptor.segments:
        seg_sha256 = hashlib.sha256()
        seg_sha512 = hashlib.sha512()
        seg_bytes_read = 0
        pending_odd_byte = b""

        with seg.data_path.open("rb") as fh:
            while True:
                chunk = fh.read(aligned_chunk_bytes)
                if not chunk:
                    break

                seg_sha256.update(chunk)
                seg_sha512.update(chunk)
                global_sha256.update(chunk)
                global_sha512.update(chunk)
                seg_bytes_read += len(chunk)
                global_bytes_read += len(chunk)

                # Só decodifica/acumula se ainda faltam blocos FFT a alimentar;
                # porém continua lendo/hasheando até o fim para garantir integridade total.
                if max_blocks is not None and blocks_fed >= max_blocks:
                    continue

                data_for_decode = pending_odd_byte + chunk
                if len(data_for_decode) % CU8_BYTES_PER_SAMPLE != 0:
                    pending_odd_byte = data_for_decode[-1:]
                    data_for_decode = data_for_decode[:-1]
                else:
                    pending_odd_byte = b""

                if not data_for_decode:
                    continue

                iq_chunk = decode_cu8_bytes(
                    data_for_decode,
                    offset=descriptor.iq_offset,
                    scale=descriptor.iq_scale,
                )
                combined = np.concatenate((carry_iq, iq_chunk)) if carry_iq.size > 0 else iq_chunk
                available_blocks = combined.size // fft_size

                if available_blocks > 0:
                    if max_blocks is not None:
                        remaining = max_blocks - blocks_fed
                        take_blocks = min(available_blocks, remaining)
                    else:
                        take_blocks = available_blocks

                    used = take_blocks * fft_size
                    blocks_view = np.reshape(combined[:used], (take_blocks, fft_size))
                    accumulator.add_blocks(blocks_view)
                    blocks_fed += take_blocks

                    if max_blocks is not None and blocks_fed >= max_blocks:
                        carry_iq = np.empty(0, dtype=np.complex128)
                    else:
                        carry_iq = combined[used:].copy()
                else:
                    carry_iq = combined.copy()

        if seg_bytes_read != seg.byte_count:
            raise ValueError(
                f"Tamanho de {seg.data_path.name} incompatível com o manifesto "
                f"(possível arquivo truncado ou corrompido): lidos {seg_bytes_read} bytes, "
                f"esperados {seg.byte_count} bytes."
            )
        if seg_bytes_read % CU8_BYTES_PER_SAMPLE != 0:
            raise ValueError(
                f"Arquivo {seg.data_path.name} truncado: {seg_bytes_read} bytes "
                "não alinhados a CU8."
            )

        actual_seg_sha256 = seg_sha256.hexdigest()
        if actual_seg_sha256 != seg.expected_sha256:
            raise ValueError(
                f"Falha de integridade SHA-256 em {seg.data_path.name}: "
                f"calculado={actual_seg_sha256}, esperado={seg.expected_sha256}."
            )
        actual_seg_sha512 = seg_sha512.hexdigest()
        if actual_seg_sha512 != seg.expected_sha512:
            raise ValueError(
                f"Falha de integridade SHA-512 em {seg.data_path.name}: "
                f"calculado={actual_seg_sha512}, esperado={seg.expected_sha512}."
            )

    if global_bytes_read != descriptor.total_bytes:
        raise ValueError(
            f"Total global de bytes lidos ({global_bytes_read}) diverge de "
            f"manifest.total_bytes ({descriptor.total_bytes})."
        )

    actual_global_sha256 = global_sha256.hexdigest()
    if actual_global_sha256 != descriptor.sha256:
        raise ValueError(
            "Falha de integridade SHA-256 global da sessão: "
            f"calculado={actual_global_sha256}, esperado={descriptor.sha256}."
        )
    actual_global_sha512 = global_sha512.hexdigest()
    if actual_global_sha512 != descriptor.sha512:
        raise ValueError(
            "Falha de integridade SHA-512 global da sessão: "
            f"calculado={actual_global_sha512}, esperado={descriptor.sha512}."
        )

    samples_used = blocks_fed * fft_size
    samples_discarded_tail = descriptor.total_samples - samples_used
    return samples_used, samples_discarded_tail


def stream_verified_iq_to_psd_accumulator(
    descriptor: IqSessionDescriptor,
    accumulator: BilateralPsdAccumulator,
    *,
    chunk_bytes: int = DEFAULT_STREAM_CHUNK_BYTES,
    clipping_limit: float = 0.999,
    cancellation_token: CancellationToken | None = None,
    progress_callback: Callable[[int, int, int, int], None] | None = None,
) -> dict[str, Any]:
    """Lê segmentos CU8 em streaming, valida SHA-256/SHA-512 e alimenta `BilateralPsdAccumulator`.

    Retorna métricas no domínio do tempo computadas em passada única (sem carregar o arquivo
    inteiro em RAM): contagem de amostras, fração de clipping digital, max_abs, média e variância.
    Verifica `cancellation_token` cooperativamente a cada chunk e entre segmentos.
    """
    if not _is_positive_int(chunk_bytes) or chunk_bytes < CU8_BYTES_PER_SAMPLE:
        raise ValueError("chunk_bytes deve ser um inteiro >= 2.")
    aligned_chunk_bytes = chunk_bytes - (chunk_bytes % CU8_BYTES_PER_SAMPLE)

    global_sha256 = hashlib.sha256()
    global_sha512 = hashlib.sha512()
    global_bytes_read = 0

    total_samples = 0
    clipped_count = 0
    max_abs = 0.0
    sum_real = 0.0
    sum_imag = 0.0
    sum_abs2 = 0.0
    total_segments = len(descriptor.segments)

    for seg_idx, seg in enumerate(descriptor.segments):
        if cancellation_token is not None:
            cancellation_token.check_cancelled()
        seg_sha256 = hashlib.sha256()
        seg_sha512 = hashlib.sha512()
        seg_bytes_read = 0
        pending_odd_byte = b""

        with seg.data_path.open("rb") as fh:
            while True:
                if cancellation_token is not None:
                    cancellation_token.check_cancelled()
                chunk = fh.read(aligned_chunk_bytes)
                if not chunk:
                    break

                seg_sha256.update(chunk)
                seg_sha512.update(chunk)
                global_sha256.update(chunk)
                global_sha512.update(chunk)
                seg_bytes_read += len(chunk)
                global_bytes_read += len(chunk)

                data_for_decode = pending_odd_byte + chunk
                if len(data_for_decode) % CU8_BYTES_PER_SAMPLE != 0:
                    pending_odd_byte = data_for_decode[-1:]
                    data_for_decode = data_for_decode[:-1]
                else:
                    pending_odd_byte = b""

                if not data_for_decode:
                    continue

                iq_chunk = decode_cu8_bytes(
                    data_for_decode,
                    offset=descriptor.iq_offset,
                    scale=descriptor.iq_scale,
                )
                accumulator.add_samples(iq_chunk)

                total_samples += int(iq_chunk.size)
                clipped = (np.abs(iq_chunk.real) >= clipping_limit) | (
                    np.abs(iq_chunk.imag) >= clipping_limit
                )
                clipped_count += int(np.sum(clipped))
                chunk_max = float(np.max(np.abs(iq_chunk)))
                if chunk_max > max_abs:
                    max_abs = chunk_max
                sum_real += float(np.sum(iq_chunk.real))
                sum_imag += float(np.sum(iq_chunk.imag))
                sum_abs2 += float(np.sum(iq_chunk.real**2 + iq_chunk.imag**2))

        if seg_bytes_read != seg.byte_count:
            raise ValueError(
                f"Tamanho de {seg.data_path.name} incompatível com o manifesto: "
                f"lidos {seg_bytes_read} bytes, esperados {seg.byte_count} bytes."
            )
        if seg_sha256.hexdigest() != seg.expected_sha256:
            raise ValueError(f"Falha de integridade SHA-256 em {seg.data_path.name}.")
        if seg_sha512.hexdigest() != seg.expected_sha512:
            raise ValueError(f"Falha de integridade SHA-512 em {seg.data_path.name}.")

        if progress_callback is not None:
            progress_callback(
                global_bytes_read, descriptor.total_bytes, seg_idx + 1, total_segments
            )

    if global_bytes_read != descriptor.total_bytes:
        raise ValueError("Total global de bytes lidos diverge de manifest.total_bytes.")
    if global_sha256.hexdigest() != descriptor.sha256:
        raise ValueError("Falha de integridade SHA-256 global da sessão.")
    if global_sha512.hexdigest() != descriptor.sha512:
        raise ValueError("Falha de integridade SHA-512 global da sessão.")

    mean_real = sum_real / total_samples if total_samples > 0 else 0.0
    mean_imag = sum_imag / total_samples if total_samples > 0 else 0.0
    mean_abs2 = sum_abs2 / total_samples if total_samples > 0 else 0.0
    dc_mag = math.hypot(mean_real, mean_imag)
    variance = max(0.0, mean_abs2 - (mean_real**2 + mean_imag**2))
    return {
        "num_samples": total_samples,
        "digital_clipping_fraction": (clipped_count / total_samples) if total_samples > 0 else 0.0,
        "max_abs_iq": max_abs,
        "variance_iq": variance,
        "time_domain_dc_magnitude": dc_mag,
        "rms_iq": math.sqrt(mean_abs2),
    }


def load_herculoids_session(session_dir: Path) -> LoadedIqSession:
    """Carrega integralmente em memória uma sessão SigMF CU8 (interface legada SG-002).

    Mantida para compatibilidade retroativa com testes e consumidores que necessitam
    dos vetores completos em memória; para análise de arquivos longos via CLI, utiliza-se
    o caminho incremental `inspect_iq_session` + `stream_verified_iq_to_accumulator`.
    """
    descriptor = inspect_iq_session(session_dir)

    global_sha256 = hashlib.sha256()
    global_sha512 = hashlib.sha512()
    all_raw = bytearray()

    for seg in descriptor.segments:
        raw_seg = seg.data_path.read_bytes()
        if len(raw_seg) != seg.byte_count:
            raise ValueError(
                f"Tamanho de {seg.data_path.name} incompatível com o manifesto "
                f"(possível arquivo truncado ou corrompido): lidos {len(raw_seg)} bytes, "
                f"esperados {seg.byte_count} bytes."
            )
        seg_sha256 = hashlib.sha256(raw_seg).hexdigest()
        if seg_sha256 != seg.expected_sha256:
            raise ValueError(
                f"Falha de integridade SHA-256 em {seg.data_path.name}: "
                f"calculado={seg_sha256}, esperado={seg.expected_sha256}."
            )
        seg_sha512 = hashlib.sha512(raw_seg).hexdigest()
        if seg_sha512 != seg.expected_sha512:
            raise ValueError(
                f"Falha de integridade SHA-512 em {seg.data_path.name}: "
                f"calculado={seg_sha512}, esperado={seg.expected_sha512}."
            )
        global_sha256.update(raw_seg)
        global_sha512.update(raw_seg)
        all_raw.extend(raw_seg)

    if global_sha256.hexdigest() != descriptor.sha256:
        raise ValueError("Falha de integridade SHA-256 global da sessão.")
    if global_sha512.hexdigest() != descriptor.sha512:
        raise ValueError("Falha de integridade SHA-512 global da sessão.")

    raw_bytes = bytes(all_raw)
    iq_samples = decode_cu8_bytes(
        raw_bytes,
        offset=descriptor.iq_offset,
        scale=descriptor.iq_scale,
    )
    if iq_samples.size != descriptor.total_samples:
        raise ValueError(
            f"Contagem de amostras decodificadas ({iq_samples.size}) diverge de "
            f"manifest.total_samples ({descriptor.total_samples})."
        )

    return LoadedIqSession(
        session_id=descriptor.session_id,
        source_kind=descriptor.source_kind,
        contract_version=descriptor.contract_version,
        session_dir=descriptor.session_dir,
        data_path=descriptor.segments[0].data_path,
        meta_path=descriptor.segments[0].meta_path,
        manifest_path=descriptor.manifest_path,
        sample_rate_hz=descriptor.sample_rate_hz,
        center_frequency_hz=descriptor.center_frequency_hz,
        utc_start=descriptor.utc_start,
        gain_db=descriptor.gain_db,
        pointing=descriptor.pointing,
        datatype=descriptor.datatype,
        total_samples=descriptor.total_samples,
        total_bytes=descriptor.total_bytes,
        sha256=descriptor.sha256,
        sha512=descriptor.sha512,
        raw_cu8_bytes=raw_bytes,
        iq_samples=iq_samples,
    )
