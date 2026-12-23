# Backlog e Decisões Científicas Pendentes — SpaceGhost-Spectrum

> Nota de governança: o Caderno Técnico (`RA21-CT-002`, v0.1.0) encontra-se em `docs/SpaceGhost-Spectrum_Caderno_Tecnico_v0.1.0.md`. Nenhum item listado em "Decisões Científicas Pendentes" possui aprovação assumida neste incremento.

## Incrementos

1. **SG-001 — Baseline Sintético e Núcleo DSP** *(Concluído)*
2. **SG-002 — Adaptador SigMF `cu8` (`0.1.0-provisional`) e CLI `analyze-iq`** *(Concluído)*
3. **SG-002.2 — Suporte `capture/1`, Multissegmento, Coleção SigMF e Streaming** *(Concluído)*
   - Leitura e validação de `capture/1` (segmento único e multissegmento), `segments[]`, `recording.sigmf-collection` (`core:streams`) e segurança de caminhos.
   - Verificação incremental de `SHA-256`/`SHA-512` por segmento e global em passada única, com acumulação espectral em streaming (`O(chunk_bytes + fft_size)` em RAM).
   - Validado com sessões reais produzidas pelo binário C++ `herculoids-capture` (HC-004.A) e contra o schema `spectrum-v1.schema.json` do `impossibles-observatory` (IO-001.C).
4. **SG-003 — Qualidade, Caracterização Estatística do Detector e Controles Avançados** *(Pendente)*
   - `QualityEvaluator`, política de DC/saturação/máscaras, perfil largo sintético (`SG-T04`), protocolo multi-seed PFA/ROC (`SG-T05`), estado `INCONCLUSIVO`, overlap/Welch configurável.
5. **SG-004 — Alinhamento ao Contrato Científico `Analysis/1`** *(Pendente)*
   - Evoluir do contrato provisório `spectrum/v1` para `Analysis/1` com `spectrum.csv`, `quality.json`, `candidates.json`, hashes dos produtos gerados e cancelamento limpo (`SG-RF-06`, `SG-RF-08`).
6. **SG-005 — Integrações Ponta a Ponta e Mitigações para Dados Reais de SDR** *(Pendente)*
   - Integração contínua com `herculoids-capture` e `impossibles-observatory`, mitigação de RFI e calibração radiométrica (fora do escopo sintético).

## Decisões Científicas Pendentes (Sem Aprovação Assumida)

- Definição oficial do contrato científico `Analysis/1`.
- Critério estatístico definitivo de detecção e taxa máxima aceitável de falsos positivos.
- Política de sobreposição de janelas (ex.: método de Welch com overlap) versus blocos disjuntos em observações longas.
- Convenção de calibração de potência (temperatura de antena / Kelvin vs. dB relativo vs. dBm) em capturas reais de HI 21 cm.
