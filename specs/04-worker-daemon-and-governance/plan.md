# Plan Técnico: `04-worker-daemon-and-governance`

- **ID de Feature**: `04-worker-daemon-and-governance`
- **Spec de Referencia**: [`spec.md`](spec.md)

---

## 1. Alineación Arquitectónica y Gates

- **Architecture Alignment ([`docs/brain/architecture.md`](../../docs/brain/architecture.md))**:
  - Respeta la Arquitectura Hexagonal en `src/compass_factory/`:
    - `core/models.py`: añade `require_approval: bool = False` a `PipelineStageConfig`, `NotificationEvent` y `WorkerRunSummary`.
    - `core/fsm.py`: permite `TaskStatus.AWAITING_APPROVAL -> TaskStatus.QUEUED` en `VALID_STATUS_TRANSITIONS`.
    - `core/orchestrator.py`: añade `notifier: NotifierPort | None = None`, soporte para checkpoint `stage.require_approval`, `approve_task`, `feedback_task`, `cancel_task`, inyección de feedback humano registrado en `step_runs` y soporte para `config_resolver` por repositorio en `run_next_from_queue`.
    - `core/worker.py`: clase pura de dominio `FactoryWorker` (sin importar `sqlite3`, `subprocess` ni `typer`; recibe `TaskStorePort`, `SddPipelineOrchestrator`, `config_resolver`, `stop_requested` y `sleep_fn` inyectables).
    - `ports/task_store.py`: añade `recover_stale_running_tasks` a `TaskStorePort`.
    - `ports/notifier.py`: nuevo protocolo `NotifierPort`.
    - `adapters/config_loader.py`: parsea `require_approval: bool` en las etapas de `factory.yaml`.
    - `adapters/sqlite_store.py`: implementa `recover_stale_running_tasks` bajo transacción `BEGIN IMMEDIATE`.
    - `adapters/notifiers.py`: implementa `NullNotifier` y `JsonlFileNotifier`.
    - `cli.py`: añade `--pause-after-spec` en `run` y los subcomandos *thin client* `approve`, `feedback`, `cancel` y `worker` (con captura de señales `SIGINT`/`SIGTERM`).
  - Mantiene las 3 invariantes: `Zero Personal Hardcoding`, `Routing Agnostico por Rol` y `Thin Client CLI`.
- **ADR Gate ([`docs/brain/decisions/index.md`](../../docs/brain/decisions/index.md))**:
  - Alineado con **ADR 0001** (Hexagonal) y **ADR 0002** (Modo Dual `factory run` + `factory worker` sobre SQLite WAL, pipeline de 2 niveles con checkpoints en `TaskStatus.AWAITING_APPROVAL`).
- **UI / Frontend Gate**: `N/A` — Backend / CLI headless en Python (`E2E / Browser UI Tests: N/A`).

---

## 2. Diseño Técnico y Archivos a Crear / Modificar

### 2.1 Dominio (`core/`)
- **Modificar `src/compass_factory/core/models.py`**:
  - En `PipelineStageConfig`: añadir `require_approval: bool = False`.
  - `NotificationEvent(frozen=True, slots=True)`:
    - `event_type: str`
    - `task_id: str`
    - `repo_path: str`
    - `title: str`
    - `status: TaskStatus`
    - `stage_id: str`
    - `total_cost_usd: float`
    - `message: str`
    - `created_at: str`
  - `WorkerRunSummary(frozen=True, slots=True)`:
    - `recovered_tasks: int = 0`
    - `processed_tasks: int = 0`
    - `completed_tasks: int = 0`
    - `failed_tasks: int = 0`
    - `paused_tasks: int = 0`
    - `awaiting_approval_tasks: int = 0`
    - `idle_cycles: int = 0`
    - `stopped_by_signal: bool = False`
    - `last_task_id: str | None = None`
- **Modificar `src/compass_factory/core/fsm.py`**:
  - En `VALID_STATUS_TRANSITIONS[TaskStatus.AWAITING_APPROVAL]`: añadir `TaskStatus.QUEUED`.
