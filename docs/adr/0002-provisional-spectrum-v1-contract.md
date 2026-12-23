# ADR 0002 — Contrato Provisório de Saída `spectrum/v1`

- **Status:** Provisório (incremento SG-001; não substitui `Analysis/1`)
- **Data:** 2026-12-22

## Contexto

É necessário disponibilizar desde o primeiro incremento um formato JSON bem definido, validado e livre de valores não finitos para integração inicial com o consumidor Java do ecossistema Hydra21, mesmo antes da disponibilização local do Caderno Técnico v0.1.0 com o contrato científico completo `Analysis/1`.

## Decisão

Definir `spectrum/v1` (documentado em `docs/spectrum_v1_contract.md` e formalizado em `schemas/spectrum.v1.schema.json`) com:
- `schema_version = "spectrum/v1"` e `source_kind = "synthetic"`.
- Eixo `offset_hz` estritamente crescente e `power_db_relative` de igual dimensão (`fft_size`), ambos validados como finitos e serializados com `allow_nan=False`.
- Separação estrita entre artefato derivado (`spectrum.json`) e dados/parâmetros brutos preservados (`raw_iq_samples.npz`, `experiment_metadata.json`).
- Proibição explícita de misturar potência relativa com `dBm`.

## Consequências

- Permite validação imediata da fronteira Python → Java com segurança de tipos, dimensões e unidades.
- Deixa explícito que a migração para `Analysis/1` permanece pendente de definição formal no Caderno Técnico.
