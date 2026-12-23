# ADR 0001 — Arquitetura Hexagonal Simplificada com Núcleo Matemático Funcional

- **Status:** Aceito para o incremento SG-001
- **Data:** 2026-12-22

## Contexto

O SpaceGhost-Spectrum é o motor de análise espectral do ecossistema Hydra21. Neste primeiro incremento (`SG-001`), o objetivo é validar o pipeline científico de forma totalmente independente de hardware, mantendo o código enxuto, auditável e pronto para receber futuramente um adaptador de entrada SigMF `cu8` (C++) e evolução de saída para Java.

## Decisão

Adotar uma arquitetura hexagonal simplificada com:
- **Núcleo matemático funcional e puro** (`models.py`, `simulation.py`, `dsp.py`, `detection.py`), operando sobre estruturas imutáveis e vetores NumPy somente leitura.
- **Orquestração explícita** (`orchestration.py`) para compor os casos do experimento sem acoplar o detector às frequências esperadas.
- **Adaptadores de entrada/saída isolados** (`export.py`, `cli.py`) responsáveis por validação/exportação JSON, preservação de amostras e renderização PNG headless.

Não introduzir frameworks web (FastAPI), persistência em banco, mensageria ou abstrações genéricas (interfaces/fábricas desnecessárias) neste estágio.

## Consequências

- Testes unitários e de aceite rápidos, determinísticos e livres de efeitos colaterais.
- Facilidade para acoplar futuros adaptadores (como leitura de SigMF `cu8`) sem tocar no núcleo matemático.
- Baixa sobrecarga cognitiva para revisão científica e de engenharia.
