# Especificación (Spec): `04-worker-daemon-and-governance`

- **ID de Feature**: `04-worker-daemon-and-governance`
- **Estado**: Aprobado para implementación TDD (Fase 2 — Operación 24/7 en VPS y Gobernanza Interactiva)
- **Objetivo**: Dotar a `compass-factory` del motor continuo `FactoryWorker` (`factory worker`, `concurrency=1`) con recuperación automática de tareas huérfanas (`RUNNING`) tras caídas o reinicios (`systemd` / OOM), resolución dinámica de configuración por repositorio en colas compartidas, parada elegante ante señales POSIX (`SIGINT`/`SIGTERM`), checkpoints interactivos por etapa (`require_approval`), gobernanza humana completa con bucle de feedback (`factory approve`, `factory feedback` y `factory cancel`) y puerto desacoplado de notificaciones (`NotifierPort` + `NullNotifier` / `JsonlFileNotifier`) listo para conectar Telegram y sesiones conversacionales en la Spec 05.

---

## 1. Alcance Funcional (Qué vamos a construir)

1. **Recuperación de Tareas Huérfanas tras Caída (`recover_stale_running_tasks` en `ports/task_store.py`, `adapters/sqlite_store.py`)**:
   - En un worker `concurrency=1`, si el proceso muere inesperadamente (`SIGKILL`, OOM en VPS o reinicio del sistema) mientras una tarea está en `TaskStatus.RUNNING`, la tarea queda huérfana en `RUNNING` y nunca vuelve a ser reclamada por `claim_next_runnable_task`.
   - `recover_stale_running_tasks(reason: str = "Worker restarted while task was RUNNING", now_iso: str | None = None) -> list[TaskRecord]`:
     - Dentro de una transacción `BEGIN IMMEDIATE`, selecciona todas las tareas en `TaskStatus.RUNNING` ordenadas por `created_at ASC, rowid ASC`.
     - Las transiciona a `TaskStatus.PAUSED_COOLDOWN` preservando `paused_from_stage = current_stage`, fijando `retry_after = now_iso` (o UTC actual para que sean inmediatamente reclamables en el siguiente ciclo) y `error = reason`.
     - Registra un `step_run` de trazabilidad por cada tarea recuperada (`stage_id=current_stage`, `runner="worker_recovery"`, `status="recovered"`, `attempt=0`, `exit_code=0`, `summary=reason`).
     - Devuelve la lista de `TaskRecord` recuperados.

2. **Puerto de Notificaciones de Ciclo de Vida (`core/models.py`, `ports/notifier.py`, `adapters/notifiers.py`)**:
   - `NotificationEvent(frozen=True, slots=True)` en `core/models.py`:
     - `event_type: str` (`"task_completed"`, `"task_awaiting_approval"`, `"task_paused_cooldown"`, `"task_failed"`, `"task_cancelled"`, `"task_approved"`, `"task_feedback"`)
     - `task_id: str`, `repo_path: str`, `title: str`, `status: TaskStatus`, `stage_id: str`, `total_cost_usd: float`, `message: str`, `created_at: str`.
   - `NotifierPort(Protocol)` en `ports/notifier.py`:
     - `notify(event: NotificationEvent) -> None`.
   - Adaptadores en `adapters/notifiers.py`:
     - `NullNotifier`: implementación no-op por defecto.
     - `JsonlFileNotifier(file_path: Path)`: persiste cada `NotificationEvent` como una línea JSON en disco (creando directorios padre si no existen).
   - `SddPipelineOrchestrator` recibe `notifier: NotifierPort | None = None` (por defecto `NullNotifier()`) y emite eventos de forma *best-effort* (capturando excepciones del `notifier` sin abortar ni corromper la transición de estado de la tarea) cuando una tarea alcanza `COMPLETED`, `AWAITING_APPROVAL`, `PAUSED_COOLDOWN`, `FAILED`, `CANCELLED` o recibe `approve` / `feedback`.

