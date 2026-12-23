# SpaceGhost-Spectrum

Motor de análise espectral do ecossistema **Hydra21**.

> **Aviso científico:** Os experimentos sintéticos (`SG-001` e `SG-003.2.B`) e a cadeia offline homologada (`IO-006`) validam o pipeline de DSP, qualidade e detecção sobre sinais controlados e sessões SigMF CU8. **Não representam detecção real de hidrogênio neutro (HI 21 cm)** nem substituem calibração radiométrica em unidades físicas (dBm, Kelvin ou Jansky).

## Documentos de Referência e Estado Atual

- **Repositório oficial:** https://github.com/Led-ds/spaceghost-spectrum-Python
- **Diretório exclusivo local:** `~/Documentos/workspace/Hydra21/spaceGhost-spectrum`
- **Caderno Técnico (`RA21-CT-002`, v0.1.0):** incorporado em [docs/SpaceGhost-Spectrum_Caderno_Tecnico_v0.1.0.md](docs/SpaceGhost-Spectrum_Caderno_Tecnico_v0.1.0.md).
- **Documento Mestre (`RA21-DM-001`, v0.1.0):** consultado em modo somente leitura a partir do projeto irmão `herculoids-capture/docs/Radioastronomia_21cm_Documento_Mestre_v0.1.0.md`.
- **Incrementos concluídos:** `SG-001`, `SG-002`, `SG-002.2`, `SG-003.1`, `SG-003.2.A`, `SG-003.2.B` (validação independente de 850 realizações `VAL` — parecer **APROVADO**; todos os 6 artefatos preservados em [docs/reports/sg003_2b_validation/](docs/reports/sg003_2b_validation/)), `SG-004.1` (pacote científico `analysis/1`), `SG-004.2` (ciclo de vida operacional, cancelamento cooperativo `SIGINT`/`SIGTERM`, lock `flock`, recuperação de staging e reprocessamento rastreável), `SG-004.2.A` (auditoria operacional, validação integral pós-publicação e reconciliação conservadora via `reconcile`) e `SG-REL-001` (metadados, empacotamento wheel/sdist com schemas embutidos e workflow CI em `.github/workflows/ci.yml`).
- **Homologação integrada (somente leitura):** o contrato `analysis/1` é tecnicamente interoperável na cadeia offline `Herculoids-Capture (capture/1)` → `SpaceGhost-Spectrum (analysis/1)` → `Impossibles-Observatory`, conforme `impossibles-observatory/docs/homologation-IO-006.md`, mas permanece **pendente de ratificação formal conjunta**.
- **Licenciamento:** pendente de definição formal pelo responsável do ecossistema Hydra21 (nenhuma licença foi atribuída automaticamente).
- **Python e dependências fixadas:** Python `3.10` (`>=3.10,<3.11`, testado em `3.10.12`), `numpy==2.2.6`, `scipy==1.15.3`, `matplotlib==3.10.9`, `pytest==9.2.0`, `ruff==0.17.8`, `setuptools==84.2.1`, `wheel==0.48.0`.

## Escopo do Incremento SG-001

- Geração determinística de amostras I/Q complexas com ruído gaussiano circular $\mathcal{CN}(0, 1.0)$ e semente fixa (`20260001`).
- Segmentação em **32 blocos consecutivos de 256 amostras** (sem sobreposição, 8.192 amostras no total) a **16.000 amostras/s** (resolução espectral de **62,5 Hz**).
- Janela **Hann periódica** (`scipy.signal.windows.hann(256, sym=False)`), FFT complexa, normalização de potência pela energia da janela $\sum w[n]^2$, **média da potência em escala linear** sobre os 32 blocos, `fftshift` para eixo assinado em Hz relativos e conversão para **dB relativos à mediana espectral linear**.
- Três casos experimentais:
  1. Tom complexo em `+2.000 Hz` ($A = 0.5$, $P_{\text{tom}} = 0.25$, $P_{\text{ruído}} = 1.0$, $\text{SNR}_{\text{tempo}} \approx -6.02\text{ dB}$).
  2. Tom complexo em `-2.000 Hz` (mesmos parâmetros de amplitude, ruído e semente).
  3. Controle negativo (apenas ruído gaussiano complexo).
- Detector espectral **cego** (não recebe frequências esperadas como entrada), utilizando limiar experimental previamente definido de **+10,0 dB acima da mediana espectral**.
- Preservação das amostras I/Q originais (`raw_iq_samples.npz`) e parâmetros (`experiment_metadata.json`), além da exportação exclusivamente derivada no contrato provisório `spectrum/v1` (`spectrum.json`) e gráfico comparativo PNG em modo headless (`Agg`).

## Instalação, Empacotamento e Integração Contínua

### Instalação para Desenvolvimento (Editável)

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]" --no-build-isolation
```

### Build de Wheel e Sdist e Instalação Independente

Os quatro JSON Schemas canônicos em `schemas/` são mapeados diretamente no empacotamento (`spaceghost_spectrum/schemas/` no wheel e `schemas/` no sdist) sem duplicação no repositório, acessíveis via `spaceghost_spectrum.schema_resources`.

```bash
# Gerar wheel e sdist em dist/ (usando setuptools.build_meta)
.venv/bin/python -c 'from setuptools import build_meta; print(build_meta.build_wheel("dist"), build_meta.build_sdist("dist"))'

