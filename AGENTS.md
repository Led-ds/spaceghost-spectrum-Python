# AGENTS.md — SpaceGhost-Spectrum (Hydra21)

Diretrizes operacionais e científicas para desenvolvimento assistido neste repositório.

## Escopo e Fronteiras

- **Diretório exclusivo:** `~/Documentos/workspace/Hydra21/spaceGhost-spectrum` (respeitar capitalização exata no Linux).
- Não alterar outros projetos do ecossistema Hydra21.
- Não introduzir FastAPI, bancos de dados, mensageria, captura SDR em tempo real ou modelos de IA sem mudança explícita de escopo.
- Não publicar no GitHub, não fazer deploy e não adicionar dependências não justificadas.

## Arquitetura

- Arquitetura hexagonal simplificada com núcleo matemático funcional (`models.py`, `simulation.py`, `dsp.py`, `psd.py`, `quality.py`, `detection.py`, `experimental_detection.py`, `evaluation.py`), camada de orquestração/ciclo de vida (`orchestration.py`, `lifecycle.py`) e adaptadores de entrada/saída (`iq_input.py`, `export.py`, `analysis_package.py`, `cli.py`).
- Evitar abstrações desnecessárias (sem hierarquias profundas de classes ou fábricas genéricas).
- Não renomear o pacote `spaceghost_spectrum` nem reorganizar a arquitetura sem decisão formal.

## Rigor Científico Obrigatório

1. **Separação estrita entre gabarito e detector:** o módulo `detection.py` nunca pode receber frequências esperadas ou rótulos de experimento como entrada. Frequências esperadas existem apenas nos avaliadores de teste.
2. **Sem ajuste retroativo:** não alterar semente, amplitude ou limiar retroativamente apenas para forçar aprovação em testes.
3. **Média linear antes de dB:** a média entre blocos espectrais deve ocorrer sempre em potência linear antes da conversão logarítmica.
4. **Unidades explícitas e sem mistura:** `spectrum/v1` transporta apenas `power_db_relative` (dB relativos à mediana espectral linear), nunca `dBm` ou potência absoluta não calibrada.
5. **Contrato provisório vs. científico:** `spectrum/v1` é provisório para integração inicial com Java e não substitui `Analysis/1` previsto no Caderno Técnico.
6. **Honestidade estatística:** um controle negativo isolado verifica sanidade do pipeline, mas não comprova a taxa estatística de falsos positivos do detector.
7. **Sem afirmações astrofísicas indevidas:** dados sintéticos do `SG-001` nunca devem ser apresentados como detecção real de hidrogênio (HI 21 cm).

## Validação Mínima Antes de Concluir Alterações

```bash
.venv/bin/pytest
.venv/bin/ruff check src tests
.venv/bin/spaceghost-spectrum sg001 --output-dir outputs/sg001
```
