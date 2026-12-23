# SpaceGhost-Spectrum
## Caderno Técnico — Processamento e análise espectral

| Controle | Informação |
|---|---|
| ID | RA21-CT-002 |
| Versão | 0.1.0 |
| Data | 22/12/2026 |
| Estado | Proposta para revisão |
| Linguagem | Python |
| Documento superior | RA21-DM-001, v0.1.0 |
| Marco | M1/M3; validação física posterior |

## 1. Missão e delimitação

Construir pipeline científico reprodutível para gerar sinais I/Q de teste, obter espectros de amostras complexas, identificar feições conforme critérios explícitos e registrar qualidade e limites. A referência de repouso é 1.420.405.800 Hz; a observada pode diferir. O módulo não controla dispositivo, não é painel desktop e não declara detecção de H I apenas com um pico.

### Objetivos específicos

| ID | Objetivo | Evidência |
|---|---|---|
| SG-OBJ-01 | Desenvolver e compreender DSP antes de comprar hardware. | Fixtures, espectros, experimentos e documentação de métodos. |
| SG-OBJ-02 | Recuperar uma feição inserida com frequência conhecida. | Controle positivo avaliado segundo tolerância pré-definida. |
| SG-OBJ-03 | Não detectar linha inventada no controle mínimo sem pico. | Controle negativo independente e relatório de falsos positivos em múltiplas sementes. |
| SG-OBJ-04 | Preservar proveniência e parâmetros. | Analysis/1 e produtos associados a hashes. |
| SG-OBJ-05 | Preparar leitura de dados reais sem mudar o núcleo de DSP. | Interface de input e validação do contrato Capture. |

## 2. Tecnologias propostas

- Python 3, ambiente virtual por projeto, pyproject.toml, dependências travadas após teste de compatibilidade.
- NumPy para arrays complexos e operações numéricas; SciPy para rotinas FFT/PSD e janelas quando necessário; Matplotlib para diagnóstico exportável.
- pytest e testes parametrizados; Ruff para lint/format, verificação de tipos conforme viabilidade.
- JSON Schema, hash SHA-256, CSV numérico como interface inicial. Produtos extensos poderão passar a formatos binários estruturados após ADR (sem alterar sem versionar).
- Astropy e ferramentas de coordenadas/unidades são candidatas para fase de correções astronômicas, não requisito agora.
- Preferir funções numéricas claras e teste com fórmula analítica a notebooks como única implementação. Notebooks servem ao estudo/experimento, não substituem pipeline versionado e automatizado.

## 3. Arquitetura lógica

```mermaid
flowchart LR
  G[Gerador sintético] --> IQ[Fixture I/Q]
  IQ --> R[Reader / validação]
  C[Manifesto Capture] --> R
  R --> P[Pré-processamento]
  P --> FFT[FFT/PSD por janela]
  FFT --> A[Média e eixo]
  A --> Q[Qualidade e máscaras]
  Q --> D[Detector determinístico]
  A --> W[Writer de produtos]
  D --> W
  Q --> W
  W --> M[Manifesto de análise]
```

Componentes isolados e testáveis:

| Componente | Responsabilidade |
|---|---|
| SyntheticGenerator | Perfil, ruído complexo, seed e parâmetros; saída I/Q e ground truth separado. |
| CaptureReader | Ler manifesto, validar versão/hash/contagens; decodificar CU8/CF32_LE em blocos. |
| SpectralConfig | FFT, janela, overlap, normalização, faixa e critérios de qualidade/detecção. |
| Preprocessor | Aplicar política explicitada para DC, saturação e descarte/mascara de dados. |
| SpectralEstimator | Janela, FFT, potência/PSD e eixos; sem acesso a verdade de referência. |
| SpectrumAccumulator | Agregar potência em escala linear, controlar amostras descartadas e contagem. |
| QualityEvaluator | Integridade, quantidade de segmentos, limitações, possíveis artefatos e alertas. |
| LineCandidateDetector | Regra determinística documentada para candidatos; resultado inconclusivo quando insuficiente. |
| AnalysisRunner | Orquestrar execução, IDs, logs, estado e cancelamento. |
| ResultWriter | Gerar produtos, hashes e analysis/1, preservar execuções anteriores. |

## 4. Estrutura de repositório proposta

