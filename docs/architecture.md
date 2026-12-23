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
- `dsp.py`: núcleo matemático puro — segmentação em blocos sem sobreposição, janela Hann periódica (`sym=False`), FFT complexa, normalização de potência pela norma $L_2$ da janela, média linear entre blocos, `fftshift` e conversão para dB relativos à mediana.
- `detection.py`: detector cego que opera exclusivamente sobre `(offset_hz, power_db_relative, threshold_db_relative)`, sem acesso a frequências esperadas.
- `orchestration.py`: composição explícita do experimento `SG-001` (3 casos) preservando todas as entradas e derivados.
- `export.py`: validação estrita e serialização JSON sem `NaN`/`Infinity` (`allow_nan=False`), preservação de amostras brutas em `.npz` e geração de gráfico comparativo PNG sem exigir servidor gráfico.
- `cli.py`: adaptador de linha de comando (`spaceghost-spectrum sg001`).

## Integrações Futuras (Fora do Escopo SG-001)

- **Entrada C++ (futura):** arquivos **SigMF `cu8`** (amostras I/Q intercaladas em inteiros sem sinal de 8 bits), a ser adicionada como novo adaptador de entrada sem alterar `dsp.py` ou `detection.py`.
- **Saída Java:** consome inicialmente o contrato provisório `spectrum/v1`, com migração futura planejada para o contrato científico `Analysis/1` quando especificado no Caderno Técnico.
