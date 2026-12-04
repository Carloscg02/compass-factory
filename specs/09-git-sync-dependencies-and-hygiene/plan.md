# Plan Técnico — Spec 09: Sincronización Git Segura, Dependencias e Higiene (`09-git-sync-dependencies-and-hygiene`)

**Spec**: [spec.md](spec.md)  
**Estado**: Implementado y Auditado (APPROVED)  

---

## 1. Alineación Arquitectónica y Puertas de Gobernanza

- **Arquitectura Hexagonal (`docs/brain/architecture.md`)**:
  - `src/compass_factory/core/models.py`: dataclasses inmutables (`GitSyncConfig`, `GitSyncResult`, `MergeSyncStatus`, `MergeSyncResult`, `PruneItem`, `PruneReport`) y campos opcionales en `FactoryConfig` / `TaskRecord` sin dependencias de `subprocess` ni SQLite.
  - `src/compass_factory/core/fsm.py`: excepciones de dominio `InvalidDependencyError(ValueError)` y `DependencyNotMetError(InvalidStateTransitionError)`.
  - `src/compass_factory/core/hygiene.py` *(nuevo)*: servicio puro de dominio `WorktreeHygieneService` dependiente únicamente de `TaskStorePort` y `WorktreeManagerPort`.
  - `src/compass_factory/ports/worktree_manager.py` y `src/compass_factory/ports/task_store.py`: extensión limpia de contratos públicos manteniendo compatibilidad hacia atrás.
  - `src/compass_factory/adapters/git_worktree.py`, `sqlite_store.py`, `config_loader.py`: implementaciones concretas usando Git real y SQLite WAL con `BEGIN IMMEDIATE`.
  - `src/compass_factory/cli.py`: *Thin Client* (`Regla 6`), añadiendo `--depends-on`, `base_ref: str | None = None`, display `git_sync` y comando `factory prune` delegando en `WorktreeHygieneService`.
- **ADR Gate (`docs/brain/decisions/index.md`)**:
  - Evaluado frente a `0001-initial-architecture.md` (Arquitectura Hexagonal, `git worktree`) y `0002-factory-architecture-and-pipeline.md` (Pipeline FSM de 2 niveles, SQLite WAL).
  - Ninguna decisión rompe ADRs existentes: se mantienen los 7 estados fijos de `TaskStatus`, las entregas son siempre en ramas `factory/<task-id>` sin `--force` ni `rebase`, y los pasos internos usan `stage_id="git_sync"` / `"dependency_gate"` para no contaminar contadores de etapas declarativas.
- **UI/Frontend Gate**:
  - `N/A` — Sin interfaz web; únicamente salida terminal CLI (`Rich`/`--json`) y comandos de texto Telegram.
- **Zero Personal Hardcoding (`Regla 4`)**:
  - Prohibidas rutas de usuario, URLs privadas, tokens o remotos fijos; la identidad Git de los commits de merge usa los mismos valores genéricos ya establecidos (`Compass Factory <factory@localhost>`).

---

## 2. Diseño Detallado por Componente

### 2.1. Modelos y Configuración `git_sync` (`core/models.py`, `adapters/config_loader.py`, `cli.py`)

En `src/compass_factory/core/models.py`:
- `MergeSyncStatus(StrEnum)`: `SKIPPED_NO_REMOTE`, `UP_TO_DATE`, `MERGED`, `CONFLICT`.
- `GitSyncConfig`:
  - `fetch_before_worktree: bool = True`
  - `remote: str = "origin"`
  - `default_branch: str | None = None`
  - `merge_before_push: bool = True`
  - `max_conflict_resolve_attempts: int = 1`
  - `conflict_resolver_role: str = "builder"`
  - `auto_prune_after_complete: bool = False`
  - `prune_retention_days: int = 7`
- `GitSyncResult`: `remote`, `target_ref`, `resolved_sha`, `fetched`, `default_branch`.
- `MergeSyncResult`: `status: MergeSyncStatus`, `target_ref`, `commit_sha: str | None = None`, `conflicted_files: tuple[str, ...] = ()`, `detail: str = ""`.
- `PruneItem`: `task_id: str | None`, `worktree_path: str`, `branch_name: str`, `action: str`, `reason: str`.
- `PruneReport`: `scanned: int`, `pruned: int`, `skipped: int`, `errors: int`, `dry_run: bool`, `items: tuple[PruneItem, ...]`.
- `FactoryConfig.git_sync: GitSyncConfig = field(default_factory=GitSyncConfig)`.
- `TaskRecord.depends_on_task_id: str | None = None`.

