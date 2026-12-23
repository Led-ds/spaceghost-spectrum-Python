# ADR 0005 — Suporte a `capture/1`, Multissegmento, Coleções SigMF e Processamento Incremental

- **Status:** Aceito para o incremento SG-002.2
- **Data:** 2026-12-23

## Contexto

Com a conclusão do **HC-004.A** no `herculoids-capture` (50/50 testes aprovados), o produtor C++ passou a emitir sessões no contrato `capture/1` como padrão (com suporte a segmento único, múltiplos segmentos `segment_XXXX` e coleção SigMF `1.2.0` em `recording.sigmf-collection`), mantendo `0.1.0-provisional` apenas como opt-in. Além disso, o carregamento integral de `recording.sigmf-data` em RAM adotado no SG-002 tornava o consumo de memória proporcional ao volume bruto da gravação.

Referências contratuais utilizadas (somente leitura em `herculoids-capture`, HC-004.A):
- `schemas/manifest.capture-v1.schema.json` (`capture/1`)
- `schemas/manifest.v0.1.0-provisional.schema.json` (`0.1.0-provisional`)
- `docs/INTEROPERABILITY_HC004.md`
- `docs/examples/manifest.capture-v1.single-segment.json`
- `docs/examples/manifest.capture-v1.multi-segment.json`
- `docs/examples/recording.capture-v1.sigmf-collection`
- `tests/fixtures/tone_pos2000hz_8ksps_cu8.iq` e `tone_neg2000hz_8ksps_cu8.iq`

Referência de saída Java (somente leitura em `impossibles-observatory`, IO-001.C):
- `schemas/spectrum-v1.schema.json` e `docs/adr/ADR-0004-harmonizacao-contrato-spectrum-v1.md`

## Decisão

1. **Normalização interna de entrada (`IqSessionDescriptor` + `IqSegmentDescriptor`):**
   - `inspect_iq_session` detecta explicitamente `contract_version` (`"0.1.0-provisional"` ou `"capture/1"`) sem carregar os arquivos binários em memória.
   - Em `capture/1`, valida `segments[]` (índices sequenciais, `session_sample_offset` contíguo sem lacunas, contagens, nomes/arquivos sem duplicatas), `.sigmf-meta` por segmento (SigMF `1.2.0`, `core:sha512`, `core:datetime` exclusivo do segmento 0) e `recording.sigmf-collection` (`core:streams[].name` e `core:streams[].hash == sha512(meta_bytes)`).
   - Valida segurança de caminhos relativos, rejeitando caminhos absolutos, `..`, separadores `/` ou `\`, symlinks e qualquer escape do diretório autorizado da sessão.
2. **Processamento incremental e verificação de integridade em passada única:**
   - Adicionar `LinearPowerSpectrumAccumulator` em `dsp.py` preservando exatamente a janela Hann periódica (`sym=False`), normalização por `sum(w^2)` e média em potência linear antes de dB.
   - `stream_verified_iq_to_accumulator` lê cada segmento em chunks alinhados (`chunk_bytes`, padrão 64 KiB), atualiza `SHA-256` e `SHA-512` (por segmento e global) sobre os **mesmos bytes** enviados ao DSP, preserva um buffer residual `< fft_size` entre chunks e segmentos contínuos, e descarta a cauda incompleta apenas ao final da sessão.
   - Qualquer falha de tamanho ou hash em qualquer segmento aborta com `ValueError` antes da finalização e antes da criação de qualquer produto de saída.
3. **Preservação retroativa e compatibilidade Java:**
   - Manter `load_herculoids_session` (interface legada SG-002), `compute_averaged_spectrum` (referência integral), `sg001` e o contrato `spectrum/v1` (`source_kind` em `["synthetic", "file_iq"]`) integralmente compatíveis com o schema Java `spectrum-v1.schema.json`.
   - Registrar proveniência detalhada (`ingestion_modality`, `scientific_origin`), segmentos verificados, contagens e limitações em `analysis_metadata.json`.

## Consequências

- Interoperabilidade plena com sessões reais `capture/1` (single e multissegmento) produzidas pelo executável `herculoids-capture`.
- Memória de heap constante em relação ao tamanho do arquivo (`~2,1 MiB` de pico `tracemalloc` tanto para `2 MiB` quanto para `16 MiB` de dados CU8 com `chunk_bytes=65536`).
- Não introduz `CF32_LE`, `overlap/Welch`, `PSD/Hz` ou `Analysis/1`, que permanecem nos incrementos posteriores do backlog.