```text
SpaceGhost-Spectrum/
  pyproject.toml
  src/spaceghost/
    domain/
    synthesis/
    io/
    spectral/
    quality/
    detection/
    application/
    cli/
  tests/
    unit/
    contract/
    integration/
    scientific/
    fixtures/
  experiments/
  docs/
    methods/
    protocols/
    adr/
  README.md
  AGENTS.md
  CHANGELOG.md
```

Experimentos versionam scripts, configurações e resultados pequenos. Dados brutos volumosos fora do Git. Teste científico mantém conjuntos de desenvolvimento e avaliação independentes.

## 5. Método inicial proposto (a ratificar)

### 5.1 Gerador e controles

- Ruído complexo com distribuição e potência explicitadas; seed, duração, frequência central e taxa registradas.
- Controle de frequência: tom de deslocamento conhecido, positivo e negativo, incluindo casos entre bins. Serve para verificar eixo e efeito de janela, não simular integralmente H I.
- Controle radiométrico sintético: ruído mais perfil de excesso de potência distribuído por faixa, por geração espectral controlada; forma, centro, largura definida, amplitude, SNR e seed registrados. O estimador não recebe esses valores como verdade para ajustar saída.
- Controles negativos: somente ruído; casos com pico fora da faixa; casos de interferência compatível em frequência mas ambígua na origem.
- Ground truth fica em arquivo de teste separado, lido apenas pelo avaliador. Registrar se a fixture foi criada diretamente ou ingerida pelo Capture.

### 5.2 Pipeline numérico

1. Validar contrato, contagens, tamanhos, hash e metadados mínimos. Rejeitar sinal truncado, formato inválido ou pacote com estado não permitido.
2. Converter bytes para amostras complexas segundo convenção do Mestre. CU8 proposto: (x−127,5)/127,5 para cada componente; CF32_LE complexo intercalado. Não substituir NaN/Inf por zero silenciosamente.
3. Definir comprimento N da FFT, janela (Hann como candidata), overlap O, passo N−O; validar 0 ≤ O < N e tratar bloco final insuficiente explicitamente.
4. Aplicar política de DC (nenhuma por padrão experimental ou remoção mediante configuração); registrar efeito e região mascarada quando pertinente.
5. Estimar PSD bilateral complexa por segmento. Candidata: para FFT sem normalização direta, P[k] = |FFT(w·x)[k]|² / (fs · Σw[n]²). A definição de unidade relativa inclui amplitude I/Q em unidades digitais normalizadas e Hz. Não aplicar fator de espectro unilateral a I/Q complexo.
6. Reordenar bins (fftshift) e construir eixo f[k] = f_c + frequência de banda-base. Espaçamento nominal fs/N. Testar offsets positivos/negativos, FFT par e ímpar, DC e bordas.
7. Agregar periodogramas válidos por média aritmética linear (candidata Welch); somente depois converter para escala logarítmica, com referência positiva explícita e tratamento de zeros/máscaras. Registrar segmentos efetivos, overlap e estimador: janelas sobrepostas não são observações estatisticamente independentes por simples contagem.
8. Avaliar baseline e qualidade antes de detectar candidatos. Não aplicar ajuste que possa apagar perfil largo sem teste de preservação. Proposta inicial: ruído/baseline robusto em regiões de referência explicitadas, evitando região de busca e artefatos conhecidos.
9. Encontrar candidato conforme faixa, métrica de destaque, largura/continuidade, limiares e máscara congelados previamente. Se critérios ou dados forem insuficientes, retornar INCONCLUSIVO.
10. Exportar espectro, candidatos, qualidade, manifesto, logs e diagnóstico opcional. Não declarar unidade física calibrada.

### 5.3 Política de referência e resultado

Registrar frequência de repouso, observada, referência de frequência do eixo e correção aplicada (NONE no MVP). Não deduzir velocidade radial sem escolher e documentar convenção, referencial e método. Para dados sintéticos, marcação clara: não é observação do céu. Uma feição deslocada, larga ou estreita tem descrição algorítmica, não classificação de natureza sem evidência.

### 5.4 Produto candidato

Campos propostos: candidate_id, center_frequency_hz, center_estimator, width_hz (nullable), width_definition, detection_metric, metric_unit, baseline_method, threshold, search_region_hz, reasons, flags. Se intensidade, largura ou incerteza não puderem ser estimadas, manter null e motivo; não preencher valores fictícios.

## 6. Casos de uso e requisitos

