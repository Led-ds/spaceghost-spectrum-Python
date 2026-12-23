"""Núcleo matemático funcional de DSP para estimação espectral por média de blocos."""

from __future__ import annotations

import math

import numpy as np
from numpy.typing import NDArray
from scipy.signal.windows import hann

from spaceghost_spectrum.models import DspParams, SpectrumResult

POWER_FLOOR_EPSILON = 1e-30
FFT_NORMALIZATION_DESCRIPTION = (
    "Potência por bin normalizada pela norma L2 da janela periódica: "
    "P_k[m] = |FFT(x_k * w)[m]|^2 / sum(w^2), preservando potência média de ruído branco."
)
DB_REFERENCE_DESCRIPTION = (
    "Decibéis relativos à mediana espectral em escala linear após média dos blocos e fftshift: "
    "10 * log10(P_mean[m] / median(P_mean))."
)


def validate_dsp_inputs(iq_samples: NDArray[np.complex128], params: DspParams) -> None:
    """Valida amostras I/Q e parâmetros do cálculo espectral."""
    if iq_samples.ndim != 1:
        raise ValueError("iq_samples deve ser um vetor 1D.")
    if not np.iscomplexobj(iq_samples):
        raise ValueError("iq_samples deve ser um array complexo (I/Q).")
    if not np.all(np.isfinite(iq_samples.real)) or not np.all(np.isfinite(iq_samples.imag)):
        raise ValueError("iq_samples contém valores não finitos (NaN ou Infinity).")
    if not math.isfinite(params.sample_rate_hz) or params.sample_rate_hz <= 0.0:
        raise ValueError("sample_rate_hz deve ser um número finito positivo.")
    if not isinstance(params.fft_size, int) or params.fft_size <= 0:
        raise ValueError("fft_size deve ser um inteiro positivo.")
    if not isinstance(params.num_blocks, int) or params.num_blocks <= 0:
        raise ValueError("num_blocks deve ser um inteiro positivo.")
    if params.overlap_samples != 0:
        raise ValueError(
            "Neste incremento SG-001 apenas blocos sem sobreposição (overlap=0) são suportados."
        )
    if params.window_name != "hann_periodic":
        raise ValueError("Neste incremento SG-001 apenas a janela 'hann_periodic' é suportada.")

    required_samples = params.fft_size * params.num_blocks
    if iq_samples.size != required_samples:
        raise ValueError(
            f"Número de amostras incompatível: esperado {required_samples} "
            f"({params.num_blocks} blocos x {params.fft_size}), recebido {iq_samples.size}."
        )


def compute_averaged_spectrum(
    iq_samples: NDArray[np.complex128],
    params: DspParams,
) -> SpectrumResult:
    """Calcula o espectro médio em potência linear e converte para dB relativos à mediana.

    Passos:
    1. Segmenta em `num_blocks` blocos consecutivos de `fft_size` amostras sem sobreposição.
    2. Aplica janela Hann periódica (`sym=False`) a cada bloco.
    3. Calcula FFT complexa por bloco e potência linear normalizada por `sum(w^2)`.
    4. Calcula média aritmética da potência em escala linear sobre os blocos.
    5. Aplica `fftshift` ao espectro e ao eixo assinado de frequências relativas em Hz.
    6. Converte para dB relativos à mediana espectral linear.
    """
    validate_dsp_inputs(iq_samples, params)

    blocks = np.reshape(iq_samples, (params.num_blocks, params.fft_size))
    window = hann(params.fft_size, sym=False).astype(np.float64)
    window_energy = float(np.sum(window**2))
    if not math.isfinite(window_energy) or window_energy <= 0.0:
        raise ValueError("Energia da janela inválida.")

    windowed_blocks = blocks * window[np.newaxis, :]
    fft_blocks = np.fft.fft(windowed_blocks, axis=1)
    block_power_linear = (np.abs(fft_blocks) ** 2) / window_energy

    mean_power_linear = np.mean(block_power_linear, axis=0)
    shifted_power_linear = np.fft.fftshift(mean_power_linear).astype(np.float64)

    offset_hz = np.fft.fftshift(
        np.fft.fftfreq(params.fft_size, d=1.0 / params.sample_rate_hz)
    ).astype(np.float64)

    median_power_linear = float(np.median(shifted_power_linear))
    if not math.isfinite(median_power_linear) or median_power_linear <= 0.0:
        raise ValueError("Mediana espectral linear deve ser finita e estritamente positiva.")

    safe_power_linear = np.maximum(shifted_power_linear, POWER_FLOOR_EPSILON)
    power_db_relative = (10.0 * np.log10(safe_power_linear / median_power_linear)).astype(
        np.float64
    )

    if not np.all(np.isfinite(offset_hz)) or not np.all(np.isfinite(power_db_relative)):
        raise ValueError("Espectro resultante contém valores não finitos.")

    offset_hz.setflags(write=False)
    shifted_power_linear.setflags(write=False)
    power_db_relative.setflags(write=False)

    return SpectrumResult(
        sample_rate_hz=float(params.sample_rate_hz),
        fft_size=params.fft_size,
        num_blocks=params.num_blocks,
        frequency_resolution_hz=float(params.sample_rate_hz / params.fft_size),
        offset_hz=offset_hz,
        power_linear=shifted_power_linear,
        median_power_linear=median_power_linear,
        power_db_relative=power_db_relative,
        window_name=params.window_name,
        fft_normalization=FFT_NORMALIZATION_DESCRIPTION,
        db_reference=DB_REFERENCE_DESCRIPTION,
    )


