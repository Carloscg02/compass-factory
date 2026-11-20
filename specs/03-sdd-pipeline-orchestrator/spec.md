# Especificación (Spec): `03-sdd-pipeline-orchestrator`

- **ID de Feature**: `03-sdd-pipeline-orchestrator`
- **Estado**: Aprobado para implementación TDD
- **Objetivo**: Completar el MVP local (Fase 1) implementando el `RiskGate` determinista sobre `git diff`, el ejecutor de comandos deterministas (`DeterministicCheckerPort` + `SubprocessChecker` para `test_cmd`, `lint_cmd`, `compass check` y comandos personalizados), el guardarraíl de inmutabilidad en etapas `read_only=True`, el motor `SddPipelineOrchestrator` (con bucles de autocorrección, escalado a `spec`, pausa/reanudación en `PAUSED_COOLDOWN` y commit automático en rama `factory/<task-id>`) y los subcomandos CLI `factory run`, `factory resume` y `factory logs`.

---

## 1. Alcance Funcional (Qué vamos a construir)

1. **`RiskGate` Determinista sobre `git diff` (`core/models.py`, `core/risk_gate.py`, `adapters/git_worktree.py`)**:
   - `RiskLevel(StrEnum)`: `LOW_RISK = "low_risk"`, `HIGH_RISK = "high_risk"`.
   - `RiskEvaluation` (dataclass inmutable): `level: RiskLevel`, `requires_human_approval: bool`, `auto_merge_allowed: bool`, `changed_files: tuple[str, ...]`, `added_lines: int`, `deleted_lines: int`, `total_diff_lines: int`, `triggered_rules: tuple[str, ...]`.
   - Función pura `evaluate_risk(changed_files: Sequence[str], added_lines: int, deleted_lines: int, policy: RiskPolicyConfig) -> RiskEvaluation`:
     - Detecta si algún archivo modificado coincide con `policy.protected_paths` (por ruta exacta, prefijo de directorio como `.github/` o `migrations/`, o nombre de archivo como `.env`).
     - Detecta si `added_lines + deleted_lines > policy.max_diff_lines`.
     - Si se activa cualquier regla, clasifica como `HIGH_RISK` (`requires_human_approval=True`, `auto_merge_allowed=False`) detallando todas las reglas disparadas en `triggered_rules`.
     - Si no se activa ninguna regla, clasifica como `LOW_RISK` (`requires_human_approval=not policy.auto_merge_low_risk`, `auto_merge_allowed=policy.auto_merge_low_risk`).
   - Helpers Git en `adapters/git_worktree.py`:
     - `inspect_worktree_diff(worktree_path: Path, base_ref: str = "HEAD") -> tuple[tuple[str, ...], int, int]`: calcula archivos tocados (modificados, staged y untracked no ignorados) y líneas añadidas/eliminadas respecto a `base_ref`.
     - `capture_worktree_snapshot(worktree_path: Path) -> dict[str, str]` y `restore_worktree_snapshot(worktree_path: Path, snapshot: dict[str, str]) -> tuple[str, ...]`: captura las huellas de todos los archivos del worktree antes de una etapa `read_only=True`, detecta cualquier archivo alterado/creado/borrado por un agente de solo lectura y restaura el worktree a su estado previo.
     - `commit_worktree_changes(worktree_path: Path, message: str) -> str | None`: si existen cambios pendientes en el worktree al cerrar el pipeline, realiza `git add -A` y `git commit` en la rama `factory/<task-id>` devolviendo el SHA del commit (o `None` si el árbol estaba limpio).

2. **Verificador de Comandos Deterministas (`ports/deterministic_checker.py`, `adapters/subprocess_checker.py`)**:
   - `CommandCheckResult` y `StageCheckReport` en `core/models.py`.
   - `DeterministicCheckerPort(Protocol)`: `run_commands(workspace_dir: Path, commands: Sequence[str], timeout_sec: int) -> StageCheckReport`.
   - `SubprocessChecker`:
     - Resuelve alias declarados en `stage.commands` (`"test_cmd"`, `"lint_cmd"`, `"e2e_cmd"`) contra `FactoryConfig.commands`, o ejecuta comandos literales (como `"compass check"` o futuros escaneos `"ruff check --select S"`).
     - Omite comandos cuyo valor resuelto sea vacío o `"N/A"`.
     - Ejecuta cada comando en `cwd=workspace_dir` con aislamiento de grupo de procesos (`start_new_session=True`, `stdin=DEVNULL`, `os.killpg` en timeout) asegurando que `~/.local/bin` esté en `PATH` para encontrar `compass`.
     - Si algún comando devuelve `exit_code != 0` o expira, marca `passed=False` y construye un `failure_summary` estructurado con el comando fallido y su salida para realimentar al Builder.

