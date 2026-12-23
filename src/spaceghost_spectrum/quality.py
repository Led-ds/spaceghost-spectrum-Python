"""Avaliador de qualidade científica e separação entre estado operacional e resultado científico."""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum
from typing import Any

import numpy as np
from numpy.typing import NDArray

from spaceghost_spectrum.models import DetectionResult, SpectrumResult


class OperationalStatus(str, Enum):
    """Estado operacional da execução do pipeline."""

    OK = "OK"
    DEGRADED = "DEGRADED"
    FAILED = "FAILED"


class ScientificOutcome(str, Enum):
    """Estado científico do resultado da análise espectral.

    Dados cientificamente insuficientes ou comprometidos devem resultar em `INCONCLUSIVE`,
    nunca sendo apresentados como `NO_CANDIDATE`.
    """

    CANDIDATE = "CANDIDATE"
    NO_CANDIDATE = "NO_CANDIDATE"
    INCONCLUSIVE = "INCONCLUSIVE"


@dataclass(frozen=True)
class QualityThresholds:
    """Critérios explícitos e congelados para avaliação de qualidade."""

    min_valid_blocks: int = 1
    digital_clipping_limit: float = 0.999
    digital_clipping_warn_fraction: float = 0.01
    digital_clipping_fail_fraction: float = 0.10
    dc_power_ratio_warn: float = 10.0
    degenerate_variance_eps: float = 1e-24


@dataclass(frozen=True)
class QualityIssue:
    """Achado individual de qualidade (alerta ou condição bloqueante)."""

    code: str
    severity: str  # "warning" | "error"
    message: str


@dataclass(frozen=True)
class QualityReport:
    """Relatório estruturado de qualidade, separado do contrato provisório spectrum/v1."""

    operational_status: OperationalStatus
    scientific_outcome: ScientificOutcome
    is_scientifically_valid: bool
    issues: tuple[QualityIssue, ...]
    metrics: dict[str, Any]
    metadata_limitations: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        """Serializa o relatório de qualidade para JSON (metadados/relatórios separados)."""
        return {
            "operational_status": self.operational_status.value,
            "scientific_outcome": self.scientific_outcome.value,
            "is_scientifically_valid": self.is_scientifically_valid,
            "issues": [
                {"code": i.code, "severity": i.severity, "message": i.message}
                for i in self.issues
            ],
            "metrics": dict(self.metrics),
            "metadata_limitations": list(self.metadata_limitations),
        }


