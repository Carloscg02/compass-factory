# Módulo Vertical: `worker-daemon-and-governance` (`Spec 04`)

> **Spec de referencia**: [`specs/04-worker-daemon-and-governance/spec.md`](../../../specs/04-worker-daemon-and-governance/spec.md)  
> **Estado**: Implementado, verificado (`95 passed` totales) y auditado (`VERDICT: APPROVED`).

---

## 1. Capacidad Funcional
Daemon continuo `FactoryWorker` (`concurrency=1`) con recuperación atómica de tareas huérfanas (`RUNNING`) tras caídas o reinicios (`recover_stale_running_tasks`), resolución dinámica de configuración por repositorio en colas compartidas (`config_resolver`), parada elegante ante señales POSIX (`SIGINT`/`SIGTERM`), checkpoints interactivos por etapa (`require_approval` / `--pause-after-spec`), gobernanza humana completa con bucle de feedback (`approve_task`, `feedback_task`, `cancel_task`), puerto desacoplado de notificaciones (`NotifierPort` + `NullNotifier` / `JsonlFileNotifier`) y subcomandos CLI (`factory approve`, `factory feedback`, `factory cancel`, `factory worker`).

---

## 2. Corte Vertical (Dominio → Puertos → Adaptadores → CLI)

1. **Dominio puro (`src/compass_factory/core/`)**:
   - [`models.py`](../../../src/compass_factory/core/models.py): añade `require_approval: bool = False` a `PipelineStageConfig`, `NotificationEvent` y `WorkerRunSummary`.
   - [`fsm.py`](../../../src/compass_factory/core/fsm.py): habilita la transición `TaskStatus.AWAITING_APPROVAL -> TaskStatus.QUEUED` para devolver tareas con feedback humano o aprobadas en un checkpoint intermedio a la cola del worker.
   - [`orchestrator.py`](../../../src/compass_factory/core/orchestrator.py): añade `notifier: NotifierPort | None`, emisión aislada *best-effort* (`_emit_notification`), pausa en checkpoints cuando `stage.require_approval=True`, `approve_task` (intermedio hacia siguiente etapa en `QUEUED` o final hacia `COMPLETED`), `feedback_task` (inyección de instrucciones humanas en `spec`/`build` sobre el mismo worktree y reinicio del contador de fallos de esa etapa), `cancel_task` (con `cleanup_worktree` opcional) y `config_resolver` en `run_next_from_queue`.
   - [`worker.py`](../../../src/compass_factory/core/worker.py): `FactoryWorker` con `run_once` y `run_loop` (`recover_on_start`, `max_tasks`, `max_cycles`, `stop_requested` y `sleep_fn`).
2. **Puertos (`src/compass_factory/ports/`)**:
   - [`notifier.py`](../../../src/compass_factory/ports/notifier.py): `NotifierPort` (`Protocol`).
   - [`task_store.py`](../../../src/compass_factory/ports/task_store.py): añade `recover_stale_running_tasks`.
3. **Adaptadores (`src/compass_factory/adapters/`)**:
   - [`sqlite_store.py`](../../../src/compass_factory/adapters/sqlite_store.py): implementa `recover_stale_running_tasks` bajo transacción `BEGIN IMMEDIATE` transicionando tareas huérfanas en `RUNNING` a `PAUSED_COOLDOWN` con `paused_from_stage = current_stage`, `retry_after` vencido y `step_run` `"recovered"`.
   - [`notifiers.py`](../../../src/compass_factory/adapters/notifiers.py): `NullNotifier` y `JsonlFileNotifier`.
   - [`config_loader.py`](../../../src/compass_factory/adapters/config_loader.py): parsea y aplica overrides de `require_approval` por etapa.
4. **Adaptador de entrada CLI (`src/compass_factory/cli.py`)**:
   - [`cli.py`](../../../src/compass_factory/cli.py): añade `--pause-after-spec` y `--events-file` en `factory run`, y los subcomandos `factory approve`, `factory feedback`, `factory cancel` y `factory worker` (con captura de `SIGINT`/`SIGTERM`).

---

## 3. Suite de Pruebas (`tests/`)
- `tests/test_recovery_and_notifiers.py` (`recover_stale_running_tasks`, re-reclamo en la etapa interrumpida, `NullNotifier` y `JsonlFileNotifier`).
- `tests/test_governance_and_notifications.py` (checkpoint en `spec`, bucle interactivo de `feedback_task` en `spec` y `risk_gate`, `approve_task`, `cancel_task` con `cleanup_worktree` y tolerancia a fallos de `NotifierPort`).
- `tests/test_worker.py` (`FactoryWorker` multi-repositorio con `config_resolver`, recuperación automática en el arranque y parada elegante tras la tarea en curso).
- `tests/test_cli_worker_and_governance.py` (`factory run --pause-after-spec`, `factory feedback`, `factory approve`, `factory cancel` y `factory worker --once/--max-tasks --events-file`).
