# Backlog e Decisões Científicas Pendentes — SpaceGhost-Spectrum

> Nota de governança: nenhum item listado como "Decisão Científica Pendente" possui aprovação assumida neste incremento. Os documentos Mestre / Caderno Técnico v0.1.0 não estavam presentes localmente no diretório do projeto durante o SG-001.

## Incrementos Planejados

1. **SG-002 — Adaptador de Entrada SigMF `cu8`** *(Concluído com fixtures locais independentes; integração real com sessão publicada pelo binário C++ pendente)*
   - Leitura e validação de sessões SigMF `1.2.0` (`recording.sigmf-meta` + `recording.sigmf-data` `cu8`) + `manifest.json` (`0.1.0-provisional`).
   - Verificação de hashes `SHA-256`/`SHA-512` e conversão documentada `(raw - 127.5) / 127.5` com testes determinísticos.
2. **SG-003 — Caracterização Estatística do Detector**
   - Avaliar taxa empírica de falsos positivos (PFA) e curva ROC sob múltiplas sementes e diferentes números de blocos/tamanhos de FFT.
   - Definir critérios estatísticos formais (ex.: estimativa robusta de piso de ruído / CFAR) em substituição ao limiar experimental fixo de `+10 dB`.
3. **SG-004 — Alinhamento ao Contrato Científico `Analysis/1`**
   - Incorporar os documentos Mestre / Caderno Técnico v0.1.0 quando disponibilizados no repositório.
   - Evoluir do contrato provisório `spectrum/v1` para `Analysis/1` com metadados completos de proveniência, incerteza e unidades calibradas quando aplicável.
4. **SG-005 — Correções e Mitigações para Dados Reais de SDR**
   - Tratamento de pico DC, remoção de baseline instrumental, mitigação de RFI e integração com calibração radiométrica (fora do escopo sintético).

## Decisões Científicas Pendentes (Sem Aprovação Assumida)

- Definição oficial do contrato científico `Analysis/1`.
- Critério estatístico definitivo de detecção e taxa máxima aceitável de falsos positivos.
- Política de sobreposição de janelas (ex.: método de Welch com overlap) versus blocos disjuntos em observações longas.
- Convenção de calibração de potência (temperatura de antena / Kelvin vs. dB relativo vs. dBm) em capturas reais de HI 21 cm.
