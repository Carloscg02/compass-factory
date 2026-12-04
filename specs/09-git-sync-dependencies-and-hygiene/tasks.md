# Tasks — Spec 09: Sincronización Git Segura, Dependencias e Higiene (`09-git-sync-dependencies-and-hygiene`)

**Estado**: Implementado y Auditado (APPROVED)  
**Spec**: [spec.md](spec.md) · **Plan**: [plan.md](plan.md)

---

## Reglas de Ejecución para el Builder Subagent
- Seguir estrictamente el ciclo **RED -> GREEN -> REFACTOR** para cada tarea en orden secuencial.
- No dar una tarea por terminada hasta observar el fallo inicial en RED y el verde completo en GREEN/REFACTOR, registrando el resultado real en `Prueba Observada:`.
- Prohibido hardcodear rutas personales o secretos (Regla 4), prohibido usar `--force` o `rebase` en operaciones Git, y mantener `cli.py` como *thin client* (Regla 6).

---

### [x] Tarea 1 — Configuración Declarativa `GitSyncConfig`, Validación y Display CLI (`CA-1`)
- **Estado**: `[x]` Completada
- **Seam de Pruebas**: `tests/test_git_sync_config.py`
- **Archivos Objetivo**:
  - `src/compass_factory/core/models.py` (`GitSyncConfig`, `GitSyncResult`, `MergeSyncStatus`, `MergeSyncResult`, `PruneItem`, `PruneReport`, `FactoryConfig.git_sync`)
  - `src/compass_factory/adapters/config_loader.py` (`_parse_git_sync`, `_validate_git_sync_config`)
  - `src/compass_factory/cli.py` (`_render_config_tables`)
- **Pasos TDD**:
  1. **RED**: Crear `tests/test_git_sync_config.py` verificando defaults de `FactoryConfig.git_sync`, cascada global -> repo, render `git_sync.*` en `_render_config_tables`, y rechazos con `ConfigLoadError` (`git_sync` no dict, `remote` o `default_branch` vacío/con espacios/`..`/prefijo `-`, `max_conflict_resolve_attempts < 0` o bool/float, `prune_retention_days < 0` o bool/float, `conflict_resolver_role` vacío). Ejecutar `.venv/bin/pytest tests/test_git_sync_config.py` y confirmar FAIL.
  2. **GREEN**: Implementar modelos y parseo/validación en `models.py`, `config_loader.py` y `_render_config_tables`. Confirmar PASS en `tests/test_git_sync_config.py`.
  3. **REFACTOR**: Revisar reutilización de `_parse_strict_int` y helpers de validación; confirmar `pytest` + `ruff check`.
- **Prueba Observada:**
  - **RED**: `.venv/bin/pytest tests/test_git_sync_config.py` -> `ERROR collecting tests/test_git_sync_config.py` (`ImportError: cannot import name 'GitSyncConfig' from 'compass_factory.core.models'`), `1 error in 0.16s`.
  - **GREEN / REFACTOR**: `.venv/bin/pytest tests/test_git_sync_config.py` -> `27 passed in 0.19s`; `.venv/bin/pytest -q` -> `224 passed in 13.37s`; `.venv/bin/ruff check src tests` -> `All checks passed!`.

---

### [x] Tarea 2 — Sincronización y Merge Seguro en `GitWorktreeManager` (`CA-2`)
- **Estado**: `[x]` Completada
- **Seam de Pruebas**: `tests/test_git_sync_worktree.py`
- **Archivos Objetivo**:
  - `src/compass_factory/ports/worktree_manager.py` (`resolve_base_ref`, `merge_remote_default`, `complete_merge`, `abort_merge`, `is_worktree_dirty`, `prune_metadata`)
  - `src/compass_factory/adapters/git_worktree.py` (`WorktreeSyncError`, métodos anteriores, `_run_git(..., timeout_sec=...)`)
- **Pasos TDD**:
  1. **RED**: Crear `tests/test_git_sync_worktree.py` usando repositorios Git y remotos `--bare` reales en `tmp_path` cubriendo:
     - Repo sin remoto -> `resolve_base_ref` (`fetched=False`, fallback `HEAD`) y `merge_remote_default` (`SKIPPED_NO_REMOTE`).
     - Repo con remoto donde `origin/main` (y otro caso `origin/master`) avanzó -> `resolve_base_ref` hace fetch y retorna SHA de `origin/<branch>`; ref explícito se preserva.
     - `merge_remote_default`: `UP_TO_DATE`, `MERGED` con commit válido (con `-c user.name`/`user.email`), y `CONFLICT` retornando `conflicted_files`.
     - `complete_merge` rechaza con `WorktreeSyncError` si quedan marcadores (`<<<<<<< `, `>>>>>>> `, `=======`) o archivos unmerged, y comitea cuando está resuelto; `abort_merge` restaura árbol limpio sin `MERGE_HEAD`.
     - `is_worktree_dirty` y `prune_metadata`.
     - Confirmar FAIL esperado en `.venv/bin/pytest tests/test_git_sync_worktree.py`.
  2. **GREEN**: Implementar `WorktreeManagerPort` y `GitWorktreeManager` según `plan.md`. Confirmar PASS en `tests/test_git_sync_worktree.py`.
  3. **REFACTOR**: Verificar limpieza de helpers y timeouts; ejecutar `pytest` y `ruff check`.
