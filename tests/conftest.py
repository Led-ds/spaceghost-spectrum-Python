"""Fixtures compartilhadas para construção de sessões SigMF CU8 em testes do SG-002."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from spaceghost_spectrum.iq_input import CU8_OFFSET, CU8_SCALE


def encode_iq_to_cu8_bytes(iq: np.ndarray) -> bytes:
    """Quantiza amostras complexas em [-1, 1] para bytes CU8 intercalados [I0, Q0, ...]."""
    i_u8 = np.clip(np.rint(iq.real * CU8_SCALE + CU8_OFFSET), 0, 255).astype(np.uint8)
    q_u8 = np.clip(np.rint(iq.imag * CU8_SCALE + CU8_OFFSET), 0, 255).astype(np.uint8)
    interleaved = np.empty(iq.size * 2, dtype=np.uint8)
    interleaved[0::2] = i_u8
    interleaved[1::2] = q_u8
    return interleaved.tobytes()


def write_herculoids_session(
    session_dir: Path,
    raw_bytes: bytes,
    *,
    session_id: str = "hc-fixture-001",
    sample_rate_hz: float = 16_000.0,
    center_frequency_hz: float | None = None,
    utc_start: str | None = None,
    gain_db: float | None = None,
    manifest_overrides: dict[str, Any] | None = None,
    meta_global_overrides: dict[str, Any] | None = None,
    meta_capture_overrides: dict[str, Any] | None = None,
) -> Path:
    """Cria uma sessão compatível com o contrato 0.1.0-provisional do Herculoids-Capture."""
    session_dir.mkdir(parents=True, exist_ok=True)
    data_path = session_dir / "recording.sigmf-data"
    data_path.write_bytes(raw_bytes)

    sha256_hex = hashlib.sha256(raw_bytes).hexdigest()
    sha512_hex = hashlib.sha512(raw_bytes).hexdigest()

    global_meta: dict[str, Any] = {
        "core:datatype": "cu8",
        "core:sample_rate": sample_rate_hz,
        "core:version": "1.2.0",
        "core:sha512": sha512_hex,
        "core:recorder": "herculoids-capture/0.1.0",
    }
    if meta_global_overrides:
        global_meta.update(meta_global_overrides)

    capture_meta: dict[str, Any] = {"core:sample_start": 0}
    if utc_start is not None:
        capture_meta["core:datetime"] = utc_start
    if center_frequency_hz is not None:
        capture_meta["core:frequency"] = center_frequency_hz
    if meta_capture_overrides:
        capture_meta.update(meta_capture_overrides)

    sigmf_meta = {
        "global": global_meta,
        "captures": [capture_meta],
        "annotations": [],
    }
    (session_dir / "recording.sigmf-meta").write_text(
        json.dumps(sigmf_meta, indent=2) + "\n", encoding="utf-8"
    )

    manifest: dict[str, Any] = {
        "contract_version": "0.1.0-provisional",
        "session_id": session_id,
        "source_kind": "file_iq",
        "utc_start": utc_start,
        "center_frequency_hz": center_frequency_hz,
        "gain_db": gain_db,
        "sample_rate_hz": sample_rate_hz,
        "pointing": None,
        "datatype": "cu8",
        "iq_encoding": {
            "format": "cu8",
            "bytes_per_sample": 2,
            "order": "interleaved_iq",
            "offset": 127.5,
            "scale": 127.5,
        },
        "total_samples": len(raw_bytes) // 2,
        "total_bytes": len(raw_bytes),
        "integrity": {
            "algorithm": "sha256",
            "recording_data_sha256": sha256_hex,
            "recording_data_sha512": sha512_hex,
        },
        "status": "completed",
        "files": {
            "data": "recording.sigmf-data",
            "meta": "recording.sigmf-meta",
            "manifest": "manifest.json",
        },
    }
    if manifest_overrides:
        manifest.update(manifest_overrides)

    (session_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    return session_dir


@pytest.fixture
def cu8_encoder() -> Callable[[np.ndarray], bytes]:
    return encode_iq_to_cu8_bytes


@pytest.fixture
def herculoids_session_writer() -> Callable[..., Path]:
    return write_herculoids_session


def write_capture_v1_session(
    session_dir: Path,
    raw_bytes: bytes,
    *,
    segment_sample_counts: list[int] | None = None,
    session_id: str = "hc-capture-v1-001",
    sample_rate_hz: float = 16_000.0,
    center_frequency_hz: float | None = None,
    utc_start: str | None = None,
    gain_db: float | None = None,
    description: str | None = None,
    manifest_overrides: dict[str, Any] | None = None,
) -> Path:
    """Cria uma sessão compatível com o contrato `capture/1` (single ou multissegmento)."""
    session_dir.mkdir(parents=True, exist_ok=True)
    total_samples = len(raw_bytes) // 2
    counts = segment_sample_counts if segment_sample_counts is not None else [total_samples]
    multi_segment = len(counts) > 1

    global_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    global_sha512 = hashlib.sha512(raw_bytes).hexdigest()

    segments_manifest: list[dict[str, Any]] = []
    collection_streams: list[dict[str, str]] = []
    sample_offset = 0

    for idx, sample_count in enumerate(counts):
        byte_start = sample_offset * 2
        byte_end = byte_start + sample_count * 2
        seg_bytes = raw_bytes[byte_start:byte_end]

        seg_name = f"segment_{idx:04d}" if multi_segment else "recording"
        data_file = f"{seg_name}.sigmf-data"
        meta_file = f"{seg_name}.sigmf-meta"
        (session_dir / data_file).write_bytes(seg_bytes)

        seg_sha256 = hashlib.sha256(seg_bytes).hexdigest()
        seg_sha512 = hashlib.sha512(seg_bytes).hexdigest()

        global_meta: dict[str, Any] = {
            "core:datatype": "cu8",
            "core:sample_rate": sample_rate_hz,
            "core:version": "1.2.0",
            "core:sha512": seg_sha512,
            "core:recorder": "herculoids-capture/0.4.0",
        }
        if description is not None:
            global_meta["core:description"] = description

        capture_meta: dict[str, Any] = {"core:sample_start": 0}
        if idx == 0 and utc_start is not None:
            capture_meta["core:datetime"] = utc_start
        if center_frequency_hz is not None:
            capture_meta["core:frequency"] = center_frequency_hz

        sigmf_meta = {
            "global": global_meta,
            "captures": [capture_meta],
            "annotations": [],
        }
        meta_text = json.dumps(sigmf_meta, indent=2) + "\n"
        meta_bytes = meta_text.encode("utf-8")
        (session_dir / meta_file).write_bytes(meta_bytes)
        meta_sha512 = hashlib.sha512(meta_bytes).hexdigest()

        segments_manifest.append(
            {
                "index": idx,
                "name": seg_name,
                "data": data_file,
                "meta": meta_file,
                "session_sample_offset": sample_offset,
                "sample_count": sample_count,
                "byte_count": len(seg_bytes),
                "sha256": seg_sha256,
                "sha512": seg_sha512,
            }
        )
        collection_streams.append({"name": seg_name, "hash": meta_sha512})
        sample_offset += sample_count

    if multi_segment:
        collection_doc = {
            "collection": {
                "core:version": "1.2.0",
                "core:streams": collection_streams,
            }
        }
        (session_dir / "recording.sigmf-collection").write_text(
            json.dumps(collection_doc, indent=2) + "\n", encoding="utf-8"
        )
        files_obj = {
            "collection": "recording.sigmf-collection",
            "manifest": "manifest.json",
        }
    else:
        files_obj = {
            "data": "recording.sigmf-data",
            "meta": "recording.sigmf-meta",
            "manifest": "manifest.json",
        }

    manifest: dict[str, Any] = {
        "contract_version": "capture/1",
        "session_id": session_id,
        "source_kind": "file_iq",
        "utc_start": utc_start,
        "center_frequency_hz": center_frequency_hz,
        "gain_db": gain_db,
        "sample_rate_hz": sample_rate_hz,
        "pointing": None,
        "datatype": "cu8",
        "iq_encoding": {
            "format": "cu8",
            "bytes_per_sample": 2,
            "order": "interleaved_iq",
            "offset": 127.5,
            "scale": 127.5,
        },
        "total_samples": total_samples,
        "total_bytes": len(raw_bytes),
        "integrity": {
            "algorithm": "sha256",
            "recording_data_sha256": global_sha256,
            "recording_data_sha512": global_sha512,
        },
        "segments": segments_manifest,
        "status": "completed",
        "files": files_obj,
    }
    if manifest_overrides:
        manifest.update(manifest_overrides)

    (session_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    return session_dir


@pytest.fixture
def capture_v1_session_writer() -> Callable[..., Path]:
    return write_capture_v1_session