En `src/compass_factory/adapters/config_loader.py`:
- `_parse_git_sync(prev: GitSyncConfig, raw: Any) -> GitSyncConfig` y `_validate_git_sync_config(config: GitSyncConfig)`:
  - `git_sync` debe ser un mapping.
  - `remote`: string no vacío sin espacios, sin `..` y sin prefijo `-`.
  - `default_branch`: si no es `None`, string no vacío sin espacios, sin `..` y sin prefijo `-` (si en YAML viene `null`, se asigna `None`; si viene `""` o solo espacios, `ConfigLoadError`).
  - `max_conflict_resolve_attempts` y `prune_retention_days`: parseados con `_parse_strict_int` (rechaza `bool`/`float`), deben ser `>= 0`.
  - `conflict_resolver_role`: string no vacío.
- `_render_config_tables` en `cli.py`: añade filas `git_sync.fetch_before_worktree`, `git_sync.remote`, `git_sync.default_branch`, `git_sync.merge_before_push`, `git_sync.max_conflict_resolve_attempts`, `git_sync.conflict_resolver_role`, `git_sync.auto_prune_after_complete`, `git_sync.prune_retention_days`.

### 2.2. Sincronización Git en `GitWorktreeManager` (`ports/worktree_manager.py`, `adapters/git_worktree.py`)

- Nueva excepción `WorktreeSyncError(WorktreeError)`.
- `_run_git(repo_path: Path, args: list[str], *, timeout_sec: int | None = None)`: añade timeout opcional con traducción de `subprocess.TimeoutExpired` a `WorktreeSyncError`.
- `_validate_git_ref_token(value: str, label: str) -> str`: rechaza vacío, espacios, `..` o prefijo `-`.
- Métodos en `WorktreeManagerPort` y `GitWorktreeManager`:
  1. `resolve_base_ref(repo_path, requested_base_ref=None, remote="origin", default_branch=None, fetch=True, timeout_sec=120) -> GitSyncResult`:
     - Valida `repo_path` y tokens (`remote`, `default_branch`, `requested_base_ref`).
     - Comprueba si `remote` existe en `git remote`. Si no existe: no falla; resuelve `target = requested_base_ref` (si es distinto de `None` y `"AUTO"`) o `"HEAD"`, verifica con `git rev-parse --verify <target>^{commit}` y retorna `GitSyncResult(remote=remote, target_ref=target, resolved_sha=sha, fetched=False, default_branch=default_branch)`.
     - Si `remote` existe y `fetch=True`: ejecuta `git fetch <remote> --prune` (con `timeout_sec`); si falla, lanza `WorktreeSyncError`.
     - Detecta `resolved_default_branch`: `default_branch` explícito -> `git symbolic-ref --quiet refs/remotes/<remote>/HEAD` (extrayendo `<branch>` tras `refs/remotes/<remote>/`) -> `refs/remotes/<remote>/main` -> `refs/remotes/<remote>/master` -> `refs/remotes/<remote>/<current_branch>`.
     - Si `requested_base_ref` es `None` o `"AUTO"`: si existe `refs/remotes/<remote>/<resolved_default_branch>`, resuelve `<remote>/<resolved_default_branch>`; si no, fallback a `"HEAD"`.
     - Si `requested_base_ref` es explícito y distinto de `"AUTO"`, lo resuelve directamente.
  2. `merge_remote_default(worktree_path, remote="origin", default_branch=None, fetch=True, timeout_sec=120) -> MergeSyncResult`:
     - Si el remoto no existe o no hay rama remota válida, retorna `MergeSyncResult(status=MergeSyncStatus.SKIPPED_NO_REMOTE, target_ref=...)`.
     - Si `fetch=True`, ejecuta `git fetch <remote> --prune`.
     - Comprueba `git merge-base --is-ancestor <remote>/<branch> HEAD`: si exit code 0, retorna `UP_TO_DATE`.
     - Ejecuta `git -c user.name=Compass Factory -c user.email=factory@localhost merge --no-edit <remote>/<branch>`.
     - Si exit code 0: lee `git rev-parse HEAD` y retorna `MERGED`.
     - Si falla: consulta `git diff --name-only --diff-filter=U`. Si hay archivos unmerged, retorna `CONFLICT` con tupla ordenada `conflicted_files`. Si no hay archivos unmerged (error git inesperado), ejecuta `abort_merge` best-effort y lanza `WorktreeSyncError`.
  3. `complete_merge(worktree_path, conflicted_files=(), message=None) -> str`:
     - Verifica que `git diff --name-only --diff-filter=U` esté vacío.
     - Escanea todos los archivos en `conflicted_files` (y cualquier archivo modificado listado por `git status --porcelain` si hace falta) línea a línea buscando marcadores de conflicto (`line.startswith("<<<<<<< ")`, `line.startswith(">>>>>>> ")`, `line.strip() == "======="`). Si detecta alguno, lanza `WorktreeSyncError`.
     - Ejecuta `git add -A` (reseteando symlinks `.venv`/`node_modules`) y `git -c user.name=Compass Factory -c user.email=factory@localhost commit --no-edit` (o `-m message` si se provee). Devuelve nuevo SHA.
  4. `abort_merge(worktree_path) -> None`: ejecuta `git merge --abort` (best-effort sin propagar si no había merge activo, limpiando `MERGE_HEAD` si procede).
  5. `is_worktree_dirty(worktree_path) -> bool`: `bool(_run_git(resolved_wt, ["status", "--porcelain"]).stdout.strip())`.
  6. `prune_metadata(repo_path) -> None`: ejecuta `git worktree prune` validando error.

