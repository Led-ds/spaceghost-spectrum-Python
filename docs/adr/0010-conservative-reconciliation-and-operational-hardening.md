# ADR 0010 — Reconciliação Conservadora e Fortalecimento Operacional (SG-004.2.A)

- **Status:** Aceito (escopo operacional `SG-004.2.A`)
- **Data:** 2026-12-23
- **Relacionado:** ADR 0008 (`analysis/1` e publicação atômica), ADR 0009 (ciclo de vida, cancelamento, lock e staging)

## Contexto

A auditoria operacional do `SG-004.2` identificou quatro lacunas reais de resiliência em cenários de falha abrupta (`SIGKILL`) ou erro de I/O durante a janela de publicação:

1. **Validação superficial pós-publicação:** o tratamento de exceções em `orchestration.py` verificava apenas a existência de `analysis-manifest.json` para declarar conclusão pós-`rename`, sem validar artefatos, `SHA-256`, tamanhos ou coerência entre `analysis-manifest.json`, `quality.json`, `candidates.json` e `spectrum.csv`.
2. **Janela entre remoção de marcadores de staging e `rename`:** um `SIGKILL` após a remoção de `.staging-owner.json` e `.staging.lock`, mas antes de `staging_dir.rename(final_dir)`, deixava um diretório `.staging-*` órfão sem prova de propriedade recuperável.
3. **Persistência de `.ops/status/*.status.json` sem `fsync`:** o arquivo temporário era renomeado via `os.replace`, mas sem `fsync` do arquivo nem do diretório `.ops/status`, além de não remover o `.tmp` em caso de erro de escrita.
4. **Ausência de reconciliação conservadora para estados não terminais abandonados:** uma análise interrompida por `SIGKILL` após o `rename`, antes da escrita do estado `COMPLETED`, permanecia indefinidamente em `PUBLISHING`.

## Decisão

1. **Validação integral de pacotes publicados (`validate_published_analysis_package`):**
   - Verifica `analysis-manifest.json`, todos os artefatos referenciados (arquivo regular, não symlink, contenção no diretório, `byte_count`, `SHA-256`), schemas de `quality.json` e `candidates.json`, coerência cruzada (`analysis_id`, `scientific_outcome`, `candidate_count`) e cabeçalho/linhas de `spectrum.csv`.
   - Nenhuma reconciliação (online ou offline) declara `COMPLETED` apenas pela existência de `analysis-manifest.json`.
2. **Prova de propriedade na janela de `rename` (`staging_dir_name`):**
   - Extensão aditiva e retrocompatível em `analysis_lifecycle/1`: o arquivo `.ops/status/<analysis_id>.status.json` registra `staging_dir_name` ao criar o staging e limpa para `null` após o `rename`.
   - `recover_abandoned_staging` aceita como prova alternativa de propriedade a correspondência exata com `staging_dir_name` no status de uma análise inativa (comprovado via `AnalysisLock` / `flock`), fechando a janela pós-remoção dos marcadores sem relaxar a proteção contra diretórios não comprovados ou colisões de prefixo.
3. **Reconciliação conservadora e idempotente (`reconcile_abandoned_analyses` + CLI `reconcile`):**
   - Adquire `AnalysisLock` por análise; preserva execuções ativas (`skipped_active`) e estados já terminais (`skipped_already_terminal`).
   - Limpa apenas stagings comprovadamente abandonados, sem nunca promover staging parcial.
   - Se o diretório final existe, executa `validate_published_analysis_package`: marca `COMPLETED` (restaurando `scientific_outcome`) somente se 100% íntegro; caso contrário marca `FAILED` sem jamais remover ou sobrescrever o diretório final.
   - Se o diretório final não existe, marca `FAILED` (`abrupt_interruption_before_publish`).
   - Reserva `COMPLETED_AFTER_CANCEL_SIGNAL` exclusivamente para evidência explícita de sinal de cancelamento (`AnalysisCancelledError` / `CancellationToken.is_cancelled`).
4. **Durabilidade dos arquivos de status:**
   - `LifecycleTracker._persist()` realiza `flush()` + `os.fsync()` no temporário antes de `os.replace()`, remove o temporário em caso de erro e chama `fsync_directory` em `.ops/status/`.
   - **Limite explícito:** `fsync` de arquivo e diretório mitiga perda em interrupções de processo, mas não oferece garantia absoluta contra perda física de energia ou falhas de hardware/cache de escrita do disco.

## Consequências

- Todos os 10 cenários críticos de interrupção (`SIGKILL`/`SIGTERM` antes/depois do `rename`, janela de marcadores, falhas de `fsync`/I/O/status, corrupção de pacote e concorrência) passam a ser cobertos por testes determinísticos com subprocessos reais.
- O núcleo científico (`psd.py`, `experimental_detection.py`, `quality.py`, `detection.py`), os schemas científicos e as evidências `SG-003.2.B` permanecem 100% inalterados.
