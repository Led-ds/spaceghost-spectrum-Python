# ADR 0004 — Adaptador de Entrada SigMF `cu8` (Herculoids-Capture `0.1.0-provisional`)

- **Status:** Aceito para o incremento SG-002 (contrato de entrada provisório)
- **Data:** 2026-12-22

## Contexto

O incremento SG-002 exige importar e processar sessões I/Q no formato `cu8` produzidas pelo `herculoids-capture` (C++), reutilizando o motor DSP (`dsp.py`) e o detector cego (`detection.py`) desenvolvidos no SG-001, sem depender de hardware.

A inspeção somente leitura de `~/Documentos/workspace/Hydra21/herculoids-capture` confirmou compatibilidade contratual total entre o produtor C++ e o consumidor Python:
- Encapsulamento SigMF `1.2.0` (`recording.sigmf-meta` + `recording.sigmf-data`) com `core:datatype = "cu8"`.
- Manifesto de sessão `manifest.json` na versão `0.1.0-provisional` (`source_kind = "file_iq"`, `status = "completed"`).
- Convenção explícita `iq_encoding`: `bytes_per_sample = 2`, `order = "interleaved_iq"`, `offset = 127.5`, `scale = 127.5`.
- Integridade criptográfica via `SHA-256` e `SHA-512` em `manifest.json` e `core:sha512` em `recording.sigmf-meta`.
- Regra de não-invenção de metadados (`utc_start`, `center_frequency_hz`, `gain_db`, `pointing` permanecem `null` no manifesto e ausentes no SigMF quando desconhecidos).

Não foi encontrada sessão já publicada em disco no repositório C++ (apenas a fixture binária `tests/fixtures/tone_pos2000hz_8ksps_cu8.iq`). Portanto, os testes do SG-002 utilizam fixtures locais independentes compatíveis com o schema C++, registrando explicitamente que a integração real com uma sessão publicada pelo binário C++ permanece pendente.

## Decisão

1. Criar o adaptador isolado `src/spaceghost_spectrum/iq_input.py`, contendo:
   - `decode_cu8_bytes`: decodificação pura `((raw - 127.5) / 127.5)` gerando vetor `complex128` somente leitura.
   - `load_herculoids_session`: validação estrita de `manifest.json`, `recording.sigmf-meta`, consistência cruzada de metadados, tamanho exato de `recording.sigmf-data` e verificação de hashes `SHA-256` e `SHA-512`.
2. Reutilizar integralmente `compute_averaged_spectrum` (`dsp.py`) e `detect_spectral_candidate` (`detection.py`) via `orchestration.analyze_iq_session`, descartando explicitamente eventual cauda menor que `fft_size` sem alterar as amostras originais preservadas.
3. Estender `spectrum/v1` de forma retrocompatível apenas adicionando `"file_iq"` ao enum `source_kind` (`["synthetic", "file_iq"]`), preservando todas as chaves, unidades relativas à mediana e compatibilidade total com os resultados sintéticos do SG-001.
4. Disponibilizar o subcomando CLI `spaceghost-spectrum analyze-iq`.

## Consequências

- A fronteira C++ -> Python valida integridade bit a bit e rejeita sessões incompletas, truncadas, corrompidas ou com metadados inconsistentes.
- Nenhuma unidade física calibrada (ex.: `dBm`, Kelvin) é misturada com `power_db_relative`.
- Quando o Caderno Técnico / `Analysis/1` for formalizado e sessões reais do `herculoids-capture` forem publicadas, o teste de integração ponta a ponta poderá ser ativado sem alterar o núcleo DSP.
