# ADR 0008 — Contrato Científico `analysis/1`, Produtos e Publicação Atômica (SG-004.1)

- **Status:** Proposta implementada (alinhada ao Documento Mestre `RA21-DM-001` §7.1/§7.3 e Caderno Técnico `RA21-CT-002`; pendente de ratificação conjunta com o consumidor Java `impossibles-observatory`)
- **Data:** 2026-12-23

## Contexto

Os incrementos anteriores consolidaram `spectrum/v1` como contrato provisório de saída relativa (`power_db_relative`) harmonizado com o `impossibles-observatory` (IO-001.C) e validaram o motor científico (`psd_bilateral_exp/v1` + `robust_baseline_cluster/v1` + `QualityEvaluator`) no protocolo `SG-PROTO-003.2` (commit `64fe64b`, 850 realizações `VAL`, parecer `APROVADO`). O próximo passo previsto no Documento Mestre (`RA21-DM-001` §7.3) e Caderno Técnico (`RA21-CT-002` §6) é emitir pacotes científicos versionados `analysis/1` sem quebrar a compatibilidade de `spectrum/v1`.

## Decisão

1. **Coexistência sem quebra:**
   - Preservar integralmente `sg001`, `analyze-iq` e o contrato `spectrum/v1`.
   - Introduzir o fluxo explícito `analyze-scientific` + `src/spaceghost_spectrum/analysis_package.py` para gerar pacotes `analysis/1`.
2. **Estrutura do pacote `<output_root>/<analysis_id>/`:**
   - `analysis-manifest.json` (`schemas/analysis.v1.schema.json`, `schema_version="analysis/1"`): identificação, estados operacional e científico separados, proveniência completa, parâmetros DSP/detector + `config_sha256`, referências de frequência (`center_frequency_hz` preservado como `null` quando desconhecido), resumo de qualidade, artefatos com `SHA-256` e `byte_count`, e limitações científicas explícitas. **Não inclui auto-hash do próprio manifesto.**
   - `spectrum.csv`: cabeçalho versionado `# schema=spectrum_csv/1 ...`, colunas `frequency_hz,offset_hz,spectral_value,is_valid` com PSD bilateral linear em `normalized_iq_power_per_hz` (jamais misturado com `power_db_relative` ou `dBm`/`K`/`Jy`).
   - `quality.json` (`schemas/quality.v1.schema.json`, `schema_version="quality/1"`): relatório completo de qualidade, máscaras e motivos de inconclusão.
   - `candidates.json` (`schemas/candidates.v1.schema.json`, `schema_version="candidates/1"`): candidatos descritivos com centro, largura FWHM quando mensurável (ou `null` + motivo), métricas e flags; **sempre vazio (`[]`) quando `scientific_outcome != CANDIDATE`**.
3. **Publicação atômica e proteção contra colisão:**
   - Gerar todos os produtos em diretório de staging oculto no mesmo filesystem (`.tmp-analysis-<analysis_id>-<nonce>`), executar `fsync`, validar schemas e publicar via `rename` atômico.
   - Rejeitar colisões de `analysis_id` com `FileExistsError` (jamais sobrescrever análises anteriores) e limpar staging em caso de falha para impedir pacotes parciais.

## Pendências para Integração Java (`Impossibles-Observatory`)

O consumidor Java (`impossibles-observatory`) atualmente suporta apenas `spectrum/v1`. Para consumir `analysis/1` futuramente, precisará implementar:
- Leitor/validador de `analysis-manifest.json`, `quality.json`, `candidates.json` e `spectrum.csv` com verificação de `SHA-256` dos artefatos.
- Suporte visual aos 3 estados científicos (`CANDIDATE`, `NO_CANDIDATE`, `INCONCLUSIVE`) e exibição de unidades `normalized_iq_power_per_hz` sem rotular como `dBm`/`K`.
- Ratificação conjunta dos schemas `schemas/analysis.v1.schema.json`, `quality.v1.schema.json` e `candidates.v1.schema.json`.
