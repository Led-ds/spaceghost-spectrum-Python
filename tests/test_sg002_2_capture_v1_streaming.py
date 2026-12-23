"""Testes obrigatórios do incremento SG-002.2: capture/1, multissegmento, coleção e streaming."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pytest

from spaceghost_spectrum.cli import main
from spaceghost_spectrum.dsp import compute_averaged_spectrum
from spaceghost_spectrum.export import validate_spectrum_v1_payload
from spaceghost_spectrum.iq_input import decode_cu8_bytes, inspect_iq_session
from spaceghost_spectrum.models import DspParams, SimulationParams
from spaceghost_spectrum.orchestration import analyze_iq_session
from spaceghost_spectrum.simulation import generate_iq_samples

# Tolerâncias numéricas congeladas a priori para equivalência espectral (ponto flutuante IEEE 754)
POWER_LINEAR_RTOL = 1e-12
POWER_LINEAR_ATOL = 1e-12
POWER_DB_RTOL = 1e-12
POWER_DB_ATOL = 1e-11


def _generate_cu8_tone_bytes(
    cu8_encoder: Callable[[np.ndarray], bytes],
    *,
    num_samples: int = 32 * 256,
    tone_offset_hz: float | None = 2_000.0,
    seed: int = 20260202,
) -> bytes:
    sim = generate_iq_samples(
        SimulationParams(
            sample_rate_hz=16_000.0,
            num_samples=num_samples,
            seed=seed,
            noise_power=0.04,
            tone_offset_hz=tone_offset_hz,
            tone_amplitude=0.10 if tone_offset_hz is not None else 0.0,
        )
    )
    return cu8_encoder(sim.iq_samples)


def test_capture_v1_single_segment_and_backward_compatibility_with_provisional(
    tmp_path: Path,
    cu8_encoder: Callable[[np.ndarray], bytes],
    herculoids_session_writer: Callable[..., Path],
    capture_v1_session_writer: Callable[..., Path],
) -> None:
    raw = _generate_cu8_tone_bytes(cu8_encoder, tone_offset_hz=+2_000.0)
    prov_dir = herculoids_session_writer(
        tmp_path / "provisional", raw, session_id="prov-single", sample_rate_hz=16_000.0
    )
    cap1_dir = capture_v1_session_writer(
        tmp_path / "capture_v1_single", raw, session_id="cap1-single", sample_rate_hz=16_000.0
    )

    res_prov = analyze_iq_session(prov_dir, fft_size=256)
    res_cap1 = analyze_iq_session(cap1_dir, fft_size=256)

    assert res_prov.session.contract_version == "0.1.0-provisional"
    assert res_cap1.session.contract_version == "capture/1"
    assert len(res_cap1.session.segments) == 1
    assert res_cap1.detection.candidate_offset_hz == 2_000.0
    assert np.allclose(
        res_prov.spectrum.power_linear,
        res_cap1.spectrum.power_linear,
        rtol=POWER_LINEAR_RTOL,
        atol=POWER_LINEAR_ATOL,
    )
    assert np.allclose(
        res_prov.spectrum.power_db_relative,
        res_cap1.spectrum.power_db_relative,
        rtol=POWER_DB_RTOL,
        atol=POWER_DB_ATOL,
    )


def test_capture_v1_multi_segment_non_aligned_equivalence_and_tail_handling(
    tmp_path: Path,
    cu8_encoder: Callable[[np.ndarray], bytes],
    capture_v1_session_writer: Callable[..., Path],
) -> None:
    """Comprova equivalência numérica entre arquivo único e múltiplos segmentos não alinhados."""
    # 32 * 256 + 37 amostras de cauda total; dividido em 5 segmentos propositalmente desalinhados
    total_samples = 32 * 256 + 37
    segment_counts = [100, 317, 2_003, 4_111, total_samples - (100 + 317 + 2_003 + 4_111)]
    raw = _generate_cu8_tone_bytes(cu8_encoder, num_samples=total_samples, tone_offset_hz=-2_000.0)

    single_dir = capture_v1_session_writer(
        tmp_path / "single", raw, session_id="equiv-single", sample_rate_hz=16_000.0
    )
    multi_dir = capture_v1_session_writer(
        tmp_path / "multi",
        raw,
        segment_sample_counts=segment_counts,
        session_id="equiv-multi",
        sample_rate_hz=16_000.0,
    )

    # Chunk pequeno e desalinhado de 300 bytes (150 amostras) para exercitar buffers de fronteira
    res_single = analyze_iq_session(single_dir, fft_size=256, chunk_bytes=300)
    res_multi = analyze_iq_session(multi_dir, fft_size=256, chunk_bytes=300)

    assert len(res_multi.session.segments) == 5
    assert res_multi.session.collection_path is not None
    assert res_multi.dsp_params.num_blocks == 32
    assert res_multi.samples_used == 32 * 256
    assert res_multi.samples_discarded_tail == 37
    assert res_multi.detection.candidate_offset_hz == -2_000.0

    assert np.allclose(
        res_single.spectrum.power_linear,
        res_multi.spectrum.power_linear,
        rtol=POWER_LINEAR_RTOL,
        atol=POWER_LINEAR_ATOL,
    )
    assert np.allclose(
        res_single.spectrum.power_db_relative,
        res_multi.spectrum.power_db_relative,
        rtol=POWER_DB_RTOL,
        atol=POWER_DB_ATOL,
    )


def test_incremental_streaming_matches_reference_full_memory_dsp(
    tmp_path: Path,
    cu8_encoder: Callable[[np.ndarray], bytes],
    capture_v1_session_writer: Callable[..., Path],
) -> None:
    """Equivalência entre processamento integral de referência e streaming incremental."""
    raw = _generate_cu8_tone_bytes(cu8_encoder, num_samples=32 * 256 + 19, tone_offset_hz=+2_000.0)
    iq_ref = decode_cu8_bytes(raw)[: 32 * 256]
    ref_spec = compute_averaged_spectrum(
        iq_ref,
        DspParams(sample_rate_hz=16_000.0, fft_size=256, num_blocks=32),
    )

    sess_dir = capture_v1_session_writer(
        tmp_path / "stream_vs_ref",
        raw,
        segment_sample_counts=[1_013, 2_500, 3_000, 32 * 256 + 19 - 6_513],
        session_id="stream-vs-ref",
    )
    inc_res = analyze_iq_session(sess_dir, fft_size=256, chunk_bytes=510)

    assert np.allclose(
        ref_spec.power_linear,
        inc_res.spectrum.power_linear,
        rtol=POWER_LINEAR_RTOL,
        atol=POWER_LINEAR_ATOL,
    )
    assert np.allclose(
        ref_spec.power_db_relative,
        inc_res.spectrum.power_db_relative,
        rtol=POWER_DB_RTOL,
        atol=POWER_DB_ATOL,
    )


def test_sigmf_collection_inconsistencies_are_rejected(
    tmp_path: Path,
    cu8_encoder: Callable[[np.ndarray], bytes],
    capture_v1_session_writer: Callable[..., Path],
) -> None:
    raw = _generate_cu8_tone_bytes(cu8_encoder, num_samples=512)

    # 1. Hash divergente na coleção
    dir_bad_hash = capture_v1_session_writer(
        tmp_path / "bad_coll_hash", raw, segment_sample_counts=[256, 256]
    )
    coll_path = dir_bad_hash / "recording.sigmf-collection"
    coll = json.loads(coll_path.read_text(encoding="utf-8"))
    coll["collection"]["core:streams"][1]["hash"] = "0" * 128
    coll_path.write_text(json.dumps(coll, indent=2), encoding="utf-8")
    with pytest.raises(ValueError, match="SHA-512"):
        inspect_iq_session(dir_bad_hash)

    # 2. Contagem de streams divergente
    dir_bad_count = capture_v1_session_writer(
        tmp_path / "bad_coll_count", raw, segment_sample_counts=[256, 256]
    )
    coll_path2 = dir_bad_count / "recording.sigmf-collection"
    coll2 = json.loads(coll_path2.read_text(encoding="utf-8"))
    coll2["collection"]["core:streams"] = coll2["collection"]["core:streams"][:1]
    coll_path2.write_text(json.dumps(coll2, indent=2), encoding="utf-8")
    with pytest.raises(ValueError, match="Contagem de core:streams"):
        inspect_iq_session(dir_bad_count)

    # 3. Nome de stream fora de ordem/divergente
    dir_bad_name = capture_v1_session_writer(
        tmp_path / "bad_coll_name", raw, segment_sample_counts=[256, 256]
    )
    coll_path3 = dir_bad_name / "recording.sigmf-collection"
    coll3 = json.loads(coll_path3.read_text(encoding="utf-8"))
    coll3["collection"]["core:streams"][0]["name"] = "wrong_name"
    coll_path3.write_text(json.dumps(coll3, indent=2), encoding="utf-8")
    with pytest.raises(ValueError, match="diverge"):
        inspect_iq_session(dir_bad_name)


def test_corrupted_byte_in_segment_rejects_and_produces_no_output(
    tmp_path: Path,
    cu8_encoder: Callable[[np.ndarray], bytes],
    capture_v1_session_writer: Callable[..., Path],
) -> None:
    raw = _generate_cu8_tone_bytes(cu8_encoder, num_samples=1_024)
    sess_dir = capture_v1_session_writer(
        tmp_path / "corrupt_seg", raw, segment_sample_counts=[512, 512]
    )
    # Corrompe 1 byte no segundo segmento
    seg1_path = sess_dir / "segment_0001.sigmf-data"
    seg1_bytes = bytearray(seg1_path.read_bytes())
    seg1_bytes[42] ^= 0x01
    seg1_path.write_bytes(bytes(seg1_bytes))

    out_dir = tmp_path / "should_not_exist"
    with pytest.raises(ValueError, match="SHA-256"):
        main(["analyze-iq", "--session-dir", str(sess_dir), "--output-dir", str(out_dir)])

    assert not (out_dir / "spectrum.json").exists()
    assert not (out_dir / "spectrum.png").exists()


def test_missing_duplicated_truncated_and_discontinuous_segments_rejected(
    tmp_path: Path,
    cu8_encoder: Callable[[np.ndarray], bytes],
    capture_v1_session_writer: Callable[..., Path],
) -> None:
    raw = _generate_cu8_tone_bytes(cu8_encoder, num_samples=1_024)

    # Segmento ausente
    dir_missing = capture_v1_session_writer(
        tmp_path / "missing_seg", raw, segment_sample_counts=[512, 512]
    )
    (dir_missing / "segment_0001.sigmf-data").unlink()
    with pytest.raises(FileNotFoundError):
        inspect_iq_session(dir_missing)

    # Segmento truncado
    dir_trunc = capture_v1_session_writer(
        tmp_path / "trunc_seg", raw, segment_sample_counts=[512, 512]
    )
    seg0 = dir_trunc / "segment_0000.sigmf-data"
    seg0.write_bytes(seg0.read_bytes()[:-3])
    with pytest.raises(ValueError, match="truncado|incompatível"):
        analyze_iq_session(dir_trunc, fft_size=256)

    # Segmento duplicado no manifesto
    dir_dup = capture_v1_session_writer(
        tmp_path / "dup_seg", raw, segment_sample_counts=[512, 512]
    )
    m_path = dir_dup / "manifest.json"
    m = json.loads(m_path.read_text(encoding="utf-8"))
    m["segments"][1]["data"] = m["segments"][0]["data"]
    m_path.write_text(json.dumps(m, indent=2), encoding="utf-8")
    with pytest.raises(ValueError, match="duplicado"):
        inspect_iq_session(dir_dup)

    # Descontinuidade em session_sample_offset
    dir_gap = capture_v1_session_writer(
        tmp_path / "gap_seg", raw, segment_sample_counts=[512, 512]
    )
    m_path2 = dir_gap / "manifest.json"
    m2 = json.loads(m_path2.read_text(encoding="utf-8"))
    m2["segments"][1]["session_sample_offset"] = 600
    m_path2.write_text(json.dumps(m2, indent=2), encoding="utf-8")
    with pytest.raises(ValueError, match="Descontinuidade"):
        inspect_iq_session(dir_gap)


def test_unsafe_paths_and_symlinks_rejected(
    tmp_path: Path,
    cu8_encoder: Callable[[np.ndarray], bytes],
    capture_v1_session_writer: Callable[..., Path],
) -> None:
    raw = _generate_cu8_tone_bytes(cu8_encoder, num_samples=512)

    # Path traversal no manifesto
    for bad_name in ("../escape.sigmf-data", "/etc/passwd", "sub/segment_0000.sigmf-data"):
        sess_dir = capture_v1_session_writer(
            tmp_path / f"bad_path_{abs(hash(bad_name))}", raw, segment_sample_counts=[512]
        )
        m_path = sess_dir / "manifest.json"
        m = json.loads(m_path.read_text(encoding="utf-8"))
        m["segments"][0]["data"] = bad_name
        m["files"]["data"] = bad_name
        m_path.write_text(json.dumps(m, indent=2), encoding="utf-8")
        with pytest.raises(ValueError, match="inseguro"):
            inspect_iq_session(sess_dir)

    # Symlink escapando do diretório da sessão
    outside_file = tmp_path / "outside.sigmf-data"
    outside_file.write_bytes(raw)
    sym_dir = capture_v1_session_writer(tmp_path / "sym_sess", raw, segment_sample_counts=[512])
    data_link = sym_dir / "recording.sigmf-data"
    data_link.unlink()
    data_link.symlink_to(outside_file)
    with pytest.raises(ValueError, match="simbólico"):
        inspect_iq_session(sym_dir)


def test_incomplete_session_unsupported_versions_formats_and_inconsistent_metadata(
    tmp_path: Path,
    cu8_encoder: Callable[[np.ndarray], bytes],
    capture_v1_session_writer: Callable[..., Path],
) -> None:
    raw = _generate_cu8_tone_bytes(cu8_encoder, num_samples=512)

    # Sessão incompleta
    d_inc = capture_v1_session_writer(
        tmp_path / "incomplete", raw, manifest_overrides={"status": "recording"}
    )
    with pytest.raises(ValueError, match="completed"):
        inspect_iq_session(d_inc)

    # Versão não suportada
    d_ver = capture_v1_session_writer(
        tmp_path / "bad_ver", raw, manifest_overrides={"contract_version": "capture/2"}
    )
    with pytest.raises(ValueError, match="contract_version"):
        inspect_iq_session(d_ver)

    # Formato não suportado (CF32_LE fora do contrato HC-004.A)
    d_fmt = capture_v1_session_writer(
        tmp_path / "bad_fmt", raw, manifest_overrides={"datatype": "cf32_le"}
    )
    with pytest.raises(ValueError, match="datatype"):
        inspect_iq_session(d_fmt)

    # core:datetime indevido no segmento 1
    d_dt = capture_v1_session_writer(
        tmp_path / "bad_dt_seg1",
        raw,
        segment_sample_counts=[256, 256],
        utc_start="2026-12-23T00:00:00Z",
    )
    meta1_path = d_dt / "segment_0001.sigmf-meta"
    meta1 = json.loads(meta1_path.read_text(encoding="utf-8"))
    meta1["captures"][0]["core:datetime"] = "2026-12-23T00:00:01Z"
    meta1_path.write_text(json.dumps(meta1, indent=2), encoding="utf-8")
    with pytest.raises(ValueError, match="core:datetime"):
        inspect_iq_session(d_dt)


def test_cli_capture_v1_preserves_original_files_and_synthetic_provenance(
    tmp_path: Path,
    cu8_encoder: Callable[[np.ndarray], bytes],
    capture_v1_session_writer: Callable[..., Path],
) -> None:
    raw = _generate_cu8_tone_bytes(cu8_encoder, num_samples=32 * 256, tone_offset_hz=+2_000.0)
    sess_dir = capture_v1_session_writer(
        tmp_path / "cli_multi_sess",
        raw,
        segment_sample_counts=[2_000, 3_000, 32 * 256 - 5_000],
        session_id="sg0022-synthetic-file",
        description="Sessao sintetica de validacao DSP via file_iq",
    )
    before_files = {p.name: p.read_bytes() for p in sess_dir.iterdir() if p.is_file()}

    out_dir = tmp_path / "cli_out"
    exit_code = main(
        [
            "analyze-iq",
            "--session-dir",
            str(sess_dir),
            "--output-dir",
            str(out_dir),
            "--fft-size",
            "256",
            "--chunk-bytes",
            "2048",
        ]
    )
    assert exit_code == 0

    # Preservação absoluta dos arquivos originais
    after_files = {p.name: p.read_bytes() for p in sess_dir.iterdir() if p.is_file()}
    assert before_files == after_files

    payload = json.loads((out_dir / "spectrum.json").read_text(encoding="utf-8"))
    validate_spectrum_v1_payload(payload)
    # Mantém compatibilidade com o contrato Java harmonizado (source_kind = file_iq)
    assert payload["source_kind"] == "file_iq"
    assert payload["candidate_offset_hz"] == 2_000.0

    meta = json.loads((out_dir / "analysis_metadata.json").read_text(encoding="utf-8"))
    assert meta["input_contract_version"] == "capture/1"
    assert meta["provenance"]["ingestion_modality"] == "file_iq"
    assert meta["provenance"]["scientific_origin"] == "synthetic"
    assert meta["source_session"]["segment_count"] == 3
    assert meta["source_session"]["collection_file"] == "recording.sigmf-collection"
    assert meta["dsp_params"]["num_blocks"] == 32
    assert meta["dsp_params"]["samples_discarded_tail"] == 0