### 2.3. Orquestación Pre-Worktree, Pre-Push y Conflictos (`core/orchestrator.py`, `core/worker.py`, `cli.py`)

- `run_task`, `run_next_from_queue`, `FactoryWorker.run_once`, `FactoryWorker.run_loop` y CLI `run`/`resume`/`worker` cambian el valor por defecto de `base_ref` de `"HEAD"` a `None` (`base_ref: str | None = None`).
- En `SddPipelineOrchestrator._ensure_worktree(...) -> tuple[Path, str, str]`:
  - Si ya existe el worktree (caso resume / rerun): retorna `(existing_path, branch_name, base_ref if base_ref is not None else "HEAD")`.
  - Si hay que crear el worktree:
    - Resuelve `effective_default_branch = config.git_sync.default_branch or config.delivery.base_branch`.
    - Llama a `sync = self._worktree_manager.resolve_base_ref(repo_path=repo_path, requested_base_ref=base_ref, remote=config.git_sync.remote, default_branch=effective_default_branch, fetch=config.git_sync.fetch_before_worktree, timeout_sec=config.timeouts.command_timeout_sec)`.
    - Llama a `create_worktree(..., base_ref=sync.resolved_sha, ...)`.
    - Retorna `(created.worktree_path, created.branch_name, base_ref if base_ref is not None else sync.resolved_sha)`.
- Nuevo método `SddPipelineOrchestrator._sync_before_push(task, worktree_path, config, *, allow_cooldown_pause: bool) -> tuple[bool, TaskRecord | None, str | None]`:
  - Si `not config.git_sync.merge_before_push`: retorna `(True, None, None)`.
  - Llama a `merge_res = self._worktree_manager.merge_remote_default(...)`.
  - Si `merge_res.status in {SKIPPED_NO_REMOTE, UP_TO_DATE}`: retorna `(True, None, None)`.
  - Si `merge_res.status == MERGED`: registra `step_run(stage_id="git_sync", runner="git_sync", status="success", summary=f"Merged {merge_res.target_ref} ({merge_res.commit_sha or ''})")` y retorna `(True, None, None)`.
  - Si `merge_res.status == CONFLICT`:
    - Si `config.git_sync.max_conflict_resolve_attempts <= 0`: llama `abort_merge`, registra `step_run(stage_id="git_sync", runner="git_sync", status="failure", error=...)` y retorna `(False, None, err_msg)`.
    - Resuelve `runner, model = self._runner_registry.resolve_for_role(config.git_sync.conflict_resolver_role, config.roles)`.
    - Ejecuta hasta `max_conflict_resolve_attempts` intentos con prompt acotado detallando `merge_res.target_ref`, `merge_res.conflicted_files` y feedback de fallo previo:
      - Si `RunStatus.COOLDOWN`: llama `abort_merge`; registra `step_run(stage_id="git_sync", runner=runner.name, model=model, attempt=attempt, status="cooldown", error=reason)`. Si `allow_cooldown_pause`: llama `pause_for_cooldown` + `emit_notification("task_paused_cooldown")` y retorna `(False, paused, reason)`. Si no (`approve_task`): retorna `(False, None, reason)`.
      - Si `RunStatus.SUCCESS`: valida que no queden marcadores/unmerged llamando a un helper o validando antes de checks; ejecuta los stages `StageKind.COMMAND` habilitados en `config.stages` usando `self._checker.run_commands(...)`. Si todos pasan, llama `complete_merge(worktree_path, conflicted_files=merge_res.conflicted_files)`, registra `step_run(stage_id="git_sync", runner="git_sync", status="success", ...)` y retorna `(True, None, None)`. Si los checks fallan o `complete_merge` falla con `WorktreeSyncError`, sigue al siguiente intento con el feedback de error.
    - Si agota intentos: llama `abort_merge`, registra `step_run(stage_id="git_sync", runner="git_sync", status="failure", error=...)` y retorna `(False, None, err_msg)`.
