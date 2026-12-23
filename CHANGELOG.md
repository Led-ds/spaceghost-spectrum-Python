# Changelog — SpaceGhost-Spectrum

Todas as mudanças relevantes deste projeto são documentadas neste arquivo.

## [0.2.2] — 2026-12-23 (SG-002.2)

### Adicionado
- Suporte completo ao contrato `capture/1` do `herculoids-capture` (HC-004.A): sessões de segmento único, sessões multissegmento (`segments[]`) e coleções SigMF `1.2.0` (`recording.sigmf-collection` / `core:streams`).
- Validação de segurança de caminhos (bloqueio de caminhos absolutos, `..`, separadores e symlinks que escapem do diretório da sessão).
- Acumulador incremental `LinearPowerSpectrumAccumulator` em `dsp.py` e leitura em streaming `stream_verified_iq_to_accumulator` em `iq_input.py` com verificação simultânea de `SHA-256`/`SHA-512` por segmento e global em passada única.
- Preservação de amostras remanescentes entre segmentos contínuos, tratamento da cauda apenas ao final da sessão e opção `--chunk-bytes` em `spaceghost-spectrum analyze-iq`.
- Metadados enriquecidos em `analysis_metadata.json` com proveniência (`ingestion_modality`, `scientific_origin`), resumo de segmentos verificados e lista explícita de limitações.
- Suíte de testes do SG-002.2 (`tests/test_sg002_2_capture_v1_streaming.py`), ADR 0005 e validação com sessões reais emitidas pelo executável C++ `herculoids-capture`.
- Inicialização do repositório Git local na branch `main` com commit baseline do SG-001/SG-002.

### Preservado
- Compatibilidade total com `0.1.0-provisional`, com os 39 testes do SG-001/SG-002 e com o contrato `spectrum/v1` harmonizado com o `impossibles-observatory` (Java `IO-001.C`).

## [0.2.0] — 2026-12-22 (SG-002)

### Adicionado
- Adaptador de entrada SigMF `cu8` (`iq_input.py`) para o contrato `0.1.0-provisional` com verificação de `SHA-256`/`SHA-512` e normalização `(raw - 127.5) / 127.5`.
- Subcomando CLI `spaceghost-spectrum analyze-iq` e suporte retrocompatível a `source_kind = "file_iq"` no contrato `spectrum/v1`.
- 16 novos testes unitários e de aceite (`tests/test_iq_input.py`, `tests/test_sg002_acceptance.py`) e ADR 0004.

## [0.1.0] — 2026-12-22 (SG-001)

### Adicionado
- Estrutura hexagonal simplificada (`models.py`, `simulation.py`, `dsp.py`, `detection.py`, `orchestration.py`, `export.py`, `cli.py`).
- Experimento sintético determinístico `SG-001` (`+2.000 Hz`, `-2.000 Hz`, controle negativo), janela Hann periódica, média linear de potência antes de dB, detector cego (`+10 dB`), exportação `spectrum/v1` e gráfico PNG headless (`Agg`).
- 23 testes unitários e de aceite, schema JSON `schemas/spectrum.v1.schema.json` e ADRs 0001–0003.
