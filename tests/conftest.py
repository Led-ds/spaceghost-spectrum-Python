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
