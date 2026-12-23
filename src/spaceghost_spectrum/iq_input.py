"""Adaptador de entrada isolado para sessões SigMF CU8 do Herculoids-Capture."""

from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from spaceghost_spectrum.models import LoadedIqSession

HERCULOIDS_CONTRACT_VERSION = "0.1.0-provisional"
SIGMF_EXPECTED_VERSION = "1.2.0"
CU8_DATATYPE = "cu8"
CU8_BYTES_PER_SAMPLE = 2
CU8_OFFSET = 127.5
CU8_SCALE = 127.5
SUPPORTED_SOURCE_KINDS = frozenset({"file_iq"})

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_SHA512_RE = re.compile(r"^[0-9a-f]{128}$")

_MANIFEST_REQUIRED_KEYS = frozenset(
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
_IQ_ENCODING_REQUIRED_KEYS = frozenset({"format", "bytes_per_sample", "order", "offset", "scale"})
_INTEGRITY_REQUIRED_KEYS = frozenset(
    {"algorithm", "recording_data_sha256", "recording_data_sha512"}
)
_FILES_REQUIRED_KEYS = frozenset({"data", "meta", "manifest"})
_POINTING_ALLOWED_KEYS = frozenset({"ra_deg", "dec_deg", "az_deg", "el_deg", "frame"})


def _is_finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _is_positive_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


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


def _load_json_object(path: Path, label: str) -> dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"Arquivo obrigatório ausente ({label}): {path}")
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"JSON inválido em {label} ({path}): {exc}") from exc
    if not isinstance(parsed, dict):
        raise ValueError(f"Conteúdo de {label} ({path}) deve ser um objeto JSON.")
    return parsed


def _validate_manifest(manifest: dict[str, Any]) -> None:
    keys = set(manifest.keys())
    if keys != _MANIFEST_REQUIRED_KEYS:
        missing = sorted(_MANIFEST_REQUIRED_KEYS - keys)
        extra = sorted(keys - _MANIFEST_REQUIRED_KEYS)
        raise ValueError(
            f"manifest.json incompatível com contrato {HERCULOIDS_CONTRACT_VERSION}. "
            f"Faltando={missing}, Extras={extra}."
        )

    if manifest["contract_version"] != HERCULOIDS_CONTRACT_VERSION:
        raise ValueError(
            f"contract_version não suportada: {manifest['contract_version']!r} "
            f"(esperado {HERCULOIDS_CONTRACT_VERSION!r})."
        )
    if not isinstance(manifest["session_id"], str) or not manifest["session_id"].strip():
        raise ValueError("manifest.session_id deve ser uma string não vazia.")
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

    files = manifest["files"]
    if not isinstance(files, dict) or set(files.keys()) != _FILES_REQUIRED_KEYS:
        raise ValueError("manifest.files possui estrutura inválida.")
    if (
        files["data"] != "recording.sigmf-data"
        or files["meta"] != "recording.sigmf-meta"
        or files["manifest"] != "manifest.json"
    ):
        raise ValueError(f"manifest.files incompatível com nomes contratuais: {files!r}.")


def _validate_sigmf_meta(sigmf_meta: dict[str, Any], manifest: dict[str, Any]) -> None:
    global_obj = sigmf_meta.get("global")
    captures = sigmf_meta.get("captures")
    annotations = sigmf_meta.get("annotations")

    if not isinstance(global_obj, dict):
        raise ValueError("recording.sigmf-meta deve conter objeto 'global'.")
    if not isinstance(captures, list) or len(captures) == 0 or not isinstance(captures[0], dict):
        raise ValueError("recording.sigmf-meta deve conter lista 'captures' não vazia.")
    if not isinstance(annotations, list):
        raise ValueError("recording.sigmf-meta deve conter lista 'annotations'.")

    if global_obj.get("core:datatype") != CU8_DATATYPE:
        raise ValueError(
            f"SigMF core:datatype incompatível: {global_obj.get('core:datatype')!r} "
            f"(esperado {CU8_DATATYPE!r})."
        )
    if global_obj.get("core:version") != SIGMF_EXPECTED_VERSION:
        raise ValueError(
            f"SigMF core:version incompatível: {global_obj.get('core:version')!r} "
            f"(esperado {SIGMF_EXPECTED_VERSION!r})."
        )

    sigmf_sr = global_obj.get("core:sample_rate")
    if not _is_finite_number(sigmf_sr) or not math.isclose(
        float(sigmf_sr), float(manifest["sample_rate_hz"]), rel_tol=1e-12, abs_tol=0.0
    ):
        raise ValueError(
            f"Inconsistência de sample_rate entre recording.sigmf-meta ({sigmf_sr!r}) "
            f"e manifest.json ({manifest['sample_rate_hz']!r})."
        )

    sigmf_sha512 = global_obj.get("core:sha512")
    if sigmf_sha512 != manifest["integrity"]["recording_data_sha512"]:
        raise ValueError(
            "Inconsistência de core:sha512 entre recording.sigmf-meta e manifest.json."
        )

    first_capture = captures[0]
    if first_capture.get("core:sample_start") != 0 or isinstance(
        first_capture.get("core:sample_start"), bool
    ):
        raise ValueError("recording.sigmf-meta captures[0].core:sample_start deve ser 0.")

    sigmf_freq = first_capture.get("core:frequency")
    manifest_freq = manifest["center_frequency_hz"]
    if (sigmf_freq is None) != (manifest_freq is None):
        raise ValueError(
            "Inconsistência de frequência central entre recording.sigmf-meta e manifest.json."
        )
    if sigmf_freq is not None and (
        not _is_finite_number(sigmf_freq)
        or not math.isclose(float(sigmf_freq), float(manifest_freq), rel_tol=1e-12, abs_tol=0.0)
    ):
        raise ValueError(
            f"Frequência central diverge entre recording.sigmf-meta ({sigmf_freq!r}) "
            f"e manifest.json ({manifest_freq!r})."
        )

    sigmf_dt = first_capture.get("core:datetime")
    manifest_dt = manifest["utc_start"]
    if sigmf_dt != manifest_dt:
        raise ValueError(
            "Inconsistência de utc_start / core:datetime entre recording.sigmf-meta "
            "e manifest.json."
        )