- **Modificar `src/compass_factory/core/orchestrator.py`**:
  - `SddPipelineOrchestrator.__init__` acepta `notifier: NotifierPort | None = None`.
  - Helper interno `_emit_notification(task: TaskRecord, event_type: str, message: str) -> None` con `try/except Exception` para garantizar aislamiento *best-effort*.
  - En `_execute_stage_loop`:
    - Si el último `step_run` en `prior_steps` tiene `runner == "human_governance"` y `status == "feedback"`, inicializar `feedback = prior_steps[-1].summary` y contar `failure_counts` únicamente a partir de los pasos posteriores al último feedback humano (para que el bucle interactivo humano no agote `max_retries` técnicos).
    - Cuando una etapa (no `GATE`) termina con `StageOutcome.SUCCESS` y `current_stage.require_approval` es `True`, si `resolve_next_stage(stages, current_stage.id, StageOutcome.SUCCESS)` no es `None`, hacer commit opcional en el worktree si hay cambios (`auto_commit`), transicionar la tarea a `TaskStatus.AWAITING_APPROVAL` con `current_stage=current_stage.id`, emitir `"task_awaiting_approval"` y retornar la tarea.
  - `approve_task(task_id: str, note: str | None = None, *, config: FactoryConfig | None = None) -> TaskRecord`:
    - Valida que la tarea exista y esté en `TaskStatus.AWAITING_APPROVAL`.
    - Registra `StepRunInput(stage_id=task.current_stage, runner="human_governance", status="approved", summary=note or "Approved by human operator")`.
    - Si `config is not None`: calcula `next_stage = resolve_next_stage(validate_pipeline_stages(config.stages), task.current_stage, StageOutcome.SUCCESS)`. Si `next_stage is not None`, transiciona a `TaskStatus.QUEUED` con `current_stage=next_stage.id`, emite `"task_approved"` y retorna la tarea.
    - Si no hay `next_stage` (o `config is None`), transiciona a `TaskStatus.COMPLETED`, emite `"task_approved"` y retorna la tarea.
  - `feedback_task(task_id: str, feedback: str, *, target_stage: str | None = None, config: FactoryConfig | None = None) -> TaskRecord`:
    - Valida que la tarea exista, esté en `TaskStatus.AWAITING_APPROVAL` y `feedback.strip()` no sea vacío (`ValueError` si es vacío).
    - Resuelve `resolved_stage`:
      - Si `target_stage` se pasa, valida contra `config.stages` (si `config is not None`) que exista y esté habilitada.
      - Si `target_stage is None`: usa `"spec"` si `task.current_stage == "spec"`, o `"build"` en caso contrario (con fallback a `task.current_stage` si `config` no contiene `"build"` habilitada).
    - Registra `StepRunInput(stage_id=task.current_stage, runner="human_governance", status="feedback", summary=feedback.strip())`.
    - Transiciona la tarea a `TaskStatus.QUEUED` con `current_stage=resolved_stage`, emite `"task_feedback"` y retorna la tarea.
  - `cancel_task(task_id: str, reason: str | None = None, *, cleanup_worktree: bool = False) -> TaskRecord`:
    - Valida transición a `TaskStatus.CANCELLED`, limpia worktree si `cleanup_worktree=True`, registra `step_run` `"cancelled"`, transiciona a `TaskStatus.CANCELLED` y emite `"task_cancelled"`.
  - `run_next_from_queue` acepta `config_resolver: Callable[[Path], FactoryConfig] | None = None`.
- **Crear `src/compass_factory/core/worker.py`**:
  - `FactoryWorker`: `run_once` y `run_loop`.

### 2.2 Puertos (`ports/`)
- **Modificar `src/compass_factory/ports/task_store.py`**:
  - Añadir `recover_stale_running_tasks(self, reason: str = ..., now_iso: str | None = None) -> list[TaskRecord]` a `TaskStorePort`.
- **Crear `src/compass_factory/ports/notifier.py`**:
  - `NotifierPort(Protocol)` con `def notify(self, event: NotificationEvent) -> None: ...`.

### 2.3 Adaptadores y CLI (`adapters/`, `cli.py`)
- **Modificar `src/compass_factory/adapters/config_loader.py`**:
  - Parsear `require_approval=bool(item.get("require_approval", False))` en `_parse_stages`.
- **Modificar `src/compass_factory/adapters/sqlite_store.py`**:
  - Implementar `recover_stale_running_tasks`.
- **Crear `src/compass_factory/adapters/notifiers.py`**:
  - `NullNotifier` y `JsonlFileNotifier(file_path: Path)`.
- **Modificar `src/compass_factory/cli.py`**:
  - Añadir `--pause-after-spec` a `factory run`.
  - Añadir `@app.command("approve")`, `@app.command("feedback")`, `@app.command("cancel")` y `@app.command("worker")`.

---

## 3. Seams bajo Prueba (Estrategia TDD)

| Seam | Interfaz pública bajo prueba | Qué atrapa (*What it catches*) | Qué deja fuera (*What it misses*) |
| :--- | :--- | :--- | :--- |
| **Seam 1: `recover_stale_running_tasks` + `JsonlFileNotifier`** | `SqliteTaskStore.recover_stale_running_tasks` y `JsonlFileNotifier.notify` en `tmp_path` | Tareas huérfanas que quedan atrapadas en `RUNNING` tras un crash, pérdida de `current_stage` al recuperar, o corrupción de líneas JSONL. | Bloqueos a nivel de sistema de archivos de red. |
| **Seam 2: Checkpoints `require_approval`, Gobernanza Interactiva (`approve_task`, `feedback_task`, `cancel_task`) y Notificaciones** | `SddPipelineOrchestrator.{run_task, approve_task, feedback_task, cancel_task}` con `SqliteTaskStore`, `GitWorktreeManager` y `NotifierPort` en `tmp_path` | Fallos al pausar tras `spec`, pérdida del feedback humano al re-ejecutar `spec`/`build` en el mismo worktree, aprobaciones o cancelaciones ilegales, y caídas del orquestador si un notifier falla. | Latencia de red de futuros adaptadores externos (Telegram/Webhooks en `Spec 05`). |
| **Seam 3: `FactoryWorker` Multi-Repositorio y Parada Elegante** | `FactoryWorker.{run_once, run_loop}` con múltiples repos Git en `tmp_path`, tareas huérfanas y callback `stop_requested` | Mezcla de configuraciones entre repositorios distintos en la misma cola, bucles infinitos al vaciar la cola, o interrupción abrupta a mitad de una tarea al recibir señal de parada. | Señales reales del kernel (`SIGKILL -9`) no interceptables por espacio de usuario (cubiertas por `recover_stale_running_tasks` al reiniciar). |
| **Seam 4: CLI `factory approve`, `feedback`, `cancel`, `worker`** | `CliRunner().invoke(app, ...)` sobre `tmp_path` | Errores de flags CLI, serialización JSON de `WorkerRunSummary` y códigos de retorno (`0` vs `1`). | Supervisión `systemd` a nivel de SO en la VPS. |
