# Lista de Tareas TDD: `04-worker-daemon-and-governance`

- **ID de Feature**: `04-worker-daemon-and-governance`
- **Plan de Referencia**: [`plan.md`](plan.md)
- **Regla de Cierre**: Ninguna tarea puede marcarse como `[x]` sin incluir debajo su bloque de **Prueba Observada** real y verificada.

---

## Tareas

- [x] **Tarea 1 (CA-1, CA-2): Recuperación de Tareas `RUNNING` Huérfanas y Puerto `NotifierPort` (`adapters/sqlite_store.py`, `ports/notifier.py`, `adapters/notifiers.py`)**
  - Ciclo TDD (`RED -> GREEN -> REFACTOR`) sobre el Seam 1:
    - **RED**: `tests/test_recovery_and_notifiers.py` probando:
      1. `SqliteTaskStore.recover_stale_running_tasks` recupera tareas en `TaskStatus.RUNNING` pasándolas a `TaskStatus.PAUSED_COOLDOWN` con `paused_from_stage = current_stage`, `retry_after` inmediatamente reclamable y `step_run` `"recovered"`, sin alterar tareas en `QUEUED`, `COMPLETED` o `AWAITING_APPROVAL`.
      2. La tarea recuperada es reclamada por `claim_next_runnable_task` restaurando su `current_stage` original.
      3. `JsonlFileNotifier` escribe múltiples `NotificationEvent` en disco como líneas JSON válidas y `NullNotifier` no falla.
    - **GREEN**: añadir `require_approval` a `PipelineStageConfig`, `NotificationEvent` y `WorkerRunSummary` en `core/models.py`, permitir `AWAITING_APPROVAL -> QUEUED` en `core/fsm.py`, parsear `require_approval` en `adapters/config_loader.py`, crear `ports/notifier.py` y `adapters/notifiers.py`, y añadir `recover_stale_running_tasks` en `ports/task_store.py` y `adapters/sqlite_store.py`.
    - **Prueba Observada**:
      - `RED`: `./.venv/bin/pytest tests/test_recovery_and_notifiers.py -v` -> exit code `2` (`ModuleNotFoundError: No module named 'compass_factory.adapters.notifiers'`)
      - `GREEN`: `./.venv/bin/pytest tests/test_recovery_and_notifiers.py -v && ./.venv/bin/ruff check src tests` -> exit code `0` (`3 passed in 0.08s`, `All checks passed!`)

- [x] **Tarea 2 (CA-2, CA-3): Checkpoints `require_approval`, Gobernanza Interactiva (`approve_task`, `feedback_task`, `cancel_task`) y Emisión Resiliente de Notificaciones (`core/orchestrator.py`)**
  - Ciclo TDD (`RED -> GREEN -> REFACTOR`) sobre el Seam 2:
    - **RED**: `tests/test_governance_and_notifications.py` probando:
      1. Checkpoint en `spec` (`require_approval=True`): `run_task` pausa en `TaskStatus.AWAITING_APPROVAL` tras `spec`; `feedback_task(task_id, "Hazlo en HTML estático")` la devuelve a `QUEUED` en `spec` e inyecta el comentario humano en el siguiente prompt de `spec`; después `approve_task(task_id, config=cfg)` la pasa a `QUEUED` en `build` y `run_task` completa el resto del pipeline hasta `COMPLETED`.
      2. Revisión final tras `risk_gate`: sobre una tarea en `TaskStatus.AWAITING_APPROVAL` en `risk_gate`, `feedback_task(task_id, "Cambia el valor por defecto")` la devuelve a `build` inyectando el feedback humano sobre el mismo worktree; o `approve_task` la cierra en `TaskStatus.COMPLETED`.
      3. `approve_task` y `feedback_task` sobre estados distintos de `AWAITING_APPROVAL` lanzan `InvalidStateTransitionError` (y `feedback` vacío lanza `ValueError`).
      4. `cancel_task` cancela tareas en `QUEUED`, `PAUSED_COOLDOWN` o `AWAITING_APPROVAL` (eliminando el worktree si `cleanup_worktree=True`), y lanza `InvalidStateTransitionError` si la tarea ya estaba en `COMPLETED` o `CANCELLED`.
      5. Si el `NotifierPort` inyectado lanza `RuntimeError("network down")`, `run_task`, `approve_task`, `feedback_task` y `cancel_task` completan igualmente sus transiciones en SQLite sin propagar la excepción.
    - **GREEN**: implementar `notifier`, `_emit_notification`, checkpoint `require_approval`, `approve_task`, `feedback_task`, `cancel_task` y `config_resolver` en `src/compass_factory/core/orchestrator.py`.
    - **Prueba Observada**:
      - `RED`: `./.venv/bin/pytest tests/test_governance_and_notifications.py -v` -> exit code `1` (`4 failed in 0.28s`, `TypeError: SddPipelineOrchestrator.__init__() got an unexpected keyword argument 'notifier'`)
      - `GREEN`: `./.venv/bin/pytest tests/test_governance_and_notifications.py -v && ./.venv/bin/ruff check src tests` -> exit code `0` (`4 passed in 2.06s`, `All checks passed!`)