def load_herculoids_session(session_dir: Path) -> LoadedIqSession:
    """Carrega, valida e decodifica uma sessão SigMF CU8 publicada pelo Herculoids-Capture.

    Verifica:
    - Conformidade do manifest.json (0.1.0-provisional) e recording.sigmf-meta (SigMF 1.2.0).
    - Consistência de sample_rate_hz, center_frequency_hz, utc_start e contagem de amostras.
    - Tamanho exato de recording.sigmf-data (detecta truncamento ou excesso).
    - Integridade criptográfica SHA-256 e SHA-512 de recording.sigmf-data.
    - Preserva os bytes originais e metadados sem inventar campos ausentes.
    """
    resolved_dir = Path(session_dir)
    if not resolved_dir.is_dir():
        raise FileNotFoundError(f"Diretório de sessão inexistente: {resolved_dir}")

    manifest_path = resolved_dir / "manifest.json"
    manifest = _load_json_object(manifest_path, "manifest.json")
    _validate_manifest(manifest)

    meta_path = resolved_dir / manifest["files"]["meta"]
    sigmf_meta = _load_json_object(meta_path, "recording.sigmf-meta")
    _validate_sigmf_meta(sigmf_meta, manifest)

    data_path = resolved_dir / manifest["files"]["data"]
    if not data_path.is_file():
        raise FileNotFoundError(f"Arquivo binário I/Q ausente: {data_path}")

    raw_bytes = data_path.read_bytes()
    expected_bytes = int(manifest["total_bytes"])
    if len(raw_bytes) != expected_bytes:
        raise ValueError(
            f"Tamanho de recording.sigmf-data incompatível com o manifesto "
            f"(possível arquivo truncado ou corrompido): lidos {len(raw_bytes)} bytes, "
            f"esperados {expected_bytes} bytes."
        )

    actual_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    expected_sha256 = manifest["integrity"]["recording_data_sha256"]
    if actual_sha256 != expected_sha256:
        raise ValueError(
            "Falha de integridade SHA-256 em recording.sigmf-data: "
            f"calculado={actual_sha256}, esperado={expected_sha256}."
        )

    actual_sha512 = hashlib.sha512(raw_bytes).hexdigest()
    expected_sha512 = manifest["integrity"]["recording_data_sha512"]
    if actual_sha512 != expected_sha512:
        raise ValueError(
            "Falha de integridade SHA-512 em recording.sigmf-data: "
            f"calculado={actual_sha512}, esperado={expected_sha512}."
        )

    iq_encoding = manifest["iq_encoding"]
    iq_samples = decode_cu8_bytes(
        raw_bytes,
        offset=float(iq_encoding["offset"]),
        scale=float(iq_encoding["scale"]),
    )

    if iq_samples.size != int(manifest["total_samples"]):
        raise ValueError(
            f"Contagem de amostras decodificadas ({iq_samples.size}) diverge de "
            f"manifest.total_samples ({manifest['total_samples']})."
        )

    return LoadedIqSession(
        session_id=str(manifest["session_id"]),
        source_kind=str(manifest["source_kind"]),
        contract_version=str(manifest["contract_version"]),
        session_dir=resolved_dir,
        data_path=data_path,
        meta_path=meta_path,
        manifest_path=manifest_path,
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
        total_samples=int(manifest["total_samples"]),
        total_bytes=expected_bytes,
        sha256=actual_sha256,
        sha512=actual_sha512,
        raw_cu8_bytes=raw_bytes,
        iq_samples=iq_samples,
    )
