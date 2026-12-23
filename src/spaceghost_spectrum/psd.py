"""Estimador experimental de Densidade Espectral de Potência (PSD) bilateral para I/Q.

Este módulo é versionado separadamente (`psd_bilateral_exp/v1`) e NÃO substitui o método
relativo à mediana utilizado pelo contrato provisório `spectrum/v1` em `dsp.py`.

Fórmula (Caderno Técnico RA21-CT-002, §5.2):
    PSD_k[m] = |FFT(w · x_k)[m]|^2 / (Fs · sum(w[n]^2))
    PSD_mean[m] = (1 / M) · sum_{k=0}^{M-1} PSD_k[m]

Unidades:
    (amplitude_iq_normalizada)^2 / Hz (unidades digitais normalizadas por Hz).
    NUNCA representa dBm, Kelvin ou Jansky sem calibração radiométrica externa.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from scipy.signal.windows import hann

PSD_ESTIMATOR_VERSION = "psd_bilateral_exp/v1"
PSD_UNITS = "normalized_iq_power_per_hz"
PSD_NORMALIZATION_DESCRIPTION = (
    "PSD bilateral complexa por segmento (sem fator unilateral): "
    "PSD_k[m] = |FFT(w * x_k)[m]|^2 / (Fs * sum(w^2)), média linear entre segmentos."
)


@dataclass(frozen=True)
class PsdConfig:
    """Configuração explícita do estimador experimental de PSD bilateral."""

    sample_rate_hz: float
    fft_size: int
    overlap_samples: int = 0
    window_name: str = "hann_periodic"

    def validate(self) -> None:
        """Valida invariantes matemáticas da configuração da PSD."""
        if not math.isfinite(self.sample_rate_hz) or self.sample_rate_hz <= 0.0:
            raise ValueError("sample_rate_hz deve ser um número finito positivo.")
        if not isinstance(self.fft_size, int) or isinstance(self.fft_size, bool) or (
            self.fft_size < 2
        ):
            raise ValueError("fft_size deve ser um inteiro >= 2.")
        if (
            not isinstance(self.overlap_samples, int)
            or isinstance(self.overlap_samples, bool)
            or not (0 <= self.overlap_samples < self.fft_size)
        ):
            raise ValueError(
                f"overlap_samples ({self.overlap_samples}) deve satisfazer "
                f"0 <= overlap_samples < fft_size ({self.fft_size})."
            )
        if self.window_name != "hann_periodic":
            raise ValueError("Neste incremento apenas a janela 'hann_periodic' é suportada.")

    @property
    def step_samples(self) -> int:
        """Passo em amostras entre inícios de segmentos consecutivos (N - O)."""
        return self.fft_size - self.overlap_samples

    @property
    def bin_spacing_hz(self) -> float:
        """Espaçamento nominal entre bins da FFT (Fs / N), em Hz."""
        return float(self.sample_rate_hz / self.fft_size)


@dataclass(frozen=True)
class BilateralPsdResult:
    """Resultado do estimador experimental de PSD bilateral em escala linear."""

    estimator_version: str
    sample_rate_hz: float
    fft_size: int
    overlap_samples: int
    step_samples: int
    num_segments: int
    samples_processed: int
    samples_discarded_tail: int
    bin_spacing_hz: float
    enbw_bins: float
    enbw_hz: float
    offset_hz: NDArray[np.float64]
    psd_linear: NDArray[np.float64]
    integrated_power: float
    window_name: str
    units: str
    normalization: str
    statistical_independence_note: str


def _build_hann_periodic(fft_size: int) -> tuple[NDArray[np.float64], float, float]:
    """Retorna `(w, sum(w^2), enbw_bins)` para janela Hann periódica."""
    window = hann(fft_size, sym=False).astype(np.float64)
    window_energy = float(np.sum(window**2))
    window_sum = float(np.sum(window))
    if not math.isfinite(window_energy) or window_energy <= 0.0 or window_sum <= 0.0:
        raise ValueError("Propriedades da janela Hann inválidas.")
    # Largura de banda equivalente de ruído em bins: ENBW = N * sum(w^2) / (sum(w))^2
    enbw_bins = float(fft_size * window_energy / (window_sum**2))
    return window, window_energy, enbw_bins


class BilateralPsdAccumulator:
    """Acumulador incremental de PSD bilateral com suporte a sobreposição e streaming.

    Mantém apenas um buffer residual de tamanho < `fft_size` entre chunks consecutivos,
    garantindo equivalência numérica com o processamento integral e memória O(fft_size).
    """

    def __init__(self, config: PsdConfig) -> None:
        """Inicializa o acumulador validando a configuração e pré-computando a janela."""
        config.validate()
        self._config = config
        self._window, self._window_energy, self._enbw_bins = _build_hann_periodic(config.fft_size)
        self._denom = float(config.sample_rate_hz * self._window_energy)
        self._psd_sum = np.zeros(config.fft_size, dtype=np.float64)
        self._num_segments = 0
        self._total_samples_seen = 0
        self._buffer = np.empty(0, dtype=np.complex128)

    @property
    def num_segments(self) -> int:
        """Número de segmentos FFT já acumulados."""
        return self._num_segments

    def add_samples(self, iq_chunk: NDArray[np.complex128]) -> None:
        """Adiciona um chunk 1D de amostras complexas contínuas e acumula segmentos completos."""
        if iq_chunk.ndim != 1:
            raise ValueError("iq_chunk deve ser um vetor 1D.")
        if iq_chunk.size == 0:
            return
        if not np.iscomplexobj(iq_chunk):
            raise ValueError("iq_chunk deve ser um array complexo (I/Q).")
        if not np.all(np.isfinite(iq_chunk.real)) or not np.all(np.isfinite(iq_chunk.imag)):
            raise ValueError("iq_chunk contém valores não finitos (NaN ou Infinity).")

        self._total_samples_seen += int(iq_chunk.size)
        combined = np.concatenate((self._buffer, iq_chunk)) if self._buffer.size > 0 else iq_chunk

        fft_size = self._config.fft_size
        step = self._config.step_samples
        if combined.size < fft_size:
            self._buffer = combined.copy()
            return

        # Número de janelas completas que cabem no buffer combinado
        n_segs = 1 + (combined.size - fft_size) // step
        starts = np.arange(n_segs, dtype=np.intp) * step
        indices = starts[:, np.newaxis] + np.arange(fft_size, dtype=np.intp)[np.newaxis, :]
        segments = combined[indices]

        windowed = segments * self._window[np.newaxis, :]
        fft_out = np.fft.fft(windowed, axis=1)
        # Normalização bilateral: |FFT(w*x)|^2 / (Fs * sum(w^2)), sem fator 2x unilateral
        seg_psd = (np.abs(fft_out) ** 2) / self._denom
        self._psd_sum += np.sum(seg_psd, axis=0)
        self._num_segments += int(n_segs)

        # Preserva apenas o sufixo a partir do próximo início de janela (< fft_size)
        next_start = n_segs * step
        self._buffer = combined[next_start:].copy()

    def finalize(self) -> BilateralPsdResult:
        """Finaliza a média linear da PSD, aplica fftshift e calcula potência integrada."""
        if self._num_segments <= 0:
            raise ValueError(
                f"Amostras insuficientes ({self._total_samples_seen}) para formar ao menos "
                f"1 segmento de tamanho fft_size={self._config.fft_size}."
            )

        mean_psd = self._psd_sum / float(self._num_segments)
        shifted_psd = np.fft.fftshift(mean_psd).astype(np.float64)
        offset_hz = np.fft.fftshift(
            np.fft.fftfreq(self._config.fft_size, d=1.0 / self._config.sample_rate_hz)
        ).astype(np.float64)

        if not np.all(np.isfinite(offset_hz)) or not np.all(np.isfinite(shifted_psd)):
            raise ValueError("PSD resultante contém valores não finitos.")

        bin_spacing = self._config.bin_spacing_hz
        # Potência integrada bilateral: sum(PSD[k]) * df
        integrated_power = float(np.sum(shifted_psd) * bin_spacing)
        enbw_hz = float(self._enbw_bins * bin_spacing)

        # Amostras efetivamente cobertas pelo último segmento completo
        samples_covered = (
            self._config.fft_size + (self._num_segments - 1) * self._config.step_samples
        )
        samples_discarded_tail = self._total_samples_seen - samples_covered

        note = (
            "Segmentos disjuntos (overlap=0)."
            if self._config.overlap_samples == 0
            else (
                f"Segmentos sobrepostos (overlap={self._config.overlap_samples} amostras): "
                "os segmentos não são estatisticamente independentes por simples contagem."
            )
        )

        offset_hz.setflags(write=False)
        shifted_psd.setflags(write=False)

        return BilateralPsdResult(
            estimator_version=PSD_ESTIMATOR_VERSION,
            sample_rate_hz=float(self._config.sample_rate_hz),
            fft_size=self._config.fft_size,
            overlap_samples=self._config.overlap_samples,
            step_samples=self._config.step_samples,
            num_segments=self._num_segments,
            samples_processed=self._total_samples_seen,
            samples_discarded_tail=samples_discarded_tail,
            bin_spacing_hz=bin_spacing,
            enbw_bins=self._enbw_bins,
            enbw_hz=enbw_hz,
            offset_hz=offset_hz,
            psd_linear=shifted_psd,
            integrated_power=integrated_power,
            window_name=self._config.window_name,
            units=PSD_UNITS,
            normalization=PSD_NORMALIZATION_DESCRIPTION,
            statistical_independence_note=note,
        )


def compute_bilateral_psd(
    iq_samples: NDArray[np.complex128],
    config: PsdConfig,
) -> BilateralPsdResult:
    """Calcula a PSD bilateral experimental em processamento integral de referência."""
    config.validate()
    if iq_samples.ndim != 1:
        raise ValueError("iq_samples deve ser um vetor 1D.")
    if not np.iscomplexobj(iq_samples):
        raise ValueError("iq_samples deve ser um array complexo (I/Q).")
    if not np.all(np.isfinite(iq_samples.real)) or not np.all(np.isfinite(iq_samples.imag)):
        raise ValueError("iq_samples contém valores não finitos (NaN ou Infinity).")
    if iq_samples.size < config.fft_size:
        raise ValueError(
            f"Dados insuficientes: {iq_samples.size} amostras < fft_size={config.fft_size}."
        )

    accumulator = BilateralPsdAccumulator(config)
    accumulator.add_samples(iq_samples)
    return accumulator.finalize()
