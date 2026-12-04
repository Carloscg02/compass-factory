# Spec 09: Sincronización Git Segura, Dependencias entre Tareas e Higiene de Worktrees (`09-git-sync-dependencies-and-hygiene`)

**Estado**: Implementado y Auditado (APPROVED)  
**Fase**: Fase 3 — Seguridad Operativa, Sincronización Remota y Operación Multi-Tarea (segundo bloque de la Fase 3 según `docs/PRODUCT_INTENT.md`, Decisión 9).  
**Base de Diseño**: `docs/PRODUCT_INTENT.md` (Sección 3.C — nunca `push --force` ni merge directo a `main`), `docs/brain/architecture.md` (Reglas 1–7) y `specs/08-docker-agent-runner/spec.md`.

---

## 1. Alcance Funcional

Dotar a `compass-factory` de sincronización segura con el repositorio remoto, secuenciación explícita de tareas dependientes y limpieza gobernada de worktrees obsoletos:

1. **Configuración Declarativa `git_sync` (`GitSyncConfig`)**:
   - Nuevo bloque tipado e inmutable `git_sync` en `FactoryConfig` resuelto en cascada mediante `CascadeConfigLoader`, validando parámetros en tiempo de carga y exponiéndolo en `factory config`.
2. **Sincronización Pre-Worktree (`git fetch` + Base Automática en `origin/<default_branch>`) y Merge Pre-Push Seguro (Cero `--force`)**:
   - Antes de crear un nuevo `git worktree`, `GitWorktreeManager` ejecuta `git fetch <remote> --prune` (si existe el remoto) y resuelve automáticamente `<remote>/<default_branch>` cuando `base_ref` no se especificó explícitamente (en lugar de ramificar desde un `HEAD` local desactualizado).
   - Antes de hacer `git push` / `gh pr create` en entrega remota (`_finalize_completed`, `_run_gate_stage`, `approve_task`), si `merge_before_push=true`, sincroniza el worktree mediante `git merge --no-edit <remote>/<default_branch>` (**nunca** `rebase`, **nunca** `--force`).
   - Ante conflictos de merge, delega en el rol configurado (`conflict_resolver_role`) un máximo acotado de intentos (`max_conflict_resolve_attempts`), re-ejecuta los checks deterministas antes de completar el commit de merge y, si falla o excede intentos, ejecuta `git merge --abort` dejando el worktree limpio sin empujar nada roto.
3. **Dependencias Explícitas entre Tareas (`depends_on_task_id`)**:
   - Nueva columna `depends_on_task_id` en SQLite (`tasks`) con migración idempotente, validación estricta de integridad (sin auto-dependencias, sin padres inexistentes/terminales fallidos, sin ciclos) y ordenamiento no bloqueante en `claim_next_runnable_task` (una tarea bloqueada nunca impide ejecutar tareas independientes posteriores).
   - Bloqueo de ejecución directa (`DependencyNotMetError`) y fallo en cascada transitivo si la tarea padre termina en `FAILED` o `CANCELLED`.
   - Exposición en CLI (`factory run --depends-on`, `factory status`, `factory logs`) y en Telegram (`/run <alias> [--depends-on <task_id>] <title>`, `/status`, `/logs`).
4. **Higiene Segura de Worktrees (`WorktreeHygieneService` y `factory prune`)**:
   - Nuevo servicio de dominio puro `WorktreeHygieneService` para podar worktrees terminales expirados respetando invariantes estrictas: nunca elimina worktrees de tareas activas (`QUEUED`, `RUNNING`, `PAUSED_COOLDOWN`, `AWAITING_APPROVAL`), protege worktrees sucios salvo `--force-dirty`, protege huérfanos salvo `--include-orphans`, soporta `--dry-run`, `--delete-branches`, `--older-than-days` y ejecuta `git worktree prune`.
   - Nuevo comando *thin client* `factory prune` (y opción `auto_prune_after_complete` en `git_sync`).

---

## 2. Fuera de Alcance (Non-Goals)

Queda explícitamente fuera de esta Spec 09:

- Perfiles declarativos de metodologías alternativas (`workflows/` con `odd` de Gentle AI) y selección remota de modelos/presets desde Telegram (corresponden a **Spec 10**).
- Loops de validación visual con Playwright / *Agent Eyes* y envío multimedia en Telegram (corresponde a **Spec 11**).
- Runners extra (`ClaudeCliRunner`, `CodexCliRunner`) y triggers desde GitHub Issues (corresponden a **Spec 12**).
- Reescritura de historia Git (`git rebase`, `git push --force`, `git push --force-with-lease`).

---

## 3. Criterios de Aceptación (`CA-1` a `CA-5`)

