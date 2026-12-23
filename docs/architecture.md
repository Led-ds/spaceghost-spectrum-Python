# Arquitetura Resumida — SpaceGhost-Spectrum

O **SpaceGhost-Spectrum** adota uma **arquitetura hexagonal simplificada** com **núcleo matemático funcional**, mantendo acoplamento mínimo entre o processamento científico e os mecanismos de entrada/saída.

## Camadas e Módulos

```text
CLI (cli.py: sg001 | analyze-iq)
   │
   ▼
Orquestração / Casos de Uso (orchestration.py)
   │
   ├──► Simulação I/Q (simulation.py)    ──► Modelos Imutáveis (models.py)
   ├──► Adaptador I/Q CU8 (iq_input.py)  ──► Modelos Imutáveis (models.py)
   ├──► Núcleo DSP Funcional (dsp.py)    ──► Modelos Imutáveis (models.py)
   └──► Detector Cego (detection.py)     ──► Modelos Imutáveis (models.py)
   │
   ▼
Adaptadores de Saída (export.py)
   ├── spectrum.json (contrato provisório spectrum/v1, exclusivamente derivado)
   ├── raw_iq_samples.npz / experiment_metadata.json / analysis_metadata.json
   └── PNG comparativo / individual (renderização headless via Matplotlib Agg)
```

### Responsabilidades

- `models.py`: estruturas imutáveis (`@dataclass(frozen=True)`) que representam parâmetros, amostras preservadas, espectro calculado e resultado de detecção.
- `simulation.py`: gerador determinístico de amostras I/Q sintéticas (ruído gaussiano complexo circular + tom complexo opcional) com marcação somente leitura do array gerado.
- `dsp.py`: núcleo matemático puro (método relativo legado para `spectrum/v1`) — `compute_averaged_spectrum` (referência integral) e `LinearPowerSpectrumAccumulator` (streaming), preservando janela Hann periódica (`sym=False`), FFT complexa, normalização por $\sum w[n]^2$, média linear entre blocos, `fftshift` e dB relativos à mediana.
- `psd.py`: estimador experimental de PSD bilateral (`psd_bilateral_exp/v1`) — `compute_bilateral_psd` e `BilateralPsdAccumulator`, com normalização $|\mathrm{FFT}(w \cdot x)|^2 / (f_s \sum w^2)$, FFT par/ímpar, sobreposição configurável e unidades digitais normalizadas por Hz (`normalized_iq_power_per_hz`), coexistindo sem substituir o método relativo do `spectrum/v1`.
- `quality.py`: `QualityEvaluator` — separa estado operacional (`OK`, `DEGRADED`, `FAILED`) de resultado científico (`CANDIDATE`, `NO_CANDIDATE`, `INCONCLUSIVE`), avaliando finitude, suficiência de dados, referência espectral, sinais degenerados, indícios de clipping digital, DC, descontinuidades e limitações de metadados.
- `iq_input.py`: adaptador de entrada isolado para contratos `0.1.0-provisional` e `capture/1` (segmento único e multissegmento + `recording.sigmf-collection`), com validação de segurança de caminhos e leitura incremental em passada única com verificação `SHA-256`/`SHA-512` por segmento e global.
- `detection.py`: detector cego legado (`+10 dB` acima da mediana) preservado para o contrato `spectrum/v1`.
- `experimental_detection.py`: detector experimental versionado (`robust_baseline_cluster/v1`) com máscara de faixa/DC, baseline linear robusto iterativo (MAD), agrupamento de bins adjacentes para candidatos estreitos e largos, estimativa de centro/largura e integração obrigatória com `QualityEvaluator`.
- `evaluation.py`: avaliador estatístico separado do detector (guarda de sementes `DEV`/`VAL`, associação candidato↔verdade, métricas por espectro completo, Clopper–Pearson 95% e curva ROC).
- `orchestration.py`: composição explícita do experimento `SG-001` (3 casos) preservando todas as entradas e derivados.
- `export.py`: validação estrita e serialização JSON `spectrum/v1` sem `NaN`/`Infinity` (`allow_nan=False`), preservação de amostras brutas em `.npz` e geração de gráfico comparativo PNG sem exigir servidor gráfico.
- `lifecycle.py`: máquina de estados operacional (`LifecycleTracker` em `.ops/status/` com `fsync` de arquivo e diretório e registro de `staging_dir_name`), cancelamento cooperativo (`CancellationToken` + `SIGINT`/`SIGTERM`), exclusão mútua entre processos (`AnalysisLock` via `fcntl.flock`), recuperação conservadora de staging abandonado (`recover_abandoned_staging`) e reconciliação conservadora idempotente (`reconcile_abandoned_analyses`).
- `analysis_package.py`: geração, validação integral de pacotes publicados (`validate_published_analysis_package`) e publicação atômica (staging no mesmo filesystem + `fsync` de arquivos/diretórios + `rename`) do pacote científico `analysis/1`, com proteção contra sobrescrita e reconciliação pós-publicação.
- `schema_resources.py`: acesso somente leitura aos 4 JSON Schemas canônicos distribuídos com o pacote via `importlib.resources` (com fallback para `schemas/` em instalações editáveis).
- `cli.py`: adaptador de linha de comando (`sg001`, `analyze-iq`, `analyze-scientific` com `--reprocess-of` e códigos de saída `0/2/3/4/5`, `recover-staging`, `reconcile` e `--version`).

## Integrações Futuras (Fora do Escopo SG-001)

- **Entrada C++ (futura):** arquivos **SigMF `cu8`** (amostras I/Q intercaladas em inteiros sem sinal de 8 bits), a ser adicionada como novo adaptador de entrada sem alterar `dsp.py` ou `detection.py`.
- **Saída Java:** consome inicialmente o contrato provisório `spectrum/v1`, com migração futura planejada para o contrato científico `Analysis/1` quando especificado no Caderno Técnico.