class QualityEvaluator:
    """Avalia integridade numérica, sinais degenerados, clipping digital, DC e metadados."""

    def __init__(self, thresholds: QualityThresholds | None = None) -> None:
        """Inicializa o avaliador com critérios explícitos de qualidade."""
        self._thresholds = thresholds if thresholds is not None else QualityThresholds()

    def evaluate(
        self,
        *,
        iq_samples: NDArray[np.complex128] | None = None,
        spectrum: SpectrumResult | None = None,
        detection: DetectionResult | None = None,
        fft_size: int | None = None,
        num_valid_blocks: int | None = None,
        has_discontinuity: bool = False,
        center_frequency_hz: float | None = None,
        utc_start: str | None = None,
        is_synthetic: bool = False,
    ) -> QualityReport:
        """Produz um `QualityReport` separando estado operacional e desfecho científico."""
        issues: list[QualityIssue] = []
        metrics: dict[str, Any] = {}
        limitations: list[str] = []

        # 1. Verificação de amostras no domínio do tempo (quando fornecidas)
        if iq_samples is not None:
            metrics["num_samples"] = int(iq_samples.size)
            if iq_samples.size == 0:
                issues.append(
                    QualityIssue("INSUFFICIENT_DATA", "error", "Vetor de amostras I/Q vazio.")
                )
            else:
                finite_mask = np.isfinite(iq_samples.real) & np.isfinite(iq_samples.imag)
                non_finite_count = int(iq_samples.size - np.sum(finite_mask))
                metrics["non_finite_samples"] = non_finite_count
                if non_finite_count > 0:
                    issues.append(
                        QualityIssue(
                            "NON_FINITE_SAMPLES",
                            "error",
                            f"Encontradas {non_finite_count} amostras não finitas (NaN/Inf).",
                        )
                    )
                else:
                    if fft_size is not None and iq_samples.size < fft_size:
                        issues.append(
                            QualityIssue(
                                "INSUFFICIENT_DATA",
                                "error",
                                f"Amostras insuficientes ({iq_samples.size}) "
                                f"para fft_size={fft_size}.",
                            )
                        )

                    # Sinal completamente nulo ou constante/degenerado
                    max_abs = float(np.max(np.abs(iq_samples)))
                    var_iq = float(np.var(iq_samples))
                    metrics["max_abs_iq"] = max_abs
                    metrics["variance_iq"] = var_iq
                    if max_abs == 0.0:
                        issues.append(
                            QualityIssue(
                                "ALL_ZERO_SIGNAL",
                                "error",
                                "Sinal I/Q integralmente nulo (potência zero).",
                            )
                        )
                    elif var_iq <= self._thresholds.degenerate_variance_eps:
                        issues.append(
                            QualityIssue(
                                "DEGENERATE_CONSTANT_SIGNAL",
                                "error",
                                "Sinal I/Q degenerado (variância efetivamente nula).",
                            )
                        )

                    # Indício de saturação/clipping digital (nunca comprovação analógica)
                    lim = self._thresholds.digital_clipping_limit
                    clipped = (np.abs(iq_samples.real) >= lim) | (np.abs(iq_samples.imag) >= lim)
                    clip_frac = float(np.mean(clipped))
                    metrics["digital_clipping_fraction"] = clip_frac
                    if clip_frac >= self._thresholds.digital_clipping_fail_fraction:
                        issues.append(
                            QualityIssue(
                                "SEVERE_DIGITAL_CLIPPING",
                                "error",
                                f"Indício severo de clipping digital ({clip_frac:.1%} das amostras "
                                "nos limites de quantização; não comprova saturação analógica).",
                            )
                        )
                    elif clip_frac >= self._thresholds.digital_clipping_warn_fraction:
                        issues.append(
                            QualityIssue(
                                "DIGITAL_CLIPPING_WARNING",
                                "warning",
                                f"Indício de clipping digital ({clip_frac:.2%} das amostras "
                                "nos limites de quantização; não comprova saturação analógica).",
                            )
                        )

                    # Componente DC no domínio do tempo
                    dc_mag = float(np.abs(np.mean(iq_samples)))
                    rms_mag = float(np.sqrt(np.mean(np.abs(iq_samples) ** 2)))
                    metrics["time_domain_dc_magnitude"] = dc_mag
                    if rms_mag > 0.0 and (dc_mag / rms_mag) >= 0.25:
                        issues.append(
                            QualityIssue(
                                "DC_COMPONENT_WARNING",
                                "warning",
                                "Componente DC elevada detectada "
                                f"(|mean(IQ)|/RMS={dc_mag / rms_mag:.2f}).",
                            )
                        )

        # 2. Descontinuidades / lacunas
        metrics["has_discontinuity"] = bool(has_discontinuity)
        if has_discontinuity:
            issues.append(
                QualityIssue(
                    "SEGMENT_DISCONTINUITY",
                    "error",
                    "Lacuna ou descontinuidade de amostragem impede integração contínua válida.",
                )
            )

        # 3. Validade de janelas FFT e referência espectral
        effective_blocks = (
            num_valid_blocks
            if num_valid_blocks is not None
            else (spectrum.num_blocks if spectrum is not None else 0)
        )
        metrics["valid_fft_blocks"] = int(effective_blocks)
        if effective_blocks < self._thresholds.min_valid_blocks:
            issues.append(
                QualityIssue(
                    "INSUFFICIENT_FFT_BLOCKS",
                    "error",
                    f"Janelas FFT válidas insuficientes ({effective_blocks} < "
                    f"{self._thresholds.min_valid_blocks}).",
                )
            )

        if spectrum is not None:
            med = spectrum.median_power_linear
            metrics["median_power_linear"] = med
            if not math.isfinite(med) or med <= 0.0:
                issues.append(
                    QualityIssue(
                        "INVALID_SPECTRAL_REFERENCE",
                        "error",
                        f"Referência espectral linear inválida (mediana={med!r}).",
                    )
                )
            if not np.all(np.isfinite(spectrum.power_linear)) or not np.all(
                np.isfinite(spectrum.power_db_relative)
            ):
                issues.append(
                    QualityIssue(
                        "NON_FINITE_SPECTRUM",
                        "error",
                        "Espectro calculado contém valores não finitos (NaN/Inf).",
                    )
                )
            elif math.isfinite(med) and med > 0.0:
                # Avalia excesso no bin DC (mais próximo de 0 Hz)
                dc_idx = int(np.argmin(np.abs(spectrum.offset_hz)))
                if math.isclose(float(spectrum.offset_hz[dc_idx]), 0.0, abs_tol=1e-9):
                    dc_ratio = float(spectrum.power_linear[dc_idx] / med)
                    metrics["spectral_dc_to_median_ratio"] = dc_ratio
                    if dc_ratio >= self._thresholds.dc_power_ratio_warn:
                        issues.append(
                            QualityIssue(
                                "SPECTRAL_DC_EXCESS",
                                "warning",
                                f"Excesso espectral no bin DC (razão={dc_ratio:.2f}x mediana).",
                            )
                        )

        # 4. Limitações explícitas de metadados disponíveis
        if center_frequency_hz is None:
            limitations.append(
                "center_frequency_hz desconhecida (null): eixo restrito a Hz relativos "
                "em banda base."
            )
        if utc_start is None:
            limitations.append("utc_start desconhecido (null): época da observação não informada.")
        if is_synthetic:
            limitations.append(
                "Dados sintéticos: não representam observação astronômica real de HI 21 cm."
            )
        limitations.append(
            "Potência não calibrada em unidades físicas (sem conversão para dBm, Kelvin ou Jansky)."
        )

        # 5. Consolidação separada de estado operacional e desfecho científico
        has_error = any(i.severity == "error" for i in issues)
        has_warning = any(i.severity == "warning" for i in issues)
        is_scientifically_valid = not has_error

        if has_error:
            op_status = OperationalStatus.FAILED
            sci_outcome = ScientificOutcome.INCONCLUSIVE
        else:
            op_status = OperationalStatus.DEGRADED if has_warning else OperationalStatus.OK
            if detection is None:
                sci_outcome = ScientificOutcome.INCONCLUSIVE
            elif detection.detected:
                sci_outcome = ScientificOutcome.CANDIDATE
            else:
                sci_outcome = ScientificOutcome.NO_CANDIDATE

        return QualityReport(
            operational_status=op_status,
            scientific_outcome=sci_outcome,
            is_scientifically_valid=is_scientifically_valid,
            issues=tuple(issues),
            metrics=metrics,
            metadata_limitations=tuple(limitations),
        )
