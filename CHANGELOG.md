# Changelog — SpaceGhost-Spectrum

Todas as mudanças relevantes deste projeto são documentadas neste arquivo.

## [0.1.0-rel-prep] — 2026-12-23 (SG-REL-001 — Empacotamento e CI)

### Adicionado
- Mapeamento de empacotamento em `pyproject.toml` (`package-dir` + `package-data`) e `MANIFEST.in` distribuindo os 4 JSON Schemas canônicos de `schemas/` em wheel (`spaceghost_spectrum/schemas/`) e sdist (`schemas/`) sem duplicação no repositório.
- Módulo `src/spaceghost_spectrum/schema_resources.py` para leitura somente leitura dos schemas distribuídos via `importlib.resources` (com fallback editável para `schemas/`).
- Opção `--version` na CLI (`spaceghost-spectrum --version`).
- Workflow de integração contínua `.github/workflows/ci.yml` (`ubuntu-latest`, Python `3.10`, `pytest`, `ruff`, verificação de hashes `SG-003.2.B`, build wheel/sdist e smoke test de instalação isolada, sem publicação automática).
- Suíte de testes de distribuição e metadados `tests/test_packaging_distribution.py` (+4 testes; total `95/95`).

### Alterado
- Metadados atualizados em `pyproject.toml` (descrição abrangente, URLs oficiais do repositório, classificadores e keywords, mantendo `version = "0.1.0"` e sem atribuir licença não autorizada) e descrição da CLI em `cli.py`.
- Documentação de instalação, empacotamento, CI e registro da interoperabilidade técnica de `analysis/1` (IO-006, pendente de ratificação formal conjunta).

### Preservado
- Todos os 91 testes anteriores, núcleo científico validado, conteúdo dos 4 JSON Schemas, protocolo congelado `SG-PROTO-003.2`, evidências `SG-003.2.B` (6/6 hashes SHA-256) e projetos irmãos C++/Java.

## [0.4.2-a] — 2026-12-23 (SG-004.2.A — Auditoria Operacional e Pré-Release)

### Adicionado
- Validação integral de pacotes publicados (`validate_published_analysis_package` em `analysis_package.py`): verifica manifesto, artefatos, não-symlink, contenção de caminho, `byte_count`, `SHA-256`, schemas de `quality.json`/`candidates.json`, coerência cruzada e linhas de `spectrum.csv`.
- Reconciliação conservadora e idempotente (`reconcile_abandoned_analyses` em `lifecycle.py` e subcomando CLI `spaceghost-spectrum reconcile`) com `AnalysisLock`, preservação de processos ativos e pacotes publicados, e limpeza segura de staging órfão sem promoção parcial.
- Campo aditivo `staging_dir_name` em `.ops/status/*.status.json` para comprovar propriedade do staging na janela entre remoção de marcadores internos e `rename`.
- `flush()` + `os.fsync()` no arquivo temporário de status + `fsync_directory` em `.ops/status/` com limpeza de `.tmp` em erro.
- Suíte determinística `tests/test_resilience_audit_sg004_2a.py` (6 novos testes cobrindo `SIGKILL`/`SIGTERM` antes e depois do `rename`, janela de marcadores, falhas de I/O/`fsync`/status, corrupção de pacote e concorrência) e ADR 0010.

### Corrigido
- `orchestration.py`: reconciliação pós-publicação deixou de confiar apenas na existência de `analysis-manifest.json`, passando a exigir validação integral e reservando `COMPLETED_AFTER_CANCEL_SIGNAL` estritamente a evidência de cancelamento.

### Preservado
- Todos os 85 testes anteriores, núcleo científico validado (`robust_baseline_cluster/v1`, `psd_bilateral_exp/v1`, `QualityEvaluator`), schemas científicos, versão `0.1.0` em `pyproject.toml`, evidências `SG-003.2.B` (6/6 hashes SHA-256) e projetos irmãos C++/Java.

## [0.4.2] — 2026-12-23 (SG-004.2)

### Adicionado
- Módulo `src/spaceghost_spectrum/lifecycle.py`: máquina de estados operacional (`LifecycleTracker` em `.ops/status/`), cancelamento cooperativo `SIGINT`/`SIGTERM` (`CancellationToken`), exclusão mútua entre processos via `fcntl.flock` (`AnalysisLock`), `fsync` de diretórios e recuperação conservadora de staging abandonado (`recover_abandoned_staging`).
- Fluxo gerenciado `execute_managed_scientific_analysis` com suporte a reprocessamento rastreável (`--reprocess-of`), progresso incremental e reconciliação pós-publicação.
- Subcomando CLI `recover-staging`, opção `--reprocess-of` e códigos de saída padronizados (`0/2/3/4/5`) em `analyze-scientific`.
- Preservação completa dos 6 artefatos originais do `SG-003.2.B` em `docs/reports/sg003_2b_validation/` com hashes SHA-256 verificados.
- Suíte `tests/test_lifecycle_resilience.py` (subprocessos reais com `SIGTERM`/`SIGKILL` e `flock`) e ADR 0009.

### Preservado
- Todos os 79 testes anteriores, núcleo científico validado (`robust_baseline_cluster/v1`, `psd_bilateral_exp/v1`, `QualityEvaluator`), `spectrum/v1` e schema `analysis/1`.

