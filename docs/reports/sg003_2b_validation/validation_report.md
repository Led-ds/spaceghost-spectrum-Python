# Relatório de Validação Estatística Independente — SG-003.2.B

- **Parecer final (`robust_baseline_cluster/v1`):** **APROVADO**
- **Parecer comparativo (legado `+10 dB`):** REPROVADO
- **Commit congelado:** `64fe64b58d94bff421d3c6c4fec8adb6054f4f8a`
- **SHA-256 do protocolo:** `43637c0ebc64ebf89a09e7bd5eb2f774e1646b4d9d05d63c4eff44b7d9f1aa02`
- **Total de realizações VAL:** `850` (sementes `40_000_000..40_050_039`, sem sobreposição)
- **ROC AUC (`G1+G2` vs `G3+G4`, pontuação contínua):** Legado=`0.9840` | Experimental=`0.9997`

> **Aviso:** artefatos experimentais sobre dados sintéticos; não representam contrato `Analysis/1` nem detecção real de H I 21 cm.

## Matriz de Critérios Obrigatórios (`robust_baseline_cluster/v1`)

| Grupo | Critério | Observado | Status |
|---|---|---|---|
| VAL-G1 | 0 FP em 300 válidas; U95 unilateral Clopper-Pearson <= 1,0% | FP=0/300 (inc=0, U95=0.9936%) | **PASS** |
| VAL-G2 | FP <= 2 em 100 análises válidas | FP=0/100 (inc=0, FPR=0.00%, IC95=[0.00%, 3.62%]) | **PASS** |
| VAL-G3 | TP >= 114 nos 120 casos com SNR >= -9 dB | TP=120/120 (válidas=120, TPR=100.00%) | **PASS** |
| VAL-G4 | TP >= 108 nos 120 casos com peak_excess_ratio >= 2,5 | TP=120/120 (válidas=120, TPR=100.00%) | **PASS** |
| VAL-G5 | 0 FP em 50 análises válidas | FP=0/50 (inc=0) | **PASS** |
| VAL-G6 | 40/40 resultados INCONCLUSIVE | INCONCLUSIVE=40/40 | **PASS** |

## Resumo Comparativo por Grupo (Legado vs. Experimental)

| Grupo | N | Legado (Válidas / FP ou TP / Inc / Extra) | Experimental (Válidas / FP ou TP / Inc / Extra) |
|---|---|---|---|
| VAL-G1 | 300 | val=300, FP=0 (FPR=0.00%), inc=0, extra=0 | val=300, FP=0 (FPR=0.00%), inc=0, extra=0 |
| VAL-G2 | 100 | val=100, FP=0 (FPR=0.00%), inc=0, extra=0 | val=100, FP=0 (FPR=0.00%), inc=0, extra=0 |
| VAL-G3 | 180 | val=180, TP=160 (TPR=88.89%), inc=0, extra=0 | val=180, TP=180 (TPR=100.00%), inc=0, extra=0 |
| VAL-G4 | 180 | val=180, TP=0 (TPR=0.00%), inc=0, extra=0 | val=180, TP=178 (TPR=98.89%), inc=0, extra=1 |
| VAL-G5 | 50 | val=50, FP=50 (FPR=100.00%), inc=0, extra=50 | val=50, FP=0 (FPR=0.00%), inc=0, extra=0 |
| VAL-G6 | 40 | inc=40/40 | inc=40/40 |
