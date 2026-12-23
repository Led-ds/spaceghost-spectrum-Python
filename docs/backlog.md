# Backlog e Decisões Científicas Pendentes — SpaceGhost-Spectrum

> Nota de governança: o Caderno Técnico (`RA21-CT-002`, v0.1.0) encontra-se em `docs/SpaceGhost-Spectrum_Caderno_Tecnico_v0.1.0.md`. Nenhum item listado em "Decisões Científicas Pendentes" possui aprovação assumida neste incremento.

## Incrementos

1. **SG-001 — Baseline Sintético e Núcleo DSP** *(Concluído)*
2. **SG-002 — Adaptador SigMF `cu8` (`0.1.0-provisional`) e CLI `analyze-iq`** *(Concluído)*
3. **SG-002.2 — Suporte `capture/1`, Multissegmento, Coleção SigMF e Streaming** *(Concluído)*
   - Leitura e validação de `capture/1` (segmento único e multissegmento), `segments[]`, `recording.sigmf-collection` (`core:streams`) e segurança de caminhos.
   - Verificação incremental de `SHA-256`/`SHA-512` por segmento e global em passada única, com acumulação espectral em streaming (`O(chunk_bytes + fft_size)` em RAM).
   - Validado com sessões reais produzidas pelo binário C++ `herculoids-capture` (HC-004.A) e contra o schema `spectrum-v1.schema.json` do `impossibles-observatory` (IO-001.C).
4. **SG-003.1 — PSD Bilateral Experimental, `QualityEvaluator`, Simulador Avançado e Protocolo SG-003.2** *(Concluído)*
   - Benchmark complementar de streaming em 3 tamanhos (2, 16 e 64 MiB) com subprocessos isolados confirmando `O(1)` em `tracemalloc` e `RSS`/`VmHWM`.
   - Estimador PSD bilateral versionado (`psd_bilateral_exp/v1`) com sobreposição configurável, FFT par/ímpar, streaming e validação contra `scipy.signal.welch`.
   - `QualityEvaluator` com separação operacional vs. científico (`CANDIDATE`, `NO_CANDIDATE`, `INCONCLUSIVE`).
   - Simulador avançado (`generate_synthetic_scenario`) com ruído plano/não plano, tons em/fora de bin, perfil largo, RFI, DC e SNRs variados.
   - Protocolo estatístico proposto em `docs/protocols/SG-003.2_statistical_protocol.md` (aguardando aprovação formal).
5. **SG-003.2.A — Detector Experimental (`robust_baseline_cluster/v1`), Experimentos DEV e Protocolo Congelado Candidato** *(Concluído)*
   - Implementação do detector experimental com baseline linear robusto (MAD), agrupamento de bins (estreitos e largos), máscaras e `QualityEvaluator`.
   - Módulo de métricas estatísticas (`evaluation.py`) com proteção de sementes `VAL`, intervalos Clopper–Pearson e curva ROC.
   - Experimentos comparativos executados exclusivamente no conjunto `DEV` e protocolo `SG-PROTO-003.2` consolidado para aprovação.
6. **SG-003.2.B — Validação Estatística Independente no Conjunto VAL** *(Concluído — Parecer: **APROVADO**)*
   - Executada rodada única congelada no commit `64fe64b` (protocolo `SG-PROTO-003.2` `1.0.0-ratified-frozen`, SHA-256 `43637c0e...d9f1aa02`) sobre 850 realizações independentes `VAL` (`40_000_000..40_050_039`) sem recalibração.
   - `robust_baseline_cluster/v1` aprovou 6/6 critérios obrigatórios (`VAL-G1: 0/300`, `U95=0,9936%`; `VAL-G2: 0/100`; `VAL-G3>=−9dB: 120/120`; `VAL-G4>=2.5: 120/120`; `VAL-G5: 0/50`; `VAL-G6: 40/40 INCONCLUSIVE`; ROC AUC `0,9997`).
   - Artefatos gerados em `outputs/sg003_2b_validation/` (experimentais; não substituem `Analysis/1`).
