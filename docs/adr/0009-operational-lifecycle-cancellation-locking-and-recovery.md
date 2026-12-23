# ADR 0009 — Ciclo de Vida Operacional, Cancelamento Cooperativo, Exclusão Mútua e Recuperação de Staging (SG-004.2)

- **Status:** Aceito para o incremento SG-004.2
- **Data:** 2026-12-23

## Contexto

No SG-004.1 foi introduzido o pacote científico `analysis/1` com staging e publicação por `rename`. Para uso operacional robusto em Linux (inclusive com execuções concorrentes, sinais `SIGINT`/`SIGTERM`, interrupções abruptas `SIGKILL` e reprocessamento de sessões), é necessário formalizar a máquina de estados operacional, proteção contra corrida entre processos e recuperação conservadora de diretórios temporários, sem modificar o schema `analysis/1` nem os algoritmos científicos validados no SG-003.2.B.

## Decisão

1. **Separação estrita entre estado operacional e resultado científico:**
   - Estados operacionais (`INITIALIZED`, `VALIDATING`, `PROCESSING`, `EXPORTING`, `PUBLISHING`, `COMPLETED`, `COMPLETED_AFTER_CANCEL_SIGNAL`, `CANCELLED`, `FAILED`) são persistidos separadamente em `<output_root>/.ops/status/<analysis_id>.status.json` (`analysis_lifecycle/1`), via escrita temporária + `os.replace`, sem alterar `analysis-manifest.json`.
2. **Cancelamento cooperativo seguro (`SIGINT` / `SIGTERM`):**
   - Manipuladores de sinal em `lifecycle.py` executam apenas `token.cancel(reason)` (zero I/O ou manipulação de arquivos no handler).
   - Pontos seguros de verificação: validação de entrada, cada chunk de leitura incremental em `stream_verified_iq_to_psd_accumulator`, entre produtos na exportação e imediatamente antes do ponto definitivo de publicação.
   - **Ponto definitivo de publicação:** `staging_dir.rename(final_dir)` no mesmo filesystem. Cancelamentos antes do `rename` removem o staging e retornam código de saída `5` (`EXIT_CANCELLED`); sinais ou falhas após o `rename` reconciliam o estado observável em disco preservando o pacote publicado (`COMPLETED_AFTER_CANCEL_SIGNAL`).
3. **Proteção contra concorrência entre processos (`fcntl.flock`):**
   - Lock exclusivo não bloqueante por `analysis_id` em `<output_root>/.ops/locks/<analysis_id>.lock` registrando identidade composta (`analysis_id`, `run_token`, `pid`, `proc_starttime_ticks` de `/proc/self/stat`, timestamp UTC) — nunca dependendo apenas de PID.
   - Sob o lock, qualquer destino preexistente (inclusive diretório vazio ou symlink) é rejeitado com `FileExistsError` (código CLI `2`), impedindo sobrescrita.
4. **Recuperação conservadora de staging abandonado (`recover_abandoned_staging`):**
   - Cada staging tem nome estrito `^\.tmp-analysis-<analysis_id>-[0-9a-f]{12}$` (evita colisão de prefixos), contém `.staging-owner.json` e mantém `.staging.lock` sob `flock(LOCK_EX | LOCK_NB)` enquanto ativo (ambos removidos antes do `rename`).
   - A recuperação remove **exclusivamente** diretórios cujo nome, marcador interno e `flock` livre comprovem propriedade e encerramento; preserva diretórios ativos, de outras análises ou sem prova de propriedade, e jamais promove produtos parciais.
5. **Durabilidade e limites declarados:**
   - Diferencia-se explicitamente: (a) *atomicidade de visibilidade* (garantida por `rename` POSIX no mesmo filesystem), (b) *persistência após crash/SIGKILL do processo* (validada em teste com subprocesso real) e (c) *durabilidade física diante de queda de energia* (mitigada por `fsync` de arquivos e diretórios `staging_dir` e `output_root`, mas dependente de hardware/controladora/montagem do SO, sem declaração de garantia física não demonstrada).
6. **Reprocessamento rastreável:**
   - Suportado via `analyze-scientific --reprocess-of <analysis_id_anterior>` exigindo novo `analysis_id`, revalidando a entrada original e registrando `parent_analysis_id` no status operacional sem alterar o pacote anterior.

## Consequências

- Zero alteração em `robust_baseline_cluster/v1`, `psd_bilateral_exp/v1`, `QualityEvaluator`, `detection.py` ou `spectrum/v1`.
- Códigos de saída CLI alinhados ao Documento Mestre (`RA21-DM-001` §7.4): `0` (sucesso), `2` (entrada/conflito), `3` (integridade/I/O), `4` (processamento), `5` (cancelado).
