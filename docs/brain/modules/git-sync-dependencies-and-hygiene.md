# Módulo Vertical: `git-sync-dependencies-and-hygiene` (`Spec 09`)

> **Spec de referencia**: [`specs/09-git-sync-dependencies-and-hygiene/spec.md`](../../../specs/09-git-sync-dependencies-and-hygiene/spec.md)  
> **Estado**: Implementado, verificado (`243 passed` totales) y auditado (`VERDICT: APPROVED`).

---

## 1. Capacidad Funcional
Sincronización Git remota segura sin `--force` ni `rebase`, secuenciación explícita de tareas dependientes y limpieza gobernada de *worktrees* obsoletos:

1. **Base automática en `origin/<default_branch>` y Merge Pre-Push Seguro**: antes de crear un nuevo *worktree*, `GitWorktreeManager.resolve_base_ref` ejecuta `git fetch <remote> --prune` (si existe el remoto) y resuelve automáticamente `<remote>/<default_branch>` cuando no se fuerza `--base-ref`. Antes de cada entrega remota (`deliver_pr` en `_finalize_completed`, `_run_gate_stage` y `approve_task`), `merge_remote_default` sincroniza mediante `git merge --no-edit`; si hay conflicto, el orquestador delega hasta `max_conflict_resolve_attempts` al rol `conflict_resolver_role`, re-ejecuta las etapas `StageKind.COMMAND` habilitadas antes de `complete_merge` y ejecuta `abort_merge` ante fallo, cooldown o agotamiento de intentos.
2. **Dependencias entre Tareas (`depends_on_task_id`)**: persistencia con migración idempotente en SQLite WAL, validación transaccional anti-ciclos y anti-padres fallidos/ausentes, planificación sin *head-of-line blocking* en `claim_next_runnable_task`, guardia `DependencyNotMetError` en ejecución directa, cascada transitiva hacia `FAILED` (`stage_id="dependency_gate"`) y soporte en CLI (`--depends-on`) y Telegram (`/run --depends-on`).
3. **Higiene Segura (`WorktreeHygieneService` y `factory prune`)**: poda gobernada de *worktrees* terminales expirados con protección invariante sobre tareas activas (`QUEUED`, `RUNNING`, `PAUSED_COOLDOWN`, `AWAITING_APPROVAL`), protección de *worktrees* sucios de tareas `COMPLETED` y de todos los [recuperables en `FAILED`](task-retry.md), incluso limpios o aparcados (salvo `--force-dirty`), y de huérfanos (`include_orphans`), modo `--dry-run`, `--delete-branches`, `git worktree prune` y opción `auto_prune_after_complete`.

---

## 2. Corte Vertical (Dominio → Puertos → Adaptadores → CLI/Telegram)

1. **Dominio puro (`src/compass_factory/core/`)**:
   - [`models.py`](../../../src/compass_factory/core/models.py): `MergeSyncStatus`, `GitSyncConfig`, `GitSyncResult`, `MergeSyncResult`, `PruneItem`, `PruneReport`, `FactoryConfig.git_sync` y `TaskRecord.depends_on_task_id`.
   - [`fsm.py`](../../../src/compass_factory/core/fsm.py): excepciones `InvalidDependencyError` y `DependencyNotMetError`.
   - [`hygiene.py`](../../../src/compass_factory/core/hygiene.py): servicio puro `WorktreeHygieneService` operando sobre `TaskStorePort` y `WorktreeManagerPort`.
   - [`orchestrator.py`](../../../src/compass_factory/core/orchestrator.py): `base_ref: str | None = None`, `_ensure_worktree`, `_sync_before_push`, `_run_enabled_command_checks`, `_maybe_auto_prune`, guardia en `_activate_task` y `_cascade_dependency_failure`.
   - [`worker.py`](../../../src/compass_factory/core/worker.py) y [`telegram_bot.py`](../../../src/compass_factory/core/telegram_bot.py): propagación de `base_ref=None` y soporte `/run <alias> [--depends-on <task_id>] <title>`, `/status`, `/logs` y `/help`.
2. **Puertos (`src/compass_factory/ports/`)**:
   - [`worktree_manager.py`](../../../src/compass_factory/ports/worktree_manager.py): `WorktreeError`, `WorktreeSyncError`, `resolve_base_ref`, `merge_remote_default`, `complete_merge`, `abort_merge`, `is_worktree_dirty` y `prune_metadata`.
   - [`task_store.py`](../../../src/compass_factory/ports/task_store.py): `create_task(..., depends_on_task_id=...)` y `list_dependent_tasks`.
3. **Adaptadores y CLI (`src/compass_factory/`)**:
   - [`config_loader.py`](../../../src/compass_factory/adapters/config_loader.py): `_parse_git_sync` y `_validate_git_sync_config`.
   - [`git_worktree.py`](../../../src/compass_factory/adapters/git_worktree.py): implementación real de fetch, resolución `HEAD`/rama por defecto, `merge --no-edit`, verificación de marcadores `<<<<<<<`/`=======`/`>>>>>>>`, `abort_merge` y `prune_metadata`.
   - [`sqlite_store.py`](../../../src/compass_factory/adapters/sqlite_store.py): migración `PRAGMA table_info(tasks)` + índice `idx_tasks_depends_on`, validaciones `BEGIN IMMEDIATE` y `LEFT JOIN` no bloqueante.
   - [`cli.py`](../../../src/compass_factory/cli.py): `--base-ref` (`None`), `--depends-on`, tabla `git_sync.*` y comando *thin client* `factory prune`.

---

## 3. Suite de Pruebas (`tests/`)
- `tests/test_git_sync_config.py` (27 casos: defaults `GitSyncConfig`, cascada YAML, rechazos `ConfigLoadError` y render CLI).
- `tests/test_git_sync_worktree.py` (5 casos: repos Git y remotos `--bare` reales para `resolve_base_ref`, `merge_remote_default`, `complete_merge`, `abort_merge`, `is_worktree_dirty` y `prune_metadata`).
- `tests/test_orchestrator_git_sync.py` (7 casos: auto-base `origin/main`, merge pre-push, resolución acotada + checks `StageKind.COMMAND`, abort sin `--force`, cooldown en finalize/approve y `auto_prune_after_complete`).
- `tests/test_task_dependencies.py` (5 casos: migración pre-Spec-09, ciclos/validación, claim sin *head-of-line blocking*, `DependencyNotMetError`, cascada transitiva y CLI/Telegram).
- `tests/test_worktree_hygiene_and_prune.py` (2 casos: protección de activas/recientes/sucias/huérfanas, `--dry-run`, `--delete-branches` y CLI `factory prune --json`/tabla).