- **Prueba Observada:**
  - **RED**: `.venv/bin/pytest tests/test_git_sync_worktree.py` -> `ERROR collecting tests/test_git_sync_worktree.py` (`ImportError: cannot import name 'WorktreeSyncError' from 'compass_factory.adapters.git_worktree'`), `1 error in 0.08s`.
  - **GREEN / REFACTOR**: `.venv/bin/pytest tests/test_git_sync_worktree.py` -> `5 passed in 0.44s`; `.venv/bin/pytest -q` -> `229 passed in 13.43s`; `.venv/bin/ruff check src tests` -> `All checks passed!`.

---

### [x] Tarea 3 — Orquestador Pre-Worktree, Pre-Push y Resolución Acotada de Conflictos (`CA-3`)
- **Estado**: `[x]` Completada
- **Seam de Pruebas**: `tests/test_orchestrator_git_sync.py`
- **Archivos Objetivo**:
  - `src/compass_factory/core/orchestrator.py` (`base_ref: str | None = None`, `_ensure_worktree`, `_sync_before_push`, `_maybe_auto_prune`, integración en `_finalize_completed`, `_run_gate_stage`, `approve_task`)
  - `src/compass_factory/core/worker.py` (`base_ref: str | None = None`)
  - `src/compass_factory/cli.py` (`--base-ref` por defecto `None` en `run`, `resume`, `worker`)
- **Pasos TDD**:
  1. **RED**: Crear `tests/test_orchestrator_git_sync.py` con remoto `--bare` real + fake runners/checkers cubriendo:
     - Nueva tarea sin `base_ref` explícito ramifica desde `origin/main` actualizado (`fetch_before_worktree=True`).
     - Avance remoto durante el build: pre-push merge automático (`MERGED`) registra `step_run(stage_id="git_sync", status="success")` antes de `deliver_pr` (sin `--force`).
     - Conflicto resuelto por `conflict_resolver_role` + paso de `StageKind.COMMAND` checks antes de `complete_merge` -> éxito y `deliver_pr`.
     - Conflicto con `max_conflict_resolve_attempts=0`, fallo de checks o fallo de agente -> `abort_merge` (sin `MERGE_HEAD` ni `deliver_pr`), registro `step_run(stage_id="git_sync", status="failure")` y transición `FAILED` en `_finalize_completed` (warning en `HIGH_RISK` `_run_gate_stage`, `PrDeliveryError` en `approve_task`).
     - Conflicto en `COOLDOWN` -> `abort_merge` y `PAUSED_COOLDOWN`.
     - `auto_prune_after_complete=True` elimina worktree limpio al llegar a `COMPLETED`.
     - Confirmar FAIL esperado en `.venv/bin/pytest tests/test_orchestrator_git_sync.py`.
  2. **GREEN**: Implementar cambios en `orchestrator.py`, `worker.py` y `cli.py`. Confirmar PASS en `tests/test_orchestrator_git_sync.py` y regresión en suite existente.
  3. **REFACTOR**: Confirmar que `stage_id="git_sync"` no altera contadores de etapas y ejecutar `pytest` + `ruff check`.
- **Prueba Observada:**
  - **RED**: `.venv/bin/pytest tests/test_orchestrator_git_sync.py` -> `6 failed in 0.47s` (`assert 'HEAD' is None`, `FAILED == COMPLETED`, `DID NOT RAISE PrDeliveryError`, `COMPLETED == PAUSED_COOLDOWN`).
  - **GREEN / REFACTOR**: `.venv/bin/pytest tests/test_orchestrator_git_sync.py` -> `7 passed in 0.82s`; `.venv/bin/pytest -q` -> `236 passed in 15.11s`; `.venv/bin/ruff check src tests` -> `All checks passed!`.

---

### [x] Tarea 4 — Dependencias entre Tareas (`depends_on_task_id`) End-to-End (`CA-4`)
- **Estado**: `[x]` Completada
- **Seam de Pruebas**: `tests/test_task_dependencies.py`
- **Archivos Objetivo**:
  - `src/compass_factory/core/models.py` (`TaskRecord.depends_on_task_id`)
  - `src/compass_factory/core/fsm.py` (`InvalidDependencyError`, `DependencyNotMetError`)
  - `src/compass_factory/ports/task_store.py` (`create_task(..., depends_on_task_id=...)`, `list_dependent_tasks`)
  - `src/compass_factory/adapters/sqlite_store.py` (esquema + migración `PRAGMA table_info` + validaciones + `claim_next_runnable_task` con `LEFT JOIN`)
  - `src/compass_factory/core/orchestrator.py` (`enqueue_task`, guardia `_activate_task`, `_cascade_dependency_failure`)
  - `src/compass_factory/core/telegram_bot.py` (`/run [--depends-on]`, `/status`, `/logs`, `/help`)
  - `src/compass_factory/cli.py` (`--depends-on`, `_render_task_detail`)