class LinearPowerSpectrumAccumulator:
    """Acumulador incremental de periodogramas em potência linear para processamento em streaming.

    Mantém memória proporcional apenas a `fft_size` (independente da duração da gravação),
    preservando exatamente a janela Hann periódica, normalização por `sum(w^2)` e média
    em escala linear antes da conversão para dB relativos à mediana.
    """

    def __init__(
        self,
        *,
        sample_rate_hz: float,
        fft_size: int,
        window_name: str = "hann_periodic",
    ) -> None:
        """Inicializa o acumulador validando taxa de amostragem, tamanho da FFT e janela."""
        if not math.isfinite(sample_rate_hz) or sample_rate_hz <= 0.0:
            raise ValueError("sample_rate_hz deve ser um número finito positivo.")
        if not isinstance(fft_size, int) or isinstance(fft_size, bool) or fft_size <= 0:
            raise ValueError("fft_size deve ser um inteiro positivo.")
        if window_name != "hann_periodic":
            raise ValueError("Apenas a janela 'hann_periodic' é suportada.")

        self._sample_rate_hz = float(sample_rate_hz)
        self._fft_size = fft_size
        self._window_name = window_name
        self._window = hann(fft_size, sym=False).astype(np.float64)
        self._window_energy = float(np.sum(self._window**2))
        if not math.isfinite(self._window_energy) or self._window_energy <= 0.0:
            raise ValueError("Energia da janela inválida.")

        # Acumulador de soma de potência linear (não normalizada por num_blocks ainda)
        self._power_sum_linear = np.zeros(fft_size, dtype=np.float64)
        self._num_blocks = 0

    @property
    def num_blocks(self) -> int:
        """Quantidade acumulada de blocos FFT válidos."""
        return self._num_blocks

    def add_blocks(self, blocks_iq: NDArray[np.complex128]) -> None:
        """Acumula um lote 2D `(num_lote, fft_size)` de blocos I/Q em potência linear."""
        if blocks_iq.ndim != 2 or blocks_iq.shape[1] != self._fft_size:
            raise ValueError(
                f"blocks_iq deve ter formato (k, {self._fft_size}), recebido {blocks_iq.shape}."
            )
        if blocks_iq.shape[0] == 0:
            return
        if not np.iscomplexobj(blocks_iq):
            raise ValueError("blocks_iq deve ser complexo (I/Q).")
        if not np.all(np.isfinite(blocks_iq.real)) or not np.all(np.isfinite(blocks_iq.imag)):
            raise ValueError("blocks_iq contém valores não finitos (NaN ou Infinity).")

        windowed = blocks_iq * self._window[np.newaxis, :]
        fft_blocks = np.fft.fft(windowed, axis=1)
        # Normalização por sum(w^2) idêntica à função compute_averaged_spectrum
        block_power_linear = (np.abs(fft_blocks) ** 2) / self._window_energy
        self._power_sum_linear += np.sum(block_power_linear, axis=0)
        self._num_blocks += int(blocks_iq.shape[0])

    def finalize(self) -> SpectrumResult:
        """Finaliza a média linear, aplica fftshift e converte para dB relativos à mediana."""
        if self._num_blocks <= 0:
            raise ValueError("Nenhum bloco FFT foi acumulado para finalizar o espectro.")

        mean_power_linear = self._power_sum_linear / float(self._num_blocks)
        shifted_power_linear = np.fft.fftshift(mean_power_linear).astype(np.float64)

        offset_hz = np.fft.fftshift(
            np.fft.fftfreq(self._fft_size, d=1.0 / self._sample_rate_hz)
        ).astype(np.float64)

        median_power_linear = float(np.median(shifted_power_linear))
        if not math.isfinite(median_power_linear) or median_power_linear <= 0.0:
            raise ValueError("Mediana espectral linear deve ser finita e estritamente positiva.")

        safe_power_linear = np.maximum(shifted_power_linear, POWER_FLOOR_EPSILON)
        power_db_relative = (10.0 * np.log10(safe_power_linear / median_power_linear)).astype(
            np.float64
        )

        if not np.all(np.isfinite(offset_hz)) or not np.all(np.isfinite(power_db_relative)):
            raise ValueError("Espectro resultante contém valores não finitos.")

        offset_hz.setflags(write=False)
        shifted_power_linear.setflags(write=False)
        power_db_relative.setflags(write=False)

        return SpectrumResult(
            sample_rate_hz=self._sample_rate_hz,
            fft_size=self._fft_size,
            num_blocks=self._num_blocks,
            frequency_resolution_hz=float(self._sample_rate_hz / self._fft_size),
            offset_hz=offset_hz,
            power_linear=shifted_power_linear,
            median_power_linear=median_power_linear,
            power_db_relative=power_db_relative,
            window_name=self._window_name,
            fft_normalization=FFT_NORMALIZATION_DESCRIPTION,
            db_reference=DB_REFERENCE_DESCRIPTION,
        )