## [0.4.1] — 2026-12-23 (SG-004.1)

### Adicionado
- Contrato científico proposto `analysis/1` (`schemas/analysis.v1.schema.json`, `schemas/quality.v1.schema.json`, `schemas/candidates.v1.schema.json`, `docs/analysis_v1_contract.md`, ADR 0008).
- Módulo `src/spaceghost_spectrum/analysis_package.py` para geração de `analysis-manifest.json`, `spectrum.csv`, `quality.json` e `candidates.json`, com verificação SHA-256, staging no mesmo filesystem, publicação atômica e proteção contra colisão/sobrescrita.
- Fluxo `run_scientific_analysis_on_iq_session` (streaming com verificação de integridade em passada única para `psd_bilateral_exp/v1` + `robust_baseline_cluster/v1` + `QualityEvaluator`) e subcomando CLI `spaceghost-spectrum analyze-scientific`.
- Preservação durável das evidências da validação independente `SG-003.2.B` em `docs/reports/sg003_2b_validation/`.
- Suíte de testes `tests/test_analysis_v1_package.py` (usando exclusivamente sementes `DEV`).

### Preservado
- Todos os 75 testes anteriores, detector validado `robust_baseline_cluster/v1` intacto (sem recalibração), contrato `spectrum/v1`, subcomandos `sg001` e `analyze-iq`.

## [0.3.2] — 2026-12-23 (SG-003.2.B)

### Validado
- Ratificação e congelamento do protocolo `SG-PROTO-003.2` (`1.0.0-ratified-frozen`, commit `64fe64b`, SHA-256 `43637c0ebc64ebf89a09e7bd5eb2f774e1646b4d9d05d63c4eff44b7d9f1aa02`).
- Execução única e independente da validação estatística sobre 850 realizações `VAL` (`40_000_000..40_050_039`) sem recalibração, via `experiments/run_sg003_2b_validation.py`.
- Parecer final do detector experimental `robust_baseline_cluster/v1`: **APROVADO** (6/6 critérios obrigatórios atendidos; ROC AUC `0,9997`). Baseline legado `+10 dB`: **REPROVADO** (falha em `VAL-G4` e `VAL-G5`; ROC AUC `0,9840`).
- Adição de métricas de dispersão (`IQR`, `std`) e contagem separada de `extra_spurious_candidates` em `evaluation.py`, além de 3 novos testes de infraestrutura em `tests/test_validation_infra.py` (total: 75 testes).

## [0.3.2-dev] — 2026-12-23 (SG-003.2.A)

### Adicionado
- Detector espectral experimental versionado (`src/spaceghost_spectrum/experimental_detection.py`, `robust_baseline_cluster/v1`) com máscara de faixa/DC, baseline linear robusto via sigma-clipping (MAD), agrupamento de bins adjacentes para candidatos estreitos e largos, estimativa de centro/largura e integração com `QualityEvaluator`.
- Módulo de avaliação estatística (`src/spaceghost_spectrum/evaluation.py`) com guarda explícita `validate_dev_seed` (proteção das sementes `VAL`), associação candidato↔verdade, métricas por espectro completo, intervalos de confiança Clopper–Pearson (95%) e curva ROC.
- Experimentos comparativos (legado `+10 dB` vs. experimental) executados exclusivamente em `DEV`, consolidação do protocolo candidato `docs/protocols/SG-003.2_statistical_protocol.md` e ADR 0007.

### Preservado
- Todos os 63 testes anteriores, detector legado `+10 dB`, contrato `spectrum/v1` e isolamento integral do conjunto `VAL`.

## [0.3.1] — 2026-12-23 (SG-003.1)

### Adicionado
- Benchmark complementar de streaming em 3 tamanhos (2, 16 e 64 MiB) com arquivos pré-gerados e subprocessos isolados, confirmando `tracemalloc` (~2,1 MiB) e `ru_maxrss`/`VmHWM` (~93,2–93,7 MiB) constantes.
- Estimador experimental de PSD bilateral (`src/spaceghost_spectrum/psd.py`, `psd_bilateral_exp/v1`) com normalização `|FFT(w·x)|^2 / (Fs·sum(w^2))`, janela Hann periódica, FFT par/ímpar, sobreposição configurável e acumulação incremental (`BilateralPsdAccumulator`), validado contra `scipy.signal.welch`.
- Componente `QualityEvaluator` (`src/spaceghost_spectrum/quality.py`) com separação entre `OperationalStatus` (`OK`, `DEGRADED`, `FAILED`) e `ScientificOutcome` (`CANDIDATE`, `NO_CANDIDATE`, `INCONCLUSIVE`).
- Gerador de cenários sintéticos avançados (`generate_synthetic_scenario` em `simulation.py`): ruído plano/não plano, tons em/fora de bin, perfil espectral largo gaussiano, interferência estreita, componente DC e múltiplos SNRs, com `ground_truth` separado.
- Protocolo estatístico proposto para SG-003.2 (`docs/protocols/SG-003.2_statistical_protocol.md`) e ADR 0006.

### Preservado
- Todos os 48 testes do SG-001/SG-002/SG-002.2, método relativo do `spectrum/v1`, detector cego `+10 dB` e compatibilidade com `herculoids-capture` e `impossibles-observatory`.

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