- [x] **Tarea 3 (CA-4): Motor `FactoryWorker` Multi-Repositorio con Recuperación en Arranque y Parada Elegante (`core/worker.py`)**
  - Ciclo TDD (`RED -> GREEN -> REFACTOR`) sobre el Seam 3:
    - **RED**: `tests/test_worker.py` probando:
      1. Cola compartida con tareas de 2 repositorios Git distintos (`repo_a` y `repo_b`), cada uno con su propio `factory.yaml` / comando de verificación: `FactoryWorker.run_loop(max_tasks=2)` resuelve la configuración de cada repositorio según `task.repo_path` y completa ambas tareas en sus respectivos worktrees.
      2. Recuperación automática al arrancar (`recover_on_start=True`): una tarea que había quedado huérfana en `RUNNING` en la etapa `build` es recuperada al iniciar `run_loop` y reanudada desde `build` hasta `COMPLETED`.
      3. Parada elegante (`stop_requested`): si durante la ejecución de la tarea 1 el callback `stop_requested` pasa a devolver `True`, el worker termina la tarea 1 limpiamente, no reclama la tarea 2 y devuelve `WorkerRunSummary(processed_tasks=1, stopped_by_signal=True)`.
    - **GREEN**: implementar `src/compass_factory/core/worker.py`.
    - **Prueba Observada**:
      - `RED`: `./.venv/bin/pytest tests/test_worker.py -v` -> exit code `2` (`ModuleNotFoundError: No module named 'compass_factory.core.worker'`)
      - `GREEN`: `./.venv/bin/pytest tests/test_worker.py -v && ./.venv/bin/ruff check src tests` -> exit code `0` (`3 passed in 0.62s`, `All checks passed!`)

- [x] **Tarea 4 (CA-5): Subcomandos CLI `factory approve`, `factory feedback`, `factory cancel` y `factory worker` + Verificación Integral (`cli.py`)**
  - Ciclo TDD (`RED -> GREEN -> REFACTOR`) sobre el Seam 4:
    - **RED**: `tests/test_cli_worker_and_governance.py` probando:
      1. `factory run --pause-after-spec`, `factory feedback <task_id> --message "..." --json`, `factory approve <task_id> --json` y `factory cancel <task_id> --reason "..." --cleanup-worktree --json` (incluyendo código de salida `1` cuando el estado es inválido o la tarea no existe).
      2. `factory worker --once --events-file <path> --json` y `factory worker --max-tasks 2 --json` ejecutando tareas encoladas con `--enqueue-only` y escribiendo los eventos en el fichero JSONL.
    - **GREEN**: implementar `--pause-after-spec`, `approve`, `feedback`, `cancel` y `worker` (con manejo de señales `SIGINT`/`SIGTERM`) en `src/compass_factory/cli.py`.
    - Ejecutar verificación integral: `.venv/bin/pytest -v`, `.venv/bin/ruff check src tests` y `compass check --path .`.
    - **Prueba Observada**:
      - `RED`: `./.venv/bin/pytest tests/test_cli_worker_and_governance.py -v` -> exit code `1` (`2 failed in 0.67s`, `No such option: --pause-after-spec`, `No such command 'worker'`)
      - `GREEN`: `./.venv/bin/pytest tests/test_cli_worker_and_governance.py -v && ./.venv/bin/ruff check src tests` -> exit code `0` (`2 passed in 1.57s`, `All checks passed!`)
