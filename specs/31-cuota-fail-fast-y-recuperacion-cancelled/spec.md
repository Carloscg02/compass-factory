# Spec 31 — Cuota Fail-Fast, Tope de Cooldowns y Recuperación de Tareas `CANCELLED`

> Cierra los tres fallos sistémicos detectados tras el incidente en producción (`task-a1859b4dfb`): bucles de logging de cuota sin corta-circuito, ciclado infinito en `PAUSED_COOLDOWN` y callejón sin salida en `CANCELLED`, con **0 llamadas LLM adicionales**, **100 % retrocompatibilidad con `factory.db`** y respeto estricto de la arquitectura hexagonal y `Zero Personal Hardcoding`.

---

## Alcance y fronteras

1. **Detección de cuota agotada dura y corta-circuito en streaming (`core/quota.py`, `runner_common.py`, `docker_runner.py`)**:
   - Distinguir agotamiento duro de cuota (`quota exhausted`, `quota exceeded`, `usage limit`, `insufficient_quota`, `out of quota`, `credit balance`, `daily limit`, `plan limit`) de rate-limits transitorios (`429 Too Many Requests`, `429 RESOURCE_EXHAUSTED: try again in ...`).
   - En `execute_subprocess(..., abort_on_quota_loop=True)`: abortar de inmediato (`SIGKILL` al grupo de procesos) si se detecta una señal dura de cuota en error/stderr/texto plano no-JSON o si se acumulan señales repetidas de cooldown/rate-limit (`max_quota_stream_hits`), sin disparar falsos positivos sobre respuestas JSON válidas cuya prosa mencione esas palabras.
   - En `DockerAgentRunner.run`: limpiar el contenedor efímero (`docker rm -f`) tanto en `timed_out` como en `aborted_early`.
   - En `normalize_subprocess_outcome`: comprobar señales de cuota incluso cuando `timed_out=True` o `aborted_early=True`, devolviendo `RunStatus.COOLDOWN` con `quota_exhausted=True` cuando proceda.
2. **Fin del bucle infinito en `PAUSED_COOLDOWN` (`models.py`, `config_loader.py`, `orchestrator.py`)**:
   - Añadir `BudgetConfig.max_cooldown_retries: int = 3` en cascada (`factory.yaml`, `factory config`).
   - Excluir pasos con `status == "cooldown"` de `attempt_counts` para no agotar intentos reales por esperas transitorias.
   - Si `result.quota_exhausted` o `is_hard_quota_exhausted(reason)`, o si se alcanzan `budget.max_cooldown_retries` cooldowns consecutivos en el ciclo actual, transicionar directamente a `TaskStatus.FAILED` recuperable en `stage.id` (preservando worktree, rama e historial) en lugar de volver a `PAUSED_COOLDOWN`.
3. **Recuperación de tareas `CANCELLED` igual que `FAILED` (`fsm.py`, `retry.py`, `sqlite_store.py`, `orchestrator.py`, `backlog.py`, `cli.py`, `web_api.py`, `kband`)**:
   - Permitir `CANCELLED -> QUEUED` (`retry_task`) y `CANCELLED -> COMPLETED` (`resolve_task_manually`), además de `park_task` sobre `CANCELLED`.
   - Mantener intacta la lógica de `hygiene.py` para poda de worktrees `CANCELLED` expirados.
   - Mostrar diagnósticos, explicabilidad de cuota/cancelación y acciones de recuperación (`Reintentar tarea`, `Aparcar trabajo`, `Marcar resuelta`) en `kband` (`TaskRecoverySection.tsx`, `failureExplain.ts`, `BacklogDetail.tsx`), sincronizando el ítem de backlog (`OPEN <-> QUEUED` y `DONE`).

---

## Criterios observables (`CA-1`..`CA-4`)

### CA-1 · Cuota dura y corta-circuito en streaming sin falsos positivos
- **Criterio**: `is_hard_quota_exhausted` diferencia cuota agotada dura de rate-limit transitorio `429`; `execute_subprocess` aborta en `< 2 s` bucles de cuota/rate-limit en `stderr` o JSON de error sin cortar respuestas JSON válidas; `normalize_subprocess_outcome` detecta cuota también en `timed_out=True`; y `DockerAgentRunner` ejecuta `docker rm -f` al abortar temprano.
- **Vehículo**: `new-seam-test` (`tests/test_quota_fail_fast_and_cancelled_recovery.py`)
- **Esencial**: `sí`

### CA-2 · Fail-fast a `FAILED` recuperable y tope `budget.max_cooldown_retries`
- **Criterio**: `BudgetConfig.max_cooldown_retries` carga por defecto `3` y valida enteros `>= 0`; ante `quota_exhausted=True` (o error duro de cuota) `SddPipelineOrchestrator` transiciona inmediatamente a `FAILED` sin pasar por `PAUSED_COOLDOWN`; ante cooldowns transitorios repetidos permite hasta `max_cooldown_retries` pausas sin consumir `attempt_counts` y pasa a `FAILED` al superarlos.
- **Vehículo**: `new-seam-test` (`tests/test_quota_fail_fast_and_cancelled_recovery.py`)
- **Esencial**: `sí`

### CA-3 · Recuperación completa de tareas `CANCELLED` en dominio, persistencia, CLI y REST
- **Criterio**: `CANCELLED -> QUEUED` y `CANCELLED -> COMPLETED` funcionan preservando worktree, rama, historial y overrides de modelo en `orchestrator`, `sqlite_store`, `backlog`, `cli` y `web_api`, sin alterar `hygiene.py`.
- **Vehículo**: `new-seam-test` (`tests/test_fsm.py`, `tests/test_quota_fail_fast_and_cancelled_recovery.py`)
- **Esencial**: `sí`

### CA-4 · Experiencia en `kband` e integridad global
- **Criterio**: `TaskRecoverySection` y `BacklogDetail` exponen recuperación para `CANCELLED` y mensajes claros para fallos por cuota agotada respetando `docs/brain/design.md` (`0` violaciones en `check:tokens`), y finalizan en verde `pytest`, `ruff`, `typecheck`, `lint`, `vitest`, Playwright `--workers=4` y `compass check`.
- **Vehículo**: `new-seam-test` (`web/tests/unit/TaskRetry.test.tsx`)
- **Esencial**: `sí`