### `CA-1` — Configuración Declarativa `git_sync` y Validación en Carga
- **Dado** un `factory.yaml` sin sección `git_sync`, **cuando** `load_factory_config(...)` construye `FactoryConfig`, **entonces** `cfg.git_sync` toma valores seguros por defecto: `fetch_before_worktree=True`, `remote="origin"`, `default_branch=None`, `merge_before_push=True`, `max_conflict_resolve_attempts=1`, `conflict_resolver_role="builder"`, `auto_prune_after_complete=False`, `prune_retention_days=7`.
- **Dado** un `factory.yaml` con valores inválidos en `git_sync` (`git_sync` no mapeado, `remote` o `default_branch` vacío o inseguro con espacios/`..`/prefijo `-`, `max_conflict_resolve_attempts < 0` o booleano/float, `prune_retention_days < 0` o booleano/float, `conflict_resolver_role` vacío), **cuando** se carga la configuración, **entonces** `CascadeConfigLoader` lanza `ConfigLoadError` descriptivo; y `_render_config_tables` muestra la configuración efectiva `git_sync.*`.

### `CA-2` — Sincronización Git Segura (`resolve_base_ref`, `merge_remote_default`, `complete_merge`, `abort_merge`)
- **Dado** un repositorio sin remoto configurado para `<remote>`, **cuando** se invoca `resolve_base_ref` o `merge_remote_default`, **entonces** omiten `fetch` de forma segura (`fetched=False` / `MergeSyncStatus.SKIPPED_NO_REMOTE`) resolviendo `requested_base_ref` o `"HEAD"`.
- **Dado** un repositorio con remoto `<remote>` donde `origin/<default_branch>` ha avanzado, **cuando** `resolve_base_ref` se invoca con `requested_base_ref=None` (o `"AUTO"`) y `fetch=True`, **entonces** ejecuta `git fetch <remote> --prune`, detecta la rama por defecto (`default_branch` explícito -> `refs/remotes/<remote>/HEAD` -> `main` -> `master` -> rama actual) y devuelve el SHA actualizado de `<remote>/<default_branch>`. Si se pasa una referencia explícita distinta de `"AUTO"`, se respeta dicha referencia.
- **Dado** un worktree con cambios en rama `factory/<task_id>` mientras `<remote>/<default_branch>` avanzó en el remoto, **cuando** se invoca `merge_remote_default(...)`, **entonces**:
  - Devuelve `UP_TO_DATE` si ya es ancestro de `HEAD`.
  - Ejecuta `git -c user.name=... -c user.email=... merge --no-edit <remote>/<default_branch>` (nunca `rebase`, nunca `--force`).
  - Devuelve `MERGED` con el `commit_sha` si el merge es limpio.
  - Devuelve `CONFLICT` con la tupla ordenada de `conflicted_files` si hay conflictos (`git diff --name-only --diff-filter=U`).
- **Dado** un merge en conflicto, **cuando** se invoca `complete_merge(...)`, **entonces** exige cero archivos unmerged y cero marcadores de conflicto (`<<<<<<< `, `>>>>>>> `, `=======`) en los ficheros afectados antes de hacer `git add -A` y `git commit` (lanzando `WorktreeSyncError` si persisten); y `abort_merge(...)` ejecuta `git merge --abort` dejando el worktree limpio en el estado previo.

### `CA-3` — Orquestación Pre-Worktree, Pre-Push y Resolución Acotada de Conflictos
- **Dado** `run_task`, `run_next_from_queue`, `FactoryWorker` y CLI `run`/`resume`/`worker` con `base_ref=None` por defecto, **cuando** crean un worktree nuevo, **entonces** sincronizan con `resolve_base_ref` usando `config.git_sync` (usando `config.git_sync.default_branch or config.delivery.base_branch` como rama por defecto) y pasan el SHA resuelto tanto a `create_worktree` como a `RiskGate` (`effective_base_ref`).
- **Dado** un flujo con entrega PR habilitada (`_finalize_completed`, `_run_gate_stage`, `approve_task`) y `config.git_sync.merge_before_push=True`, **cuando** llega el momento de entregar PR, **entonces** ejecuta `_sync_before_push` antes de llamar a `PrDeliveryPort.deliver_pr`:
  - Si hay merge limpio (`MERGED`), registra `step_run(stage_id="git_sync", runner="git_sync", status="success")` y continúa con `deliver_pr`.
  - Si hay conflicto (`CONFLICT`), intenta resolver hasta `max_conflict_resolve_attempts` invocando el rol `conflict_resolver_role`:
    - Si el agente resuelve y pasan los checks deterministas habilitados (`StageKind.COMMAND`), ejecuta `complete_merge`, registra `step_run(stage_id="git_sync", status="success")` y continúa con `deliver_pr`.
    - Si el agente entra en `COOLDOWN` (en estados `RUNNING`), llama `abort_merge`, registra `step_run(stage_id="git_sync", status="cooldown")` y pausa la tarea en `PAUSED_COOLDOWN`. (En `approve_task`, aborta merge y lanza `PrDeliveryError` manteniendo `AWAITING_APPROVAL`).
    - Si `max_conflict_resolve_attempts == 0` o fallan los intentos/checks, llama `abort_merge` (sin dejar `MERGE_HEAD`), registra `step_run(stage_id="git_sync", status="failure")` y nunca llama a `deliver_pr` ni `--force`.