3. **Checkpoints por Etapa (`require_approval`) y Gobernanza Interactiva (`approve_task`, `feedback_task`, `cancel_task`)**:
   - **Extensión de FSM y Configuración**:
     - En `core/fsm.py`, `VALID_STATUS_TRANSITIONS[TaskStatus.AWAITING_APPROVAL]` incluye `TaskStatus.QUEUED` además de `{RUNNING, COMPLETED, FAILED, CANCELLED}` para permitir que una tarea pausada en un checkpoint o devuelta con feedback humano vuelva a la cola del worker.
     - En `core/models.py` (`PipelineStageConfig`) y `adapters/config_loader.py`, añadir `require_approval: bool = False`.
     - En `SddPipelineOrchestrator._execute_stage_loop`: cuando una etapa con `require_approval=True` finaliza con `StageOutcome.SUCCESS` y existe una etapa siguiente (`next_stage is not None`), el orquestador transiciona la tarea a `TaskStatus.AWAITING_APPROVAL` manteniendo `current_stage=current_stage.id`, emite `NotificationEvent(event_type="task_awaiting_approval", ...)` y retorna la tarea pausada en ese checkpoint (p. ej. tras `spec`, antes de `build`).
   - **`SddPipelineOrchestrator.approve_task(task_id: str, note: str | None = None, *, config: FactoryConfig | None = None) -> TaskRecord`**:
     - Obtiene la tarea; si no existe lanza `LookupError`.
     - Verifica que `task.status == TaskStatus.AWAITING_APPROVAL` (si no, lanza `InvalidStateTransitionError`).
     - Registra un `step_run` (`stage_id=task.current_stage`, `runner="human_governance"`, `status="approved"`, `summary=note or "Approved by human operator"`).
     - Si `config is not None` y `resolve_next_stage(validate_pipeline_stages(config.stages), task.current_stage, StageOutcome.SUCCESS)` devuelve una etapa siguiente `next_stage` (es decir, era un checkpoint intermedio como `spec`): transiciona la tarea a `TaskStatus.QUEUED` con `current_stage=next_stage.id`, emite `NotificationEvent(event_type="task_approved", ...)` y la devuelve lista para que el worker o `run_task` continúe desde `next_stage`.
     - En caso contrario (aprobación final tras `risk_gate` o última etapa): transiciona la tarea a `TaskStatus.COMPLETED`, emite `NotificationEvent(event_type="task_approved", ...)` y retorna la tarea completada.
   - **`SddPipelineOrchestrator.feedback_task(task_id: str, feedback: str, *, target_stage: str | None = None, config: FactoryConfig | None = None) -> TaskRecord`**:
     - Permite al operador enviar correcciones o respuestas en lenguaje natural cuando una tarea está en `TaskStatus.AWAITING_APPROVAL` (tanto tras un checkpoint en `spec` como tras revisar el código final en `risk_gate`).
     - Valida que la tarea exista, esté en `TaskStatus.AWAITING_APPROVAL` y que `feedback.strip()` no esté vacío (`ValueError` si está vacío).
     - Determina la etapa destino (`resolved_stage`):
       - Si se especifica `target_stage`, valida (cuando `config is not None`) que exista y esté habilitada en `config.stages`, y usa `target_stage`.
       - Si `target_stage is None`, vuelve a `"spec"` cuando `task.current_stage == "spec"`, o a `"build"` cuando está en una etapa posterior (o a `task.current_stage` si `"build"` no existe en `config.stages`).
     - Registra un `step_run` (`stage_id=task.current_stage`, `runner="human_governance"`, `status="feedback"`, `summary=feedback.strip()`).
     - Transiciona la tarea a `TaskStatus.QUEUED` con `current_stage=resolved_stage`, emite `NotificationEvent(event_type="task_feedback", ...)` y retorna la tarea.
     - Al reanudarse en `_execute_stage_loop`, si el último `step_run` previo tiene `runner == "human_governance"` y `status == "feedback"`, su `summary` se inyecta como `feedback` inicial en `build_stage_prompt` sobre el mismo `git worktree`, además de reiniciar el contador de fallos de la etapa destino para no agotar `max_retries` por iteraciones humanas legítimas.
   - **`SddPipelineOrchestrator.cancel_task(task_id: str, reason: str | None = None, *, cleanup_worktree: bool = False) -> TaskRecord`**:
     - Valida transición a `TaskStatus.CANCELLED` (desde `QUEUED`, `RUNNING`, `PAUSED_COOLDOWN`, `AWAITING_APPROVAL`; prohibida desde `COMPLETED`, `FAILED`, `CANCELLED`).
     - Si `cleanup_worktree=True` y `task.repo_path` existe, elimina el worktree mediante `worktree_manager.remove_worktree(Path(task.repo_path), task_id, force=True, delete_branch=False)` ignorando si aún no se había creado.
     - Registra `step_run` (`stage_id=task.current_stage`, `runner="human_governance"`, `status="cancelled"`, `error=reason or "Cancelled by human operator"`), transiciona a `TaskStatus.CANCELLED` y emite `"task_cancelled"`.

