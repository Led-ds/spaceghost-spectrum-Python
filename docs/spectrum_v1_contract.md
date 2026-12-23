# Contrato Provisório com Java — `spectrum/v1`

> **Status:** Provisório (incremento SG-001). **Não substitui** o contrato científico `Analysis/1` previsto no Caderno Técnico.
> **Natureza:** Artefato **exclusivamente derivado**. Não contém amostras I/Q brutas e **não mistura potência relativa com dBm**.

Schema JSON formal: [schemas/spectrum.v1.schema.json](../schemas/spectrum.v1.schema.json).

## Campos, Significado, Unidades e Validações

| Campo | Tipo JSON | Unidade | Significado | Validação aplicada |
|---|---|---|---|---|
| `schema_version` | `string` | — | Versão fixa do contrato | Deve ser exatamente `"spectrum/v1"`. |
| `session_id` | `string` | — | Identificador da sessão/caso | String não vazia. |
| `source_kind` | `string` | — | Origem dos dados | `"synthetic"` (SG-001) ou `"file_iq"` (sessões SigMF CU8 importadas no SG-002). |
| `sample_rate_hz` | `number` | Hz | Taxa de amostragem do fluxo I/Q | Número finito estritamente positivo (`> 0`). |
| `fft_size` | `integer` | bins | Tamanho da FFT por bloco | Inteiro estritamente positivo (`>= 1`). |
| `offset_hz` | `number[]` | Hz | Frequências relativas ao centro após `fftshift` | Comprimento igual a `fft_size`; todos finitos; **estritamente crescente**. |
| `power_db_relative` | `number[]` | dB (rel. mediana) | Potência espectral média em dB relativos à mediana espectral linear (`10*log10(P_mean / median(P_mean))`) | Comprimento igual a `fft_size`; todos finitos. Não é `dBm`. |
| `candidate_offset_hz` | `number \| null` | Hz | Frequência relativa do candidato dominante acima do limiar experimental, ou `null` | Número finito ou `null`. |
| `center_frequency_hz` | `number \| null` | Hz | Frequência central de RF quando aplicável; `null` em simulação em banda base relativa | Número finito ou `null`. |

## Regras de Serialização

- Serialização estrita RFC 8259 com `allow_nan=False`: valores `NaN`, `Infinity` e `-Infinity` são proibidos e causam falha explícita antes da gravação.
- Nenhuma chave extra é permitida (`additionalProperties: false`).
- Amostras originais (`raw_iq_samples.npz`) e parâmetros/metadados do experimento (`experiment_metadata.json`) são preservados em arquivos separados para manter `spectrum.json` estritamente derivado.

## Integração com Entrada C++ (Herculoids-Capture — SG-002 / SG-002.2)

O adaptador `iq_input.py` consome sessões SigMF `1.2.0` `cu8` nos contratos `0.1.0-provisional` e `capture/1` (segmento único e multissegmento com `recording.sigmf-collection`), validando formato, continuidade de `session_sample_offset`, metadados e hashes `SHA-256`/`SHA-512` em streaming, e exportando o espectro derivado no mesmo contrato `spectrum/v1` com `source_kind = "file_iq"`.

## Compatibilidade com Java (`impossibles-observatory`, IO-001.C)

Validado em modo somente leitura contra `impossibles-observatory/schemas/spectrum-v1.schema.json`:
- Mesmas 9 chaves obrigatórias (`additionalProperties: false`).
- `source_kind`: `["synthetic", "file_iq"]` (idêntico).
- `len(offset_hz) == len(power_db_relative) == fft_size` (idêntico).
- `center_frequency_hz`: `null` ou número finito positivo (`> 0` no Java). Sessões em banda base relativa enviam `null`.