- **Dado** `config.git_sync.auto_prune_after_complete=True` y una tarea que alcanza `COMPLETED` con worktree limpio, **entonces** elimina el worktree en modo best-effort (`delete_branch=False`) sin fallar la tarea si la limpieza falla.

### `CA-4` — Dependencias entre Tareas (`depends_on_task_id`) End-to-End
- **Dado** una base de datos SQLite previa a Spec 09 sin columna `depends_on_task_id`, **cuando** `SqliteTaskStore.initialize()` se ejecuta, **entonces** añade `depends_on_task_id` de forma idempotente y crea `idx_tasks_depends_on`.
- **Dado** `create_task(..., depends_on_task_id=...)`, **entonces** rechaza dentro de `BEGIN IMMEDIATE` auto-dependencias (`InvalidDependencyError`), padres inexistentes (`TaskNotFoundError`), ciclos (`InvalidDependencyError`) y padres ya `FAILED` o `CANCELLED` (`InvalidDependencyError`).
- **Dado** una cola con tarea `B` dependiente de `A` (`QUEUED`/`RUNNING`) y tarea independiente `C` (`QUEUED`), **cuando** se invoca `claim_next_runnable_task()`, **entonces** reclama `C` sin sufrir *head-of-line blocking* y solo reclama `B` cuando `A` alcanza `COMPLETED`.
- **Dado** un intento directo de ejecutar `B` antes de que `A` esté `COMPLETED` (`run_task` / `factory resume`), **entonces** lanza `DependencyNotMetError` manteniendo intacto el estado de `B`.
- **Dado** que `A` pasa a `FAILED` o `CANCELLED`, **entonces** todas sus dependientes `QUEUED`/`PAUSED_COOLDOWN` pasan transitivamente a `FAILED` registrando `step_run(stage_id="dependency_gate", runner="dependency_gate", status="failure")` y emitiendo evento `task_failed`.
- **Dado** CLI (`factory run --depends-on <task_id>`, `status`, `logs`) y Telegram (`/run <alias> [--depends-on <task_id>] <title>`, `/status`, `/logs`), **entonces** aceptan y muestran `depends_on_task_id`.

### `CA-5` — Higiene Segura de Worktrees (`WorktreeHygieneService` y `factory prune`)
- **Dado** worktrees en disco correspondientes a tareas activas (`QUEUED`, `RUNNING`, `PAUSED_COOLDOWN`, `AWAITING_APPROVAL`), terminales recientes (`< retention_days`), terminales sucios (`COMPLETED`/`FAILED`), terminales expirados limpios, cancelados y huérfanos sin fila en SQLite, **cuando** `WorktreeHygieneService.prune(...)` o `factory prune` se ejecuta:
  - **Nunca** poda worktrees de tareas activas (ni siquiera con `retention_days=0`).
  - Omite terminales más recientes que `retention_days`.
  - Omite terminales sucios (`COMPLETED`/`FAILED`) salvo `force_dirty=True` (las tareas `CANCELLED` sí pueden podarse).
  - Omite huérfanos salvo `include_orphans=True` (respetando `force_dirty`).
  - Con `dry_run=True` no altera disco ni ramas (`action="would_prune"`).
  - Con `delete_branches=True` borra también la rama `factory/<task_id>`.
  - Ejecuta `prune_metadata(repo_path)` (`git worktree prune`) cuando `dry_run=False`.
  - `factory prune` expone opciones `--repo`, `--global-config`, `--db`, `--older-than-days`, `--delete-branches`, `--include-orphans`, `--force-dirty`, `--dry-run` y `--json` delegando al servicio de dominio.

---

## 4. Identificación Preliminar de Seams

1. **Seam 1 — Configuración `git_sync` (`tests/test_git_sync_config.py`)**: `GitSyncConfig`, `FactoryConfig.git_sync`, `CascadeConfigLoader` y `_render_config_tables`.
2. **Seam 2 — Sincronización y Merge Git Real (`tests/test_git_sync_worktree.py`)**: `WorktreeManagerPort` / `GitWorktreeManager` sobre repositorios Git locales reales y remotos `--bare` en `tmp_path`.
3. **Seam 3 — Orquestador Pre-Worktree, Pre-Push y Conflictos (`tests/test_orchestrator_git_sync.py`)**: `SddPipelineOrchestrator`, `FactoryWorker` y CLI con remoto `--bare` real y fake runners/checkers deterministas.
4. **Seam 4 — Cola con Dependencias y Cascada (`tests/test_task_dependencies.py`)**: `SqliteTaskStore` (migración + ciclo + claim), `SddPipelineOrchestrator` (guardia + cascada), `TelegramBotService` y `cli.py`.
5. **Seam 5 — Higiene y `factory prune` (`tests/test_worktree_hygiene_and_prune.py`)**: `WorktreeHygieneService` y comando CLI `factory prune`.
