# ADR 0003 — Baseline DSP e Detecção do Experimento SG-001

- **Status:** Experimental (válido exclusivamente para dados sintéticos SG-001)
- **Data:** 2026-12-22

## Contexto

O incremento SG-001 exige demonstrar recuperação de sinais conhecidos em `+2.000 Hz` e `-2.000 Hz` e rejeição de controle negativo apenas com ruído, com total reprodutibilidade e rigor científico.

## Decisão

Fixar os parâmetros matemáticos e experimentais a priori:
- **Amostragem e segmentação:** `fs = 16.000 Hz`, 32 blocos consecutivos de 256 amostras sem sobreposição (`8.192` amostras totais), resolução nominal `62,5 Hz`.
- **Janela e normalização FFT:** janela Hann periódica (`scipy.signal.windows.hann(256, sym=False)`), potência por bin normalizada por `sum(w^2)` para preservar a potência média do ruído branco complexo por bin.
- **Média espectral:** média aritmética da potência **em escala linear** sobre os 32 blocos antes da conversão para dB.
- **Referência dB:** `10 * log10(P_mean / median(P_mean))` após `fftshift`.
- **Sinal e ruído sintéticos:** semente fixa `20260001`, ruído gaussiano complexo circular com potência linear `1.0`, tom complexo com amplitude `0.5` (`P_tom = 0.25`, `SNR_tempo ≈ -6,02 dB`).
- **Detector cego:** limiar experimental pré-definido de `+10,0 dB` acima da mediana espectral, sem acesso às frequências esperadas.

## Limitações Registradas

- O limiar de `+10,0 dB` é estritamente experimental para o SG-001 e não constitui detector calibrado para dados reais de SDR/radioastronomia.
- O controle negativo isolado confirma sanidade básica do caso sem sinal, mas **não comprova** a taxa estatística de falsos positivos (PFA) do detector.
- Nenhuma aprovação científica definitiva sobre método de detecção ou janela para observações reais é presumida por esta ADR.