- **Pasos TDD**:
  1. **RED**: Crear `tests/test_task_dependencies.py` cubriendo:
     - Migración idempotente desde DB SQLite sin columna `depends_on_task_id`.
     - Rechazos en `create_task`: auto-dependencia, padre ausente (`TaskNotFoundError`), padre ya `FAILED`/`CANCELLED`, y ciclos (`InvalidDependencyError`).
     - `claim_next_runnable_task` reclama tarea independiente `C` cuando `B` depende de `A` (`QUEUED`/`RUNNING`), y reclama `B` solo cuando `A` alcanza `COMPLETED`.
     - `run_task` directo sobre `B` bloqueada lanza `DependencyNotMetError` sin cambiar estado.
     - Transición de `A` a `FAILED` o `CANCELLED` falla transitivamente `B` y `D` (`B -> D`), grabando `step_run(stage_id="dependency_gate", status="failure")` y emitiendo `task_failed`.
     - CLI `factory run --depends-on` + `status`/`logs` y Telegram `/run <alias> --depends-on <id> <title>` + `/status`/`/logs`.
     - Confirmar FAIL esperado en `.venv/bin/pytest tests/test_task_dependencies.py`.
  2. **GREEN**: Implementar almacenamiento, orquestación, Telegram y CLI. Confirmar PASS en `tests/test_task_dependencies.py`.
  3. **REFACTOR**: Revisar atomicidad `BEGIN IMMEDIATE` y ejecutar `pytest` + `ruff check`.
- **Prueba Observada:**
  - **RED**: `.venv/bin/pytest tests/test_task_dependencies.py` -> `ERROR collecting tests/test_task_dependencies.py` (`ImportError: cannot import name 'DependencyNotMetError' from 'compass_factory.core.fsm'`), `1 error in 0.22s`.
  - **GREEN / REFACTOR**: `.venv/bin/pytest tests/test_task_dependencies.py` -> `5 passed in 0.32s`; `.venv/bin/pytest -q` -> `241 passed in 15.71s`; `.venv/bin/ruff check src tests` -> `All checks passed!`.

---

### [x] Tarea 5 — `WorktreeHygieneService` y Comando CLI `factory prune` (`CA-5`)
- **Estado**: `[x]` Completada
- **Seam de Pruebas**: `tests/test_worktree_hygiene_and_prune.py`
- **Archivos Objetivo**:
  - `src/compass_factory/core/hygiene.py` *(nuevo)* (`WorktreeHygieneService`)
  - `src/compass_factory/cli.py` (`prune_command`, `_render_prune_report`)
- **Pasos TDD**:
  1. **RED**: Crear `tests/test_worktree_hygiene_and_prune.py` con worktrees y tareas reales cubriendo:
     - Protección absoluta de tareas activas (`QUEUED`, `RUNNING`, `PAUSED_COOLDOWN`, `AWAITING_APPROVAL`) incluso con `retention_days=0`.
     - Omisión de terminales recientes vs poda de terminales expirados.
     - Protección de worktrees sucios (`COMPLETED`/`FAILED`) salvo `force_dirty=True` (cancelados sí se podan).
     - Protección de huérfanos salvo `include_orphans=True`.
     - `dry_run=True` reportando `would_prune` sin modificar disco ni ejecutar `prune_metadata`.
     - `delete_branches=True` borrando rama `factory/*`.
     - CLI `factory prune --json` y salida tabla Rich.
     - Confirmar FAIL esperado en `.venv/bin/pytest tests/test_worktree_hygiene_and_prune.py`.
  2. **GREEN**: Implementar `src/compass_factory/core/hygiene.py` y `prune_command` en `cli.py`. Confirmar PASS en `tests/test_worktree_hygiene_and_prune.py`.
  3. **REFACTOR**: Ejecutar verificación integral de la spec (`.venv/bin/pytest`, `.venv/bin/ruff check src tests`, `compass check --path .`).
- **Prueba Observada:**
  - **RED**: `.venv/bin/pytest tests/test_worktree_hygiene_and_prune.py` -> `ERROR collecting tests/test_worktree_hygiene_and_prune.py` (`ModuleNotFoundError: No module named 'compass_factory.core.hygiene'`), `1 error in 0.13s`.
  - **GREEN / REFACTOR**: `.venv/bin/pytest tests/test_worktree_hygiene_and_prune.py` -> `2 passed in 0.54s`; `.venv/bin/pytest` -> `243 passed in 16.04s`; `.venv/bin/ruff check src tests` -> `All checks passed!`; `compass check --path .` -> `=== COMPASS_CHECK_PASSED ===`.
