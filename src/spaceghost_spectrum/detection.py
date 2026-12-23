"""Detector espectral cego baseado em limiar experimental acima da mediana."""

from __future__ import annotations

import math

import numpy as np
from numpy.typing import NDArray

from spaceghost_spectrum.models import DetectionParams, DetectionResult


def detect_spectral_candidate(
    offset_hz: NDArray[np.float64],
    power_db_relative: NDArray[np.float64],
    params: DetectionParams | None = None,
) -> DetectionResult:
    """Identifica o candidato espectral dominante sem conhecer frequências esperadas.

    O detector recebe exclusivamente o eixo de frequências relativas, a potência
    em dB relativos à mediana e o limiar experimental previamente definido.
    """
    detection_params = params if params is not None else DetectionParams()

    if not math.isfinite(detection_params.threshold_db_relative) or (
        detection_params.threshold_db_relative <= 0.0
    ):
        raise ValueError("threshold_db_relative deve ser um número finito positivo.")
    if offset_hz.ndim != 1 or power_db_relative.ndim != 1:
        raise ValueError("offset_hz e power_db_relative devem ser vetores 1D.")
    if offset_hz.size == 0 or offset_hz.size != power_db_relative.size:
        raise ValueError("offset_hz e power_db_relative devem ser não vazios e de mesma dimensão.")
    if not np.all(np.isfinite(offset_hz)) or not np.all(np.isfinite(power_db_relative)):
        raise ValueError("Entradas do detector contêm valores não finitos.")
    if offset_hz.size > 1 and not np.all(np.diff(offset_hz) > 0.0):
        raise ValueError("offset_hz deve ser estritamente crescente.")

    peak_index = int(np.argmax(power_db_relative))
    peak_offset_hz = float(offset_hz[peak_index])
    peak_power_db = float(power_db_relative[peak_index])
    detected = peak_power_db >= detection_params.threshold_db_relative

    return DetectionResult(
        candidate_offset_hz=peak_offset_hz if detected else None,
        peak_offset_hz=peak_offset_hz,
        peak_power_db_relative=peak_power_db,
        threshold_db_relative=float(detection_params.threshold_db_relative),
        detected=detected,
    )
