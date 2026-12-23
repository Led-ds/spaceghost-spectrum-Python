# Contrato Científico `analysis/1` (Proposto — SG-004.1)

> **Status:** Proposto conforme Documento Mestre (`RA21-DM-001` §7.1/§7.3) e Caderno Técnico (`RA21-CT-002` §5.4/§6). Pendente de ratificação formal com o consumidor Java (`impossibles-observatory`). Não substitui unilateralmente `spectrum/v1`, que permanece preservado.

## Schemas JSON

- Manifesto: [schemas/analysis.v1.schema.json](../schemas/analysis.v1.schema.json) (`schema_version = "analysis/1"`)
- Qualidade: [schemas/quality.v1.schema.json](../schemas/quality.v1.schema.json) (`schema_version = "quality/1"`)
- Candidatos: [schemas/candidates.v1.schema.json](../schemas/candidates.v1.schema.json) (`schema_version = "candidates/1"`)

## Layout do Pacote Publicado

```text
<output_root>/<analysis_id>/
├── analysis-manifest.json   # Sem auto-hash; referencia SHA-256 dos 3 produtos abaixo
├── spectrum.csv             # Cabeçalho versionado (# schema=spectrum_csv/1 ...), PSD linear em normalized_iq_power_per_hz
├── quality.json             # OperationalStatus + ScientificOutcome + máscaras + alertas + motivos de inconclusão
└── candidates.json          # Lista descritiva de candidatos (sempre [] quando scientific_outcome != CANDIDATE)
```

## Exemplos

### Exemplo Válido (Resumo `analysis-manifest.json`)
- `schema_version = "analysis/1"`, `operational_status = "OK"`, `scientific_outcome = "CANDIDATE"`, `parameters.units = "normalized_iq_power_per_hz"`, `references.center_frequency_hz = null`, `references.frequency_axis_kind = "relative_baseband_hz"`, `artifacts` contendo `spectrum.csv`, `quality.json`, `candidates.json` com `sha256` (64 hex) e `byte_count > 0`.

### Exemplos Inválidos (Rejeitados pelos Validadores)
- `scientific_outcome = "INCONCLUSIVE"` com `candidates.length > 0` (rejeitado por `validate_candidates_v1_payload`).
- `is_scientifically_valid = false` com `scientific_outcome = "NO_CANDIDATE"` (rejeitado por `validate_quality_v1_payload`).
- `artifacts` contendo `path = "../escape.csv"` ou `path = "analysis-manifest.json"` (rejeitado por `validate_analysis_manifest_v1`).
- `parameters.units = "dBm"` ou presença de `NaN`/`Infinity` (rejeitado por validação e `allow_nan=False`).

## Política de Versionamento e Separação Operacional

- Mudanças aditivas retrocompatíveis preservam `analysis/1`.
- Mudanças incompatíveis (remoção/renomeação de campos, alteração de unidades ou normalização) exigem nova versão major (`analysis/2`) precedida de ADR.
- Informações exclusivamente operacionais (progresso, `run_token`, estado de cancelamento/falha, `staging_dir_name`, `parent_analysis_id` de reprocessamento e locks) residem fora do pacote `analysis/1`, em `<output_root>/.ops/{status,locks}/`, preservando o schema canônico limpo.
- **Homologação integrada (IO-006):** a cadeia offline `capture/1` → `analysis/1` → `Impossibles-Observatory` foi homologada em `impossibles-observatory/docs/homologation-IO-006.md` (2026-12-23), mantendo-se pendente a ratificação formal conjunta de `analysis/1`.
