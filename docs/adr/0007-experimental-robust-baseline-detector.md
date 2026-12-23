# ADR 0007 — Detector Experimental `robust_baseline_cluster/v1` e Isolamento DEV/VAL

- **Status:** Experimental (candidato congelado para revisão antes do SG-003.2.B)
- **Data:** 2026-12-23

## Contexto

O detector legado `+10 dB` acima da mediana linear (`detection.py`) valida o baseline sintético do SG-001/SG-002, porém não corrige inclinação espectral de baseline, não detecta perfis largos de excesso moderado (`peak_excess_ratio = 1.5..4.0`), sofre falso positivo sistemático na presença de componente DC não mascarada e retorna apenas um único pico sem agrupamento ou largura.

## Decisão

1. Preservar integralmente o detector legado (`detection.py`) e o contrato provisório `spectrum/v1`.
2. Introduzir o detector experimental versionado `robust_baseline_cluster/v1` em `src/spaceghost_spectrum/experimental_detection.py`:
   - Máscara de faixa de busca (`[-6.000, +6.000] Hz`), máscara DC (`±62,5 Hz`) e intervalos mascarados opcionais.
   - Baseline linear robusto em escala dB via regressão iterativa com sigma-clipping por MAD (`clip_sigma=2.5`, `iterations=3`), corrigindo inclinações de banda sem absorver perfis largos.
   - Agrupamento determinístico de bins contíguos acima de `cluster_join_z = 2.0`, avaliando simultaneamente feições estreitas (`peak_z >= 5.5`) e largas (`num_bins >= 3` e `Z_int = sum(z)/sqrt(k) >= 7.0`).
   - Estimativa de centro ponderada por excesso linear e largura FWHM equivalente pelo segundo momento (retornando `None` com motivo explícito para clusters de 1 bin).
   - Integração obrigatória com `QualityEvaluator` antes da decisão científica (`INCONCLUSIVE` em dados comprometidos).
3. Introduzir `src/spaceghost_spectrum/evaluation.py` com guarda explícita `validate_dev_seed` bloqueando uso de sementes `VAL` (`40_000_000..40_099_999`) durante desenvolvimento, cálculo de métricas por espectro completo, Clopper–Pearson (95%) e curva ROC.

## Consequências

- Nos experimentos DEV (`SG-003.2.A`), o detector candidato elevou a recuperação de perfis largos (`FWHM=500 Hz`) de `0%` (legado) para `100%`, eliminou falsos positivos em DC isolada (`100%` -> `0%`) e manteve `0/200` falsos positivos em ruído plano e `0/100` em ruído inclinado `±6 dB`.
- A validação estatística independente (`SG-003.2.B`) permanece bloqueada até aprovação formal do protocolo `SG-PROTO-003.2`.