7. **SG-004.1 — Contrato Científico `analysis/1`, Produtos Versionados e Publicação Atômica** *(Concluído)*
   - Schemas JSON (`analysis.v1`, `quality.v1`, `candidates.v1`), módulo `analysis_package.py`, subcomando CLI `analyze-scientific`, publicação atômica com staging e preservação durável das evidências `SG-003.2.B` em `docs/reports/sg003_2b_validation/`.
   - Preservação integral de `spectrum/v1`, `sg001` e `analyze-iq`.
8. **SG-004.2 — Ciclo de Vida Operacional, Cancelamento, Concorrência, Recuperação e Reprocessamento** *(Concluído)*
   - Máquina operacional em `.ops/status/` (`analysis_lifecycle/1`), cancelamento cooperativo `SIGINT`/`SIGTERM`, `AnalysisLock` via `flock`, `recover_abandoned_staging`, reprocessamento via `--reprocess-of`, códigos de saída `0/2/3/4/5` e preservação dos 6 artefatos `SG-003.2.B`.
9. **SG-004.2.A — Auditoria Final de Resiliência Operacional e Prontidão para Pré-Release** *(Concluído)*
   - Validação integral de pacotes publicados (`validate_published_analysis_package`), reconciliação conservadora idempotente (`reconcile_abandoned_analyses` + CLI `reconcile`), fechamento da janela de marcadores de staging (`staging_dir_name`), `fsync` em `.ops/status/` e 6 novos testes determinísticos com subprocessos reais (`91/91` aprovados).
   - Registro da homologação integrada `impossibles-observatory/docs/homologation-IO-006.md` (ratificação formal conjunta de `analysis/1` ainda pendente).
   - Auditoria de pré-release concluída sem alteração de versão (`0.1.0`) nem criação de CI/tag.

10. **SG-REL-001 — Engenharia de Release, Empacotamento e CI** *(Concluído)*
    - Metadados atualizados em `pyproject.toml` e `cli.py` (versão `0.1.0` preservada, URLs oficiais, sem licença atribuída sem autorização).
    - Empacotamento wheel e sdist configurado com os 4 JSON Schemas canônicos embutidos sem duplicação (`schema_resources.py`, `MANIFEST.in`), validado em ambientes virtuais Python 3.10 limpos e isolados fora do diretório-fonte.
    - Workflow GitHub Actions criado em `.github/workflows/ci.yml` (pendente de primeira execução remota no GitHub após push autorizado).
    - Suíte de testes de distribuição (`tests/test_packaging_distribution.py`, `95/95` aprovados).

## Pendências para Pré-Release (SG-REL-002)

- **SG-REL-002 — Ratificação Contratual, Licenciamento e Tag de Pré-Release (Pendente):**
  - Definição formal de licença pelo responsável do Hydra21 (`LICENSE` e campo `license` em `pyproject.toml`).
  - Ratificação formal conjunta do contrato `analysis/1` entre `SpaceGhost-Spectrum` e `Impossibles-Observatory` (consolidando a interoperabilidade técnica já demonstrada em `homologation-IO-006.md`).
  - Execução remota da CI (`.github/workflows/ci.yml`) no GitHub após push/PR autorizado.
  - Revisão de versão, merge aprovado em `main`, tag anotada e publicação de GitHub Pre-Release.

## Propostas Futuras (Fora do Escopo Atual)

- **SG-005 — Integrações Ponta a Ponta e Mitigações para Dados Reais de SDR** *(Proposta Futura)*
  - Mitigação de RFI, correção Doppler/LSR, calibração radiométrica (Kelvin/Jansky) e integração com capturas reais de hardware SDR.

## Decisões Científicas Pendentes (Sem Aprovação Assumida)

- Definição oficial do contrato científico `Analysis/1`.
- Critério estatístico definitivo de detecção e taxa máxima aceitável de falsos positivos.
- Política de sobreposição de janelas (ex.: método de Welch com overlap) versus blocos disjuntos em observações longas.
- Convenção de calibração de potência (temperatura de antena / Kelvin vs. dB relativo vs. dBm) em capturas reais de HI 21 cm.