3. **Orquestador SDD Queue-First (`core/orchestrator.py`)**:
   - Clase `SddPipelineOrchestrator(store, worktree_manager, runner_registry, checker)`:
     - `enqueue_task(repo_path: Path, title: str, config: FactoryConfig, task_id: str | None = None) -> TaskRecord`: encola una tarea en `TaskStatus.QUEUED` con `current_stage = get_first_enabled_stage(config.stages).id`.
     - `run_task(task_id: str, repo_path: Path, config: FactoryConfig, *, base_ref: str = "HEAD", auto_commit: bool = True) -> TaskRecord`:
       - Crea o reutiliza el `git worktree` aislado (`factory/<task-id>`) y registra `worktree_path` y `branch_name` en `store`.
       - Ejecuta el bucle de etapas declarativas (`config.stages`) desde `task.current_stage`:
         - **Etapa `StageKind.AGENT`**:
           - Resuelve `(runner, model)` vía `runner_registry.resolve_for_role(stage.role, config.roles)`.
           - Construye el prompt contextualizado con el objetivo de la tarea, la etapa actual, las `stage.skills` configuradas, las instrucciones de veredicto (`VERDICT: APPROVED` | `VERDICT: REQUEST_CHANGES` | `VERDICT: ESCALATE_SPEC` si `stage.read_only=True`) y el feedback del último fallo si es un reintento.
           - Si `stage.read_only=True`, captura snapshot previo del worktree y al terminar verifica que no haya modificaciones; si el agente modificó archivos, restaura el snapshot, registra el `step_run` con error `"Read-only stage violation"` y evalúa como `StageOutcome.FAILURE`.
           - Si `RunResult.status == RunStatus.COOLDOWN`, calcula `retry_after` UTC ISO-8601, invoca `store.pause_for_cooldown(task_id, retry_after, reason)` y retorna inmediatamente la tarea en `TaskStatus.PAUSED_COOLDOWN`.
           - Interpreta el resultado (`SUCCESS`, `FAILURE`, `ESCALATE`) y registra `store.record_step_run(...)`.
         - **Etapa `StageKind.COMMAND`**:
           - Ejecuta `checker.run_commands(...)`, registra `store.record_step_run(...)` y produce `SUCCESS` o `FAILURE` (guardando `failure_summary` como feedback para la etapa destino de `on_failure_goto`).
         - **Etapa `StageKind.GATE`**:
           - Evalúa `evaluate_risk` sobre el diff real del worktree, registra `store.record_step_run(...)`, hace commit en la rama `factory/<task-id>` si `auto_commit=True`, y si `level == RiskLevel.HIGH_RISK` transiciona a `TaskStatus.AWAITING_APPROVAL` y termina.
         - **Navegación y Límites de Reintento**:
           - Ante `FAILURE` o `ESCALATE`, comprueba si los fallos acumulados de `stage.id` han alcanzado `stage.max_retries` o si no existe `on_failure_goto`/`on_escalate_goto`; en tal caso transiciona la tarea a `TaskStatus.FAILED` y termina.
           - En caso contrario, salta a la etapa devuelta por `resolve_next_stage` actualizando `current_stage` en `store`.
           - Cuando `resolve_next_stage(..., StageOutcome.SUCCESS)` devuelve `None`, hace commit de los cambios en `factory/<task-id>` (si `auto_commit=True`) y transiciona a `TaskStatus.COMPLETED`.
     - `run_next_from_queue(repo_path: Path, config: FactoryConfig, *, now_iso: str | None = None, base_ref: str = "HEAD", auto_commit: bool = True) -> TaskRecord | None`:
       - Reclama atómicamente la siguiente tarea ejecutable con `store.claim_next_runnable_task(now_iso)` (priorizando `PAUSED_COOLDOWN` vencidos sobre `QUEUED` FIFO) y ejecuta `run_task`.

4. **Subcomandos CLI (`cli.py` — Thin Client)**:
   - `factory run --repo <path> --task "<title>" [--task-id <id>] [--global-config <path>] [--db <path>] [--base-ref HEAD] [--enqueue-only] [--json]`.
   - `factory resume [task_id] --repo <path> [--global-config <path>] [--db <path>] [--now <iso>] [--json]`.
   - `factory logs <task_id> [--db <path>] [--json]`.

---

## 2. Fuera de Alcance (Qué NO entra en esta Spec)

- Ejecución dentro de contenedores Docker ARM64 (`DockerRunner`) y daemon continuo `factory worker` con polling 24/7 (`Fase 2`).
- Apertura automática de Pull Requests en GitHub (`gh pr create`) y Bot de Telegram (`Fase 2–3`).

---

## 3. Criterios de Aceptación (Requisitos para TDD)