- Puntos de integración de `_sync_before_push`:
  1. `_finalize_completed`: si `allow_cooldown_pause=True` y pausa en `PAUSED_COOLDOWN`, retorna `paused_task`; si falla sync, marca `FAILED`, emite `task_failed` y retorna `failed` sin invocar `deliver_pr`.
  2. `_run_gate_stage` (antes de Draft PR en `HIGH_RISK`): si pausa en `PAUSED_COOLDOWN`, retorna `(paused_task, False)`; si falla sync, omite `deliver_pr`, anexa `(PR delivery warning: ...)` al mensaje y transiciona a `AWAITING_APPROVAL`.
  3. `approve_task`: llama `_sync_before_push(..., allow_cooldown_pause=False)` antes de `deliver_pr`; si falla (incluido cooldown), lanza `PrDeliveryError` manteniendo el checkpoint `AWAITING_APPROVAL` intacto para reintento posterior.
- Auto-prune post-completado (`_maybe_auto_prune`): cuando `config.git_sync.auto_prune_after_complete` es `True` tras transicionar a `COMPLETED`, si `not is_worktree_dirty(worktree_path)`, invoca `remove_worktree(repo_path, worktree_path, delete_branch=False)` en `try/except Exception`.

### 2.4. Dependencias entre Tareas (`depends_on_task_id`) (`models.py`, `fsm.py`, `task_store.py`, `sqlite_store.py`, `orchestrator.py`, `telegram_bot.py`, `cli.py`)

- `SqliteTaskStore.initialize()`:
  - Añade `depends_on_task_id TEXT` en `_SCHEMA_SQL` y migración `ALTER TABLE tasks ADD COLUMN depends_on_task_id TEXT;` si falta antes de `CREATE INDEX IF NOT EXISTS idx_tasks_depends_on ON tasks (depends_on_task_id);`.
- `SqliteTaskStore.create_task(..., depends_on_task_id: str | None = None)`:
  - Normaliza y valida dentro de `BEGIN IMMEDIATE`:
    - Si `depends_on_task_id is not None`:
      - Si está vacío tras `.strip()` o igual a `task_id` -> `InvalidDependencyError`.
      - Busca padre en `tasks`; si no existe -> `TaskNotFoundError`.
      - Si `parent.status in {FAILED, CANCELLED}` -> `InvalidDependencyError`.
      - Recorre ancestros con `visited: set[str]` para descartar ciclos -> `InvalidDependencyError`.
- `SqliteTaskStore.claim_next_runnable_task`:
  - Consulta SQL con `LEFT JOIN tasks dep ON t.depends_on_task_id = dep.task_id` exigiendo `(t.depends_on_task_id IS NULL OR dep.status = 'COMPLETED')` tanto para `PAUSED_COOLDOWN` expirados como para `QUEUED` (orden FIFO evitando *head-of-line blocking*).
- `SqliteTaskStore.list_dependent_tasks(parent_task_id: str) -> list[TaskRecord]`.
- `SddPipelineOrchestrator`:
  - `enqueue_task(..., depends_on_task_id: str | None = None)`.
  - `_activate_task`: si `task.depends_on_task_id` no es `None`, consulta padre; si no existe o `parent.status != TaskStatus.COMPLETED`, lanza `DependencyNotMetError`.
  - `_cascade_dependency_failure(parent_task_id: str, reason: str)`: BFS sobre `list_dependent_tasks`; para cada dependiente en `{QUEUED, PAUSED_COOLDOWN}`, registra `step_run(stage_id="dependency_gate", runner="dependency_gate", status="failure", error=...)`, transiciona a `FAILED` y emite `task_failed`. Invocado en cada punto donde una tarea pase a `FAILED` o `CANCELLED` (`run_next_from_queue`, `run_task`, `_execute_stage_loop`, `_finalize_completed`, `cancel_task`).