4. **Resolución Dinámica Multi-Repositorio en Cola y Motor `FactoryWorker` (`core/worker.py`, `core/orchestrator.py`)**:
   - **Resolución por tarea en `run_next_from_queue`**:
     - `SddPipelineOrchestrator.run_next_from_queue` acepta `config_resolver: Callable[[Path], FactoryConfig] | None = None`.
     - Cuando `claim_next_runnable_task` reclama una tarea, usa `claimed_repo = Path(claimed.repo_path)` y, si `config_resolver` fue provisto, resuelve `effective_config = config_resolver(claimed_repo)`.
   - **Clase `FactoryWorker` en `src/compass_factory/core/worker.py`**:
     - `WorkerRunSummary(frozen=True, slots=True)` en `core/models.py`: `recovered_tasks: int`, `processed_tasks: int`, `completed_tasks: int`, `failed_tasks: int`, `paused_tasks: int`, `awaiting_approval_tasks: int`, `idle_cycles: int`, `stopped_by_signal: bool`, `last_task_id: str | None = None`.
     - `FactoryWorker(store: TaskStorePort, orchestrator: SddPipelineOrchestrator, config_resolver: Callable[[Path], FactoryConfig])`:
       - `run_once(*, now_iso: str | None = None, base_ref: str = "HEAD", auto_commit: bool = True) -> TaskRecord | None`
       - `run_loop(*, poll_interval_sec: float = 5.0, max_tasks: int | None = None, max_cycles: int | None = None, recover_on_start: bool = True, base_ref: str = "HEAD", auto_commit: bool = True, stop_requested: Callable[[], bool] | None = None, sleep_fn: Callable[[float], None] = time.sleep) -> WorkerRunSummary`

5. **Subcomandos CLI (`cli.py` — Thin Client)**:
   - `factory run` añade `--pause-after-spec` (flag booleano opcional que activa `require_approval=True` en la etapa `"spec"` para esa ejecución).
   - `factory approve <task_id> [--repo <path>] [--global-config <path>] [--db <path>] [--note <str>] [--events-file <path>] [--json]`
   - `factory feedback <task_id> --message <str> [--stage <stage_id>] [--repo <path>] [--global-config <path>] [--db <path>] [--events-file <path>] [--json]`
   - `factory cancel <task_id> [--repo <path>] [--global-config <path>] [--db <path>] [--reason <str>] [--cleanup-worktree] [--events-file <path>] [--json]`
   - `factory worker [--repo <default_repo>] [--global-config <path>] [--db <path>] [--poll-interval <float>] [--once] [--max-tasks <int>] [--max-cycles <int>] [--recover-running/--no-recover-running] [--events-file <path>] [--base-ref HEAD] [--json]`

---

## 2. Fuera de Alcance (Qué NO entra en esta Spec)

- Adaptador de Bot de Telegram bidireccional + Sesión Conversacional Pre-Spec (Fase 0 de Discovery) y apertura de PRs con `gh pr create` (`Spec 05`).
- Contenedores Docker efímeros por tarea (`DockerAgentRunner`, `Fase 3`).

---

## 3. Criterios de Aceptación (Requisitos para TDD)

