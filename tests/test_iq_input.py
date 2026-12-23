"""Testes unitários do adaptador de entrada SigMF CU8 (Herculoids-Capture)."""

from __future__ import annotations

import math
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from spaceghost_spectrum.iq_input import decode_cu8_bytes, load_herculoids_session


def test_decode_cu8_bytes_normalization_and_immutability() -> None:
    raw = bytes([0, 255, 255, 0, 128, 127])
    iq = decode_cu8_bytes(raw)

    assert iq.dtype == np.complex128
    assert iq.shape == (3,)
    assert not iq.flags.writeable
    assert math.isclose(iq[0].real, -1.0, abs_tol=1e-12)
    assert math.isclose(iq[0].imag, +1.0, abs_tol=1e-12)
    assert math.isclose(iq[1].real, +1.0, abs_tol=1e-12)
    assert math.isclose(iq[1].imag, -1.0, abs_tol=1e-12)
    assert math.isclose(iq[2].real, +0.5 / 127.5, abs_tol=1e-12)
    assert math.isclose(iq[2].imag, -0.5 / 127.5, abs_tol=1e-12)


def test_decode_cu8_matches_herculoids_fixture_sign_convention_and_iq_swap() -> None:
    """Valida a convenção de sinal da fixture tone_pos2000hz_8ksps_cu8.iq do Herculoids-Capture."""
    fixture_hex = "FF 80 80 FF 00 80 80 00 FF 80 80 FF 00 80 80 00"
    raw = bytes.fromhex(fixture_hex)
    fs = 8_000.0

    iq = decode_cu8_bytes(raw)
    assert iq.size == 8
    freqs = np.fft.fftshift(np.fft.fftfreq(iq.size, d=1.0 / fs))
    mag = np.abs(np.fft.fftshift(np.fft.fft(iq)))

    peak_hz = float(freqs[int(np.argmax(mag))])
    assert math.isclose(peak_hz, 2_000.0, abs_tol=1e-9)

    pos_idx = int(np.where(freqs == 2_000.0)[0][0])
    neg_idx = int(np.where(freqs == -2_000.0)[0][0])
    assert mag[pos_idx] > 100.0 * mag[neg_idx]

    # Teste negativo de inversão I/Q: trocar I e Q desloca o pico para -2.000 Hz
    raw_swapped = bytearray(len(raw))
    raw_swapped[0::2] = raw[1::2]
    raw_swapped[1::2] = raw[0::2]
    iq_swapped = decode_cu8_bytes(bytes(raw_swapped))
    mag_swapped = np.abs(np.fft.fftshift(np.fft.fft(iq_swapped)))
    peak_swapped_hz = float(freqs[int(np.argmax(mag_swapped))])
    assert math.isclose(peak_swapped_hz, -2_000.0, abs_tol=1e-9)


def test_decode_cu8_rejects_empty_and_odd_length_bytes() -> None:
    with pytest.raises(ValueError, match="vazios"):
        decode_cu8_bytes(b"")

    with pytest.raises(ValueError, match="truncado|desalinhado"):
        decode_cu8_bytes(bytes([128, 128, 255]))


def test_load_session_preserves_unknown_metadata_as_none_and_raw_bytes(
    tmp_path: Path,
    herculoids_session_writer: Callable[..., Path],
) -> None:
    raw = bytes.fromhex("FF 80 80 FF 00 80 80 00 FF 80 80 FF 00 80 80 00")
    session_dir = herculoids_session_writer(
        tmp_path / "sess_unknown_meta",
        raw,
        sample_rate_hz=8_000.0,
        center_frequency_hz=None,
        utc_start=None,
        gain_db=None,
    )

    loaded = load_herculoids_session(session_dir)
    assert loaded.center_frequency_hz is None
    assert loaded.utc_start is None
    assert loaded.gain_db is None
    assert loaded.pointing is None
    assert loaded.raw_cu8_bytes == raw
    assert loaded.total_samples == 8
    assert loaded.total_bytes == 16
    assert not loaded.iq_samples.flags.writeable


def test_load_session_rejects_truncated_data_file(
    tmp_path: Path,
    herculoids_session_writer: Callable[..., Path],
) -> None:
    raw = bytes([128, 128] * 64)
    session_dir = herculoids_session_writer(tmp_path / "sess_trunc", raw)
    # Trunca o arquivo binário em 1 byte após escrita do manifesto
    (session_dir / "recording.sigmf-data").write_bytes(raw[:-1])

    with pytest.raises(ValueError, match="truncado|incompatível"):
        load_herculoids_session(session_dir)


def test_load_session_rejects_corrupted_data_hash_mismatch(
    tmp_path: Path,
    herculoids_session_writer: Callable[..., Path],
) -> None:
    raw = bytearray([128, 128] * 64)
    session_dir = herculoids_session_writer(tmp_path / "sess_corrupt", bytes(raw))
    # Altera 1 bit mantendo exatamente o mesmo tamanho
    raw[10] ^= 0x01
    (session_dir / "recording.sigmf-data").write_bytes(bytes(raw))

    with pytest.raises(ValueError, match="SHA-256"):
        load_herculoids_session(session_dir)


@pytest.mark.parametrize(
    ("manifest_overrides", "meta_global_overrides", "meta_capture_overrides", "err_pattern"),
    [
        ({"status": "in_progress"}, None, None, "completed"),
        ({"contract_version": "9.9.9"}, None, None, "contract_version"),
        ({"datatype": "cf32_le"}, None, None, "datatype"),
        (None, {"core:sample_rate": 32_000.0}, None, "sample_rate"),
        (None, {"core:version": "0.9.0"}, None, "core:version"),
        (None, None, {"core:frequency": 1_420_405_751.77}, "frequência central"),
    ],
)
def test_load_session_rejects_invalid_or_inconsistent_metadata(
    tmp_path: Path,
    herculoids_session_writer: Callable[..., Path],
    manifest_overrides: dict[str, Any] | None,
    meta_global_overrides: dict[str, Any] | None,
    meta_capture_overrides: dict[str, Any] | None,
    err_pattern: str,
) -> None:
    raw = bytes([128, 128] * 64)
    session_dir = herculoids_session_writer(
        tmp_path / "sess_invalid_meta",
        raw,
        manifest_overrides=manifest_overrides,
        meta_global_overrides=meta_global_overrides,
        meta_capture_overrides=meta_capture_overrides,
    )

    with pytest.raises(ValueError, match=err_pattern):
        load_herculoids_session(session_dir)
