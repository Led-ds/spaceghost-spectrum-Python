# SpaceGhost-Spectrum

Motor de análise espectral do ecossistema **Hydra21**.

> **Aviso científico:** Este incremento (`SG-001`) opera exclusivamente com amostras I/Q sintéticas para validação determinística do pipeline de DSP e detecção. **Não representa detecção real de hidrogênio neutro (HI 21 cm)** nem substitui calibração radiométrica ou estatística.

## Registro de Pré-Implementação

- **Diretório exclusivo:** `~/Documentos/workspace/Hydra21/spaceGhost-spectrum`
- **Documentos Mestre / Caderno Técnico v0.1.0:** **não encontrados localmente** no workspace no momento da inicialização. Este incremento segue integralmente o escopo especificado no marco inicial, sem presumir ou inventar aprovação de decisões científicas pendentes.
- **Python e dependências fixadas:** Python `3.10.12`, `numpy==2.2.6`, `scipy==1.15.3`, `matplotlib==3.10.9`, `pytest==9.2.0`, `ruff==0.17.8`.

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

## Comandos de Reprodução

```bash
# 1. Criar ambiente virtual e instalar dependências fixadas
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]" --no-build-isolation

# 2. Executar suíte de testes
.venv/bin/pytest

# 3. Executar lint (Ruff)
.venv/bin/ruff check src tests

# 4. Executar demonstração SG-001 pela CLI (gera spectrum.json, artefatos brutos e PNG)
.venv/bin/spaceghost-spectrum sg001 --output-dir outputs/sg001

# 5. Analisar uma sessão SigMF CU8 (SG-002) pela CLI
.venv/bin/spaceghost-spectrum analyze-iq \
  --session-dir <caminho_da_sessao_sigmf_cu8> \
  --output-dir outputs/sg002_demo \
  --fft-size 256
```

## Documentação e Governança

- Arquitetura resumida: [docs/architecture.md](docs/architecture.md)
- Contrato provisório `spectrum/v1`: [docs/spectrum_v1_contract.md](docs/spectrum_v1_contract.md) e [schemas/spectrum.v1.schema.json](schemas/spectrum.v1.schema.json)
- ADRs iniciais:
  - [ADR 0001 — Arquitetura Hexagonal Simplificada](docs/adr/0001-simplified-hexagonal-architecture.md)
  - [ADR 0002 — Contrato Provisório spectrum/v1](docs/adr/0002-provisional-spectrum-v1-contract.md)
  - [ADR 0003 — Baseline DSP e Detecção SG-001](docs/adr/0003-sg001-dsp-and-detection-baseline.md)
  - [ADR 0004 — Adaptador de Entrada SigMF CU8 (SG-002)](docs/adr/0004-sigmf-cu8-herculoids-input-adapter.md)
- Backlog e decisões científicas pendentes: [docs/backlog.md](docs/backlog.md)
- Diretrizes para agentes: [AGENTS.md](AGENTS.md)
