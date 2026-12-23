# ADR 0006 — Estimador Experimental de PSD Bilateral (`psd_bilateral_exp/v1`) e `QualityEvaluator`

- **Status:** Aceito como experimental no incremento SG-003.1
- **Data:** 2026-12-23

## Contexto

O Caderno Técnico (`RA21-CT-002`, v0.1.0, §5.2) propõe a estimação de PSD bilateral complexa com normalização por `Fs * sum(w^2)` e sobreposição configurável, bem como a separação explícita entre estado operacional e resultado científico (`CANDIDATE`, `NO_CANDIDATE`, `INCONCLUSIVE`) mediada por um `QualityEvaluator`. Entretanto, o contrato provisório `spectrum/v1` (harmonizado com o Java `impossibles-observatory` em IO-001.C) transporta exclusivamente potência relativa à mediana linear (`power_db_relative`) e não pode sofrer quebra unilateral.

## Decisão

1. **Coexistência versionada dos estimadores:**
   - Preservar integralmente `dsp.py` (`compute_averaged_spectrum` e `LinearPowerSpectrumAccumulator`, normalização por `sum(w^2)`, `overlap=0`, saída em dB relativos à mediana) para o contrato `spectrum/v1`, `SG-001` e `SG-002`/`SG-002.2`.
   - Introduzir `psd.py` (`psd_bilateral_exp/v1`) implementando `PSD_k[m] = |FFT(w · x_k)[m]|^2 / (Fs · sum(w^2))` com janela Hann periódica, FFT par e ímpar, sobreposição configurável (`0 <= overlap < N`) e versões integral (`compute_bilateral_psd`) e incremental (`BilateralPsdAccumulator`), validado diretamente contra `scipy.signal.welch(..., detrend=False, return_onesided=False, scaling='density')`.
   - Explicitar unidades como `normalized_iq_power_per_hz` (nunca `dBm`, `K` ou `Jy`).
2. **Avaliação de qualidade separada (`quality.py`):**
   - Implementar `QualityEvaluator` retornando `QualityReport` com `OperationalStatus` (`OK`, `DEGRADED`, `FAILED`) e `ScientificOutcome` (`CANDIDATE`, `NO_CANDIDATE`, `INCONCLUSIVE`).
   - Dados insuficientes, não finitos, nulos/degenerados, com descontinuidade, referência espectral inválida ou clipping digital severo produzem obrigatoriamente `INCONCLUSIVE` (jamais `NO_CANDIDATE`).
   - Explicitar que alertas de clipping medem apenas **indício de saturação digital** (limites de quantização), nunca comprovação de saturação analógica.
   - Manter `QualityReport` fora do schema `spectrum/v1` (em relatórios/metadados separados até a formalização de `Analysis/1`).
3. **Evolução do simulador e protocolo estatístico:**
   - Estender `simulation.py` com `generate_synthetic_scenario` (ruído plano/não plano, tons em/fora de bin, perfil largo gaussiano, interferência estreita, DC, múltiplos SNRs) mantendo `ground_truth` estritamente separado do detector.
   - Publicar a proposta de protocolo estatístico em `docs/protocols/SG-003.2_statistical_protocol.md` para aprovação antes da execução independente no SG-003.2.

## Consequências

- Zero quebra de compatibilidade com `SG-001`, `SG-002`, `SG-002.2`, `herculoids-capture` (HC-004.A) ou `impossibles-observatory` (IO-001.C).
- Base matemática, de qualidade e de simulação pronta e auditada para aprovação do protocolo `SG-003.2`.