# Instalar wheel de forma não editável em um ambiente virtual limpo Python 3.10
python3 -m venv /tmp/sg_clean
/tmp/sg_clean/bin/pip install dist/spaceghost_spectrum-0.1.0-py3-none-any.whl
/tmp/sg_clean/bin/pip check
/tmp/sg_clean/bin/spaceghost-spectrum --version
```

### Integração Contínua (GitHub Actions)

O workflow [.github/workflows/ci.yml](.github/workflows/ci.yml) executa em `ubuntu-latest` com Python `3.10` nos eventos `push` e `pull_request` (permissão mínima `contents: read`): `pytest`, `ruff check src tests experiments`, verificação dos hashes SHA-256 das evidências `SG-003.2.B`, build de wheel/sdist com conferência dos schemas e smoke test de instalação isolada do wheel fora do diretório-fonte (sem publicação automática, tags ou sementes `VAL`).

## Comandos de Reprodução

```bash
# 1. Executar suíte de testes
.venv/bin/pytest

# 2. Executar lint (Ruff)
.venv/bin/ruff check src tests experiments

# 3. Executar demonstração SG-001 pela CLI (gera spectrum.json, artefatos brutos e PNG)
.venv/bin/spaceghost-spectrum sg001 --output-dir outputs/sg001

# 4. Analisar uma sessão SigMF CU8 (0.1.0-provisional ou capture/1 multissegmento) em streaming
.venv/bin/spaceghost-spectrum analyze-iq \
  --session-dir <caminho_da_sessao_sigmf_cu8> \
  --output-dir outputs/sg002_2_demo \
  --fft-size 256 \
  --chunk-bytes 65536

# 5. Gerar pacote científico analysis/1 com publicação atômica (SG-004.1 / SG-004.2)
.venv/bin/spaceghost-spectrum analyze-scientific \
  --session-dir <caminho_da_sessao_sigmf_cu8> \
  --output-dir outputs/sg004_1_demo \
  --fft-size 256

# 6. Reconciliar conservadoramente estados operacionais abandonados (SG-004.2.A)
.venv/bin/spaceghost-spectrum reconcile --output-dir outputs/sg004_1_demo
```

## Documentação e Governança

- Caderno Técnico (`RA21-CT-002` v0.1.0): [docs/SpaceGhost-Spectrum_Caderno_Tecnico_v0.1.0.md](docs/SpaceGhost-Spectrum_Caderno_Tecnico_v0.1.0.md)
- Arquitetura resumida: [docs/architecture.md](docs/architecture.md)
- Contrato provisório `spectrum/v1`: [docs/spectrum_v1_contract.md](docs/spectrum_v1_contract.md) e [schemas/spectrum.v1.schema.json](schemas/spectrum.v1.schema.json)
- Contrato científico `analysis/1` (proposto): [docs/analysis_v1_contract.md](docs/analysis_v1_contract.md), [schemas/analysis.v1.schema.json](schemas/analysis.v1.schema.json), [schemas/quality.v1.schema.json](schemas/quality.v1.schema.json), [schemas/candidates.v1.schema.json](schemas/candidates.v1.schema.json)
- Evidências preservadas da validação `SG-003.2.B`: [docs/reports/sg003_2b_validation/validation_report.md](docs/reports/sg003_2b_validation/validation_report.md)
- ADRs:
  - [ADR 0001 — Arquitetura Hexagonal Simplificada](docs/adr/0001-simplified-hexagonal-architecture.md)
  - [ADR 0002 — Contrato Provisório spectrum/v1](docs/adr/0002-provisional-spectrum-v1-contract.md)
  - [ADR 0003 — Baseline DSP e Detecção SG-001](docs/adr/0003-sg001-dsp-and-detection-baseline.md)
  - [ADR 0004 — Adaptador de Entrada SigMF CU8 (SG-002)](docs/adr/0004-sigmf-cu8-herculoids-input-adapter.md)
  - [ADR 0005 — Suporte capture/1, Multissegmento e Streaming (SG-002.2)](docs/adr/0005-capture-v1-multi-segment-and-streaming-dsp.md)
  - [ADR 0006 — Estimador PSD Bilateral Experimental e QualityEvaluator (SG-003.1)](docs/adr/0006-experimental-bilateral-psd-and-quality-evaluator.md)
  - [ADR 0007 — Detector Experimental robust_baseline_cluster/v1 e Proteção DEV/VAL (SG-003.2.A)](docs/adr/0007-experimental-robust-baseline-detector.md)
  - [ADR 0008 — Contrato Científico analysis/1 e Publicação Atômica (SG-004.1)](docs/adr/0008-analysis-v1-scientific-package-and-atomic-publication.md)
  - [ADR 0009 — Ciclo de Vida, Cancelamento, Concorrência e Recuperação de Staging (SG-004.2)](docs/adr/0009-operational-lifecycle-cancellation-locking-and-recovery.md)
  - [ADR 0010 — Reconciliação Conservadora e Fortalecimento Operacional (SG-004.2.A)](docs/adr/0010-conservative-reconciliation-and-operational-hardening.md)
- Protocolo estatístico congelado candidato (SG-003.2): [docs/protocols/SG-003.2_statistical_protocol.md](docs/protocols/SG-003.2_statistical_protocol.md)
- Histórico de mudanças: [CHANGELOG.md](CHANGELOG.md)
- Backlog e decisões científicas pendentes: [docs/backlog.md](docs/backlog.md)
- Diretrizes para agentes: [AGENTS.md](AGENTS.md)
