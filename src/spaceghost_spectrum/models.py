"""Modelos de domínio imutáveis do SpaceGhost-Spectrum."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray


@dataclass(frozen=True)
class SimulationParams:
    """Parâmetros explícitos para geração de amostras I/Q sintéticas."""

    sample_rate_hz: float
    num_samples: int
    seed: int
    noise_power: float = 1.0
    tone_offset_hz: float | None = None
    tone_amplitude: float = 0.0
    tone_initial_phase_rad: float = 0.0

    @property
    def tone_power(self) -> float:
        """Potência média do tom complexo (|A|^2)."""
        if self.tone_offset_hz is None or self.tone_amplitude == 0.0:
            return 0.0
        return float(self.tone_amplitude**2)

    @property
    def time_domain_snr_db(self) -> float | None:
        """Relação sinal-ruído no domínio do tempo em dB, ou None se não há tom."""
        if self.tone_power <= 0.0:
            return None
        return float(10.0 * np.log10(self.tone_power / self.noise_power))


@dataclass(frozen=True)
class SimulatedSignal:
    """Amostras I/Q sintéticas preservadas junto aos parâmetros de geração."""

    iq_samples: NDArray[np.complex128]
    params: SimulationParams


@dataclass(frozen=True)
class DspParams:
    """Parâmetros do pipeline de análise espectral por média de blocos."""

    sample_rate_hz: float
    fft_size: int
    num_blocks: int
    window_name: str = "hann_periodic"
    overlap_samples: int = 0


@dataclass(frozen=True)
class SpectrumResult:
    """Espectro derivado a partir de amostras I/Q."""

    sample_rate_hz: float
    fft_size: int
    num_blocks: int
    frequency_resolution_hz: float
    offset_hz: NDArray[np.float64]
    power_linear: NDArray[np.float64]
    median_power_linear: float
    power_db_relative: NDArray[np.float64]
    window_name: str
    fft_normalization: str
    db_reference: str


@dataclass(frozen=True)
class DetectionParams:
    """Parâmetros do detector espectral (sem qualquer frequência esperada)."""

    threshold_db_relative: float = 10.0


@dataclass(frozen=True)
class DetectionResult:
    """Resultado do detector cego sobre um espectro em dB relativos à mediana."""

    candidate_offset_hz: float | None
    peak_offset_hz: float
    peak_power_db_relative: float
    threshold_db_relative: float
    detected: bool


@dataclass(frozen=True)
class ExperimentCaseSpec:
    """Definição de um caso do experimento SG-001."""

    case_id: str
    session_id: str
    label: str
    simulation_params: SimulationParams
    center_frequency_hz: float | None = None


@dataclass(frozen=True)
class ExperimentCaseResult:
    """Resultado completo de um caso do experimento, preservando entradas e derivados."""

    spec: ExperimentCaseSpec
    signal: SimulatedSignal
    dsp_params: DspParams
    spectrum: SpectrumResult
    detection_params: DetectionParams
    detection: DetectionResult


@dataclass(frozen=True)
class IqSegmentDescriptor:
    """Metadados validados de um segmento individual de uma sessão I/Q."""

    index: int
    name: str
    data_path: Path
    meta_path: Path
    session_sample_offset: int
    sample_count: int
    byte_count: int
    expected_sha256: str
    expected_sha512: str
    meta_sha512: str


@dataclass(frozen=True)
class IqSessionDescriptor:
    """Modelo interno normalizado de sessão I/Q (0.1.0-provisional ou capture/1) sem carga RAM."""

    session_id: str
    source_kind: str
    contract_version: str
    session_dir: Path
    manifest_path: Path
    collection_path: Path | None
    sample_rate_hz: float
    center_frequency_hz: float | None
    utc_start: str | None
    gain_db: float | None
    pointing: dict[str, Any] | None
    datatype: str
    iq_offset: float
    iq_scale: float
    total_samples: int
    total_bytes: int
    sha256: str
    sha512: str
    segments: tuple[IqSegmentDescriptor, ...]
    provenance_origin: str = "file_iq"


@dataclass(frozen=True)
class LoadedIqSession:
    """Sessão I/Q CU8 carregada em memória (interface legada SG-002 preservada)."""

    session_id: str
    source_kind: str
    contract_version: str
    session_dir: Path
    data_path: Path
    meta_path: Path
    manifest_path: Path
    sample_rate_hz: float
    center_frequency_hz: float | None
    utc_start: str | None
    gain_db: float | None
    pointing: dict[str, Any] | None
    datatype: str
    total_samples: int
    total_bytes: int
    sha256: str
    sha512: str
    raw_cu8_bytes: bytes
    iq_samples: NDArray[np.complex128]


@dataclass(frozen=True)
class IqAnalysisResult:
    """Resultado da análise espectral incremental de uma sessão I/Q importada."""

    session: IqSessionDescriptor
    dsp_params: DspParams
    samples_used: int
    samples_discarded_tail: int
    spectrum: SpectrumResult
    detection_params: DetectionParams
    detection: DetectionResult
    chunk_bytes: int = 65_536