- **CA-1 (`RiskGate` Determinista y Diff de Worktree)**: `evaluate_risk` clasifica como `HIGH_RISK` (`requires_human_approval=True`) cualquier cambio que toque `protected_paths` (archivo exacto, prefijo de carpeta o basename como `.env`) o supere `max_diff_lines`, y como `LOW_RISK` en caso contrario (respetando `auto_merge_low_risk`). `inspect_worktree_diff` detecta archivos modificados y nuevos no rastreados junto a sus líneas añadidas/borradas en un worktree Git real.
- **CA-2 (`SubprocessChecker` para etapas `COMMAND`)**: `SubprocessChecker.run_commands` resuelve `"test_cmd"`, `"lint_cmd"` y `"e2e_cmd"` desde `FactoryConfig.commands`, omite `"N/A"`, ejecuta comandos literales en `cwd=workspace_dir`, y ante cualquier fallo devuelve `passed=False` con el `failure_summary` del comando fallido.
- **CA-3 (Camino Feliz End-to-End y Commit en Rama `factory/<task-id>`)**: `SddPipelineOrchestrator.run_task` ejecuta la secuencia completa de etapas activas (`spec -> build -> check -> code_audit -> consolidate -> risk_gate`), registra los 6 `step_runs` con acumulación de tokens/coste en SQLite, realiza commit de los archivos creados en la rama `factory/<task-id>` del worktree (dejando intacto el repo principal) y finaliza en `TaskStatus.COMPLETED` (si el diff es `LOW_RISK`) o `TaskStatus.AWAITING_APPROVAL` (si el diff es `HIGH_RISK`).
- **CA-4 (Bucles de Autocorrección, Escalado a `spec` y Tope `max_retries`)**: Si `check` falla o `code_audit` devuelve `VERDICT: REQUEST_CHANGES`, el orquestador retrocede a `on_failure_goto` (`build`) inyectando el feedback del fallo en el siguiente prompt del Builder; si `code_audit` devuelve `VERDICT: ESCALATE_SPEC`, retrocede a `on_escalate_goto` (`spec`); y si una etapa supera `stage.max_retries` fallos, la tarea pasa a `TaskStatus.FAILED`.
- **CA-5 (Guardarraíl de Inmutabilidad en Etapas `read_only=True`)**: Si un runner ejecutando una etapa con `read_only=True` (como `code_audit`) modifica, crea o elimina archivos en el worktree, el orquestador detecta la violación, revierte los archivos del worktree a su estado previo al turno de auditoría y trata el intento como fallo (`StageOutcome.FAILURE`) sin conservar los cambios ilegales.
- **CA-6 (Pausa `PAUSED_COOLDOWN` ante `429` y Reanudación Exacta)**: Si cualquier etapa `AGENT` devuelve `RunStatus.COOLDOWN`, el orquestador pausa la tarea en `TaskStatus.PAUSED_COOLDOWN` con `paused_from_stage` y `retry_after` sin perder el worktree. Al invocar `run_task` / `run_next_from_queue` cuando vence `retry_after`, la ejecución se reanuda directamente en `paused_from_stage` sin re-ejecutar las etapas anteriores ya completadas.
- **CA-7 (Subcomandos CLI `factory run`, `factory resume` y `factory logs`)**: `factory run` (con `--enqueue-only` y ejecución completa), `factory resume` (por `task_id` o reclamando de la cola con `--now`) y `factory logs <task_id>` funcionan vía CLI en formato tabla y `--json`, devolviendo código `0` en éxito/pausa/aprobación y `1` cuando la tarea termina en `FAILED` o no existe.

---

## 4. Identificación Preliminar de Seams

1. **Seam 1 (`evaluate_risk` + `inspect_worktree_diff` + `SubprocessChecker` + Snapshot Read-Only)**: evaluación determinista de riesgo, inspección de diffs y restauración de snapshots sobre worktrees Git reales en `tmp_path`, y ejecución de comandos de verificación reales con `SubprocessChecker`.
2. **Seam 2 (`SddPipelineOrchestrator` con `SqliteTaskStore` y `GitWorktreeManager` reales + `FakeAgentRunner`)**: pruebas de integración del motor completo sobre repos Git reales y SQLite WAL en `tmp_path` cubriendo camino feliz, autocorrección `check/audit -> build`, escalado `audit -> spec`, tope `max_retries -> FAILED`, reversión de violación `read_only`, pausa `429 -> PAUSED_COOLDOWN -> resume` y bloqueo `HIGH_RISK -> AWAITING_APPROVAL`.
3. **Seam 3 (`compass_factory.cli:app` — `factory run`, `factory resume`, `factory logs`)**: invocación CLI con `CliRunner` (usando binarios stub o `--enqueue-only`) verificando `--json`, tablas humanas y códigos de salida.