- **CA-1 (Recuperación Atómica de Tareas `RUNNING` Huérfanas)**: `SqliteTaskStore.recover_stale_running_tasks` transiciona únicamente las tareas en `TaskStatus.RUNNING` a `TaskStatus.PAUSED_COOLDOWN` con `paused_from_stage = current_stage` y `retry_after` vencido, registra un `step_run` con `status="recovered"` y permite que el siguiente `claim_next_runnable_task` las reclame y reanude en la etapa exacta donde se interrumpieron.
- **CA-2 (Puerto `NotifierPort` y Aislamiento de Fallos de Notificación)**: `SddPipelineOrchestrator` emite `NotificationEvent` en `COMPLETED`, `AWAITING_APPROVAL`, `PAUSED_COOLDOWN`, `FAILED`, `CANCELLED`, `approve_task` y `feedback_task`. `JsonlFileNotifier` persiste cada evento en formato JSONL válido. Si un `NotifierPort` lanza una excepción inesperada, el orquestador la absorbe sin alterar el estado final de la tarea en SQLite.
- **CA-3 (Checkpoints `require_approval` y Gobernanza Interactiva: `approve_task`, `feedback_task`, `cancel_task`)**:
  - Cuando una etapa (como `spec`) tiene `require_approval=True`, `run_task` pausa la tarea en `TaskStatus.AWAITING_APPROVAL` al terminar esa etapa.
  - Al llamar a `approve_task` con `config` sobre un checkpoint intermedio (`spec`), la tarea pasa a `TaskStatus.QUEUED` en la siguiente etapa (`build`) y al ejecutarse completa el resto del pipeline; al llamar a `approve_task` en la etapa final (`risk_gate`), pasa a `TaskStatus.COMPLETED`.
  - Al llamar a `feedback_task(task_id, "Ajusta X", target_stage=...)` sobre una tarea en `TaskStatus.AWAITING_APPROVAL`, la tarea pasa a `TaskStatus.QUEUED` en la etapa objetivo (`spec` o `build`) y al reanudarse en el mismo worktree inyecta el comentario humano en el prompt del agente.
  - `cancel_task` cancela tareas en estados no terminales (`QUEUED`, `RUNNING`, `PAUSED_COOLDOWN`, `AWAITING_APPROVAL`), limpia opcionalmente el worktree con `cleanup_worktree=True` y rechaza estados terminales con `InvalidStateTransitionError`.
- **CA-4 (Resolución Multi-Repositorio en Cola y `FactoryWorker`)**: Cuando hay tareas de distintos repositorios en la misma base de datos `factory.db`, `FactoryWorker.run_once` y `run_loop` cargan la configuración (`FactoryConfig`) correspondiente al `task.repo_path` de cada tarea reclamada. `run_loop` recupera tareas huérfanas al inicio (`recover_on_start=True`), respeta `max_tasks`, `max_cycles` y `stop_requested` (parada elegante tras terminar la tarea en curso) y devuelve `WorkerRunSummary` exacto.
- **CA-5 (Subcomandos CLI `factory approve`, `factory feedback`, `factory cancel` y `factory worker`)**: `factory approve`, `factory feedback`, `factory cancel` y `factory worker` (`--once` / `--max-tasks` / `--events-file` / `--json`) funcionan desde CLI devolviendo código `0` en operaciones válidas y `1` ante transiciones ilegales o tareas inexistentes.

---

## 4. Identificación Preliminar de Seams

1. **Seam 1 (`SqliteTaskStore.recover_stale_running_tasks` + `NotifierPort` / `JsonlFileNotifier`)**: persistencia SQLite WAL real y escritura de eventos JSONL en `tmp_path`.
2. **Seam 2 (`SddPipelineOrchestrator.{approve_task, feedback_task, cancel_task}` + Checkpoints `require_approval` + emisión de `NotificationEvent`)**: pruebas de integración con `SqliteTaskStore` y `GitWorktreeManager` reales en `tmp_path` verificando pausa en `spec`, bucle interactivo de `feedback_task` inyectando instrucciones humanas en `spec`/`build`, aprobación intermedia y final, cancelación con limpieza de worktree y tolerancia a fallos del `NotifierPort`.
3. **Seam 3 (`FactoryWorker.{run_once, run_loop}` multi-repositorio y parada elegante)**: pruebas de integración con 2 repositorios Git distintos encolados en el mismo `factory.db`, recuperación de tarea huérfana en el arranque y parada controlada vía `stop_requested`.
4. **Seam 4 (`compass_factory.cli:app` — `factory approve`, `factory feedback`, `factory cancel`, `factory worker`)**: invocación CLI con `CliRunner` verificando `--json`, tablas humanas, `--events-file` y códigos de salida (`0` vs `1`).