| ID | Caso | Critério de aceite |
|---|---|---|
| SG-RF-01 | Gerar fixture | Mesmo seed/configuração/versão gera saída equivalente conforme ambiente/tolerância; verdade separada. |
| SG-RF-02 | Validar pacote | Erros de schema/hash/contagem impedem processamento; metadados ausentes não presumidos. |
| SG-RF-03 | Estimar PSD | Espectro bilateral/eixo e escala consistentes em teste analítico; configuração registrada. |
| SG-RF-04 | Agregar e avaliar qualidade | Contagens, segmentos excluídos, máscaras e avisos explícitos. |
| SG-RF-05 | Detectar candidato | Centro dentro da tolerância no controle positivo, nenhum no controle mínimo negativo, sem ajuste retroativo. |
| SG-RF-06 | Gerar pacote de resultados | Analysis/1, spectrum.csv, quality.json e candidates.json válidos, hashes e versões. |
| SG-RF-07 | Reprocessar | Nova execução com entrada preservada, resultado numericamente equivalente conforme tolerância. |
| SG-RF-08 | Cancelar/falhar | Estado terminal, código específico e pacote não publicado como concluído. |
| SG-RF-09 | Importar dados físicos públicos (futuro) | Origem, referência, permissão/licença e dados disponíveis documentados. |

## 7. Plano de verificação

| Teste | Cenário | Aceite |
|---|---|---|
| SG-T01 | Tom em bin positivo/negativo | Centro correto dentro da tolerância predefinida (proposta ≤ 1 bin em caso resolvível). |
| SG-T02 | Tom entre bins e janela | Efeito de leakage e resolução observado/documentado; centro segundo estimador definido. |
| SG-T03 | Ruído somente | Nenhum candidato na fixture mínima congelada; média/normalização verificadas. |
| SG-T04 | Perfil largo conhecido | Centro/largura dentro de tolerância definida antes do teste, considerando resolução e SNR. |
| SG-T05 | Múltiplas seeds positivas/negativas | Taxa observada de detecção/falso positivo reportada com N, condições e limiar; metas aguardam aprovação. |
| SG-T06 | Interferência dentro/fora da faixa, DC e saturação | Máscaras/avisos/inconclusão segundo política; nenhum rótulo “H I confirmado”. |
| SG-T07 | CF32_LE e CU8 equivalentes em precisão esperada | Convenção do eixo e quantização verificadas; tolerância descrita. |
| SG-T08 | Hash divergente, dados insuficientes, NaN/Inf | Rejeição ou ressalva explicitada conforme política; sem valores silenciosamente alterados. |
| SG-T09 | Reprocessamento e alteração de FFT | Análise nova e configuração rastreável; dados brutos imutáveis. |
| SG-T10 | Arquivo longo | Processamento incremental; medidas de memória/tempo, sem pressupor desempenho. |
| SG-T11 | Contratos de saída consumidos pelo Java | CSV/JSON, unidades, máscaras e origem preservados. |

### Protocolo de avaliação

Antes do aceite: fixar seeds independentes, conjuntos, critérios de qualidade, faixa, normalização, tolerância do centro e largura, SNR, limiar, métrica e número de realizações. Congelar configuração e registrar hash. Executar avaliador separado; guardar todas as falhas, não somente sucessos. Alterações após rodada geram novo protocolo/rodada. M1 valida o software, não uma emissão física.

## 8. Backlog e Definition of Done

| Item | Entrega | Dependência |
|---|---|---|
| SG-001 | Gerador, controle positivo e negativo | M0 |
| SG-002 | Reader + FFT/PSD/média e unidades | SG-001 / RA21-002 |
| SG-003 | Qualidade, detector e protocolo de avaliação | SG-002 |
| SG-004 | Manifestos, hashes, saída e cancelamento | SG-002/003 |
| SG-005 | Integrações Capture/Observatory | HC-004 / IO-002 |
| SG-F01 | Calibração/ref. Doppler e método físico | Aprovação de fase futura |

Done em M1: fixtures determinísticas, critérios de avaliação congelados, teste positivo/negativo e documentação da normalização, sem hardware. Done em M3: saída versionada, controles independentes, integridade, reprocessamento, contrato consumível e relatório de resultados/limitações. ADRs pendentes: normalização, janela/overlap, método de baseline, detector, máscaras, tolerâncias e limites.

**Importante:** nenhum algoritmo implementado neste caderno; os métodos são propostas, que deverão ser confrontadas com os testes e futura revisão especializada.