- `TelegramBotService`:
  - `/run <alias> [--depends-on <task_id>] <title>` (parseando `--depends-on <id>` antes o después del alias).
  - `/status` y `/logs` muestran `depends_on=<id>` cuando aplica.
- `cli.py`:
  - `factory run --depends-on <task_id>` y visualización en `_render_task_detail`.

### 2.5. Higiene Segura (`core/hygiene.py`, `cli.py`)

- `WorktreeHygieneService(store: TaskStorePort, worktree_manager: WorktreeManagerPort)`:
  - `prune(repo_paths: Sequence[Path], *, retention_days: int = 7, dry_run: bool = False, delete_branches: bool = False, include_orphans: bool = False, force_dirty: bool = False, now: datetime | None = None) -> PruneReport`:
    - Valida `retention_days >= 0`.
    - Indexa tareas por `task_id` (`store.list_tasks(limit=10_000)`).
    - Estados activos protegidos invariablemente: `{QUEUED, RUNNING, PAUSED_COOLDOWN, AWAITING_APPROVAL}` -> `action="skipped"`, `reason="active_task"`.
    - Huérfanos (`task is None`): omitidos salvo `include_orphans=True`; si sucios y `not force_dirty`, omitidos (`dirty_worktree`).
    - Terminales (`COMPLETED`, `FAILED`, `CANCELLED`):
      - Si `retention_days > 0` y `updated_at >= now - timedelta(days=retention_days)` -> omitido (`within_retention`).
      - Si `task.status in {COMPLETED, FAILED}` y `is_worktree_dirty(wt.worktree_path)` y `not force_dirty` -> omitido (`dirty_worktree`).
    - Si pasa filtros: si `dry_run` -> registra `action="would_prune"`; si no -> `remove_worktree(repo_path, wt.worktree_path, delete_branch=delete_branches)` y registra `action="pruned"`.
    - Si `not dry_run` -> ejecuta `worktree_manager.prune_metadata(repo_path)`.
- `factory prune` en `cli.py`:
  - Opciones `--repo` (repetible o único, por defecto `.`), `--global-config`, `--db`, `--older-than-days`, `--delete-branches`, `--include-orphans`, `--force-dirty`, `--dry-run`, `--json`.

---

## 3. Seams de Verificación y Estrategia de Pruebas

1. **`tests/test_git_sync_config.py` (`CA-1`)**: defaults de `GitSyncConfig`, cascada YAML y rechazos de validación con `ConfigLoadError` + render en `_render_config_tables`.
2. **`tests/test_git_sync_worktree.py` (`CA-2`)**: repositorios Git reales con remoto `--bare`: fetch/resolución automática `origin/main` y `origin/master`, fallback sin remoto, merge limpio, detección de conflictos, `complete_merge` rechazando marcadores `<<<<<<<`/`=======`/`>>>>>>>` y `abort_merge` limpiando estado.
3. **`tests/test_orchestrator_git_sync.py` (`CA-3`)**: integración real del orquestador + remoto `--bare` cubriendo auto-base, merge pre-push limpio, resolución acotada de conflictos con runner + checks deterministas, fallo/agotamiento abortando sin push `--force`, cooldown en resolución, `max_conflict_resolve_attempts=0` y `auto_prune_after_complete=True`.
4. **`tests/test_task_dependencies.py` (`CA-4`)**: migración SQLite pre-Spec-09, validación de errores (ciclo/ausente/fallido/self), claim no bloqueante, desbloqueo tras `COMPLETED`, guardia `DependencyNotMetError`, cascada transitiva en `FAILED`/`CANCELLED`, CLI `--depends-on` y Telegram `/run --depends-on`.
5. **`tests/test_worktree_hygiene_and_prune.py` (`CA-5`)**: protección invariante de activas, retención temporal, protección de sucios, huérfanos, `--dry-run`, `--delete-branches`, `prune_metadata` y CLI `factory prune --json` / tabla.

---

## 4. Verificación Final de la Spec

1. `.venv/bin/pytest` -> suite completa en verde sin regresiones.
2. `.venv/bin/ruff check src tests` -> cero errores de estilo/lint.
3. `compass check --path .` -> `=== COMPASS_CHECK_PASSED ===`.
4. Auditoría independiente read-only (Subagent Auditor) -> `VERDICT: APPROVED`.
5. Consolidación en `docs/brain/` (`modules/git-sync-dependencies-and-hygiene.md`, `index.md`, `handoff.md` <= 30 líneas).
