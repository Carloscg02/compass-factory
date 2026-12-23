# Módulo Vertical: `backlog-management` (`Spec 17`)

> **Spec de referencia**: [`specs/17-backlog-management/spec.md`](../../../specs/17-backlog-management/spec.md) · Ampliado en [`specs/33-vinculo-discovery-tarea-backlog/spec.md`](../../../specs/33-vinculo-discovery-tarea-backlog/spec.md) y [`specs/34-importacion-conserva-ediciones/spec.md`](../../../specs/34-importacion-conserva-ediciones/spec.md)  
> **Estado**: Spec 17, Spec 33 (`3.2a`, integrada en `master` local como `2f15928`) y Spec 34 (`3.2d`, integrada en `master` local como `aac9276`, sin push ni despliegue) auditadas `APPROVED`. Spec 34 verificada (`793 passed` Python tras fix menor `4c8b038`; frontend en `c7316be`: `115 passed` Vitest, `91 passed, 1 skipped` Playwright E2E, `check:tokens` 0 violaciones, `compass check` OK).

---

## 1. Capacidad Funcional
Gestión estructurada e híbrida de Backlog multi-repositorio integrada entre SQLite WAL (`factory.db`), `docs/brain/backlog.md`, `Discovery`, el pipeline SDD/ODD y el 4.º espacio **`Backlog`** de la PWA `kband`:

1. **Jerarquía `phase -> feature` (1 nivel) y Persistencia SQLite WAL**:
   - Ítems `FEATURE` independientes o agrupados bajo una `PHASE` padre con prioridad (`P0`..`P3`), estado (`OPEN`, `IN_DISCOVERY`, `QUEUED`, `DONE`, `ARCHIVED`), posición ordenable y requisitos completos en Markdown (`details_md`).
   - Migración idempotente de `backlog_items` (`ON DELETE CASCADE` e índice único parcial `(repo_alias, source_key)`) y columnas `discovery_sessions.{backlog_item_id, latest_split_json}`.
   - Sincronización automática del estado efectivo con la tarea vinculada (`COMPLETED -> DONE`, `CANCELLED -> OPEN`).
2. **Integración Bidireccional con `Discovery` y Desglose de Fases (`---BACKLOG_SPLIT---`)**:
   - **Backlog → Discovery**: `start_discovery_from_item` reutiliza sesiones `ACTIVE` existentes o inicia una nueva inyectando contexto de fase padre + `details_md` (con instrucciones de bloque `---BACKLOG_SPLIT---` si `kind == PHASE`).
   - **Discovery → Backlog**: `save_discovery_to_backlog` guarda el brief refinado de vuelta al ítem vinculado (o crea un ítem nuevo desde una sesión libre) para retomarlo en el futuro.
   - **Desglose asistido**: `parse_discovery_response_full` extrae `---BACKLOG_SPLIT---` con degradación segura ante YAML inválido y `apply_discovery_split` materializa las specs hijas ordenadas bajo la fase padre en 1 toque.
3. **Lanzamiento Directo a la Fábrica y Vínculo Atómico (`launch_item`, Spec 33)**:
   - Si ya existe una tarea vinculada y no está cancelada, o una sesión `CONFIRMED`, se bloquean el lanzamiento duplicado y el inicio de otra sesión Discovery (`start_discovery_from_item`). El estado del ítem se distingue del de la tarea; `FAILED` queda protegido ante importación y usa la [recuperación por etapa](task-retry.md) con el mismo `task_id`.
   - Compone el encargo completo mediante `core/backlog_link.py` (`compose_item_context_brief` con `Backlog Item ID`, `Source Key` y fase padre) y `compose_discovery_task_brief` cuando consume una sesión `ACTIVE`, encolando atómicamente en `create_task` (`BEGIN IMMEDIATE` con `origin_item`/`origin_session` y `allow_confirmed_reuse=False` en `launch_item`). `find_backlog_item_for_task` resuelve `backlog_item_id` en `GET /api/tasks/{id}`.
   - Reparación histórica conservadora: `plan_backlog_link` y `factory backlog repair-link <item-id> --db <path> [--apply]` diagnostican en seco con conexión SQLite `mode=ro` (traduciendo `sqlite3.Error` a `blocked`) y solo `--apply` restaura un vínculo recíproco e inequívoco en el mismo repositorio/alias sin inferir por título y conservando `DONE`/`ARCHIVED` e historial.
4. **Híbrido con `docs/brain/backlog.md`, Refresco Idempotente y CLI *Thin Client***:
   - Parser/render puro `core/backlog_markdown.py` con round-trip determinista e importación read-only idempotente (*anti-path-traversal*, sin escribir nunca en worktrees Git desde `factory serve`).
   - Ampliado en [`task-3267b81ade`](../../../odd/tasks/task-3267b81ade.md), Spec 33 y **Spec 34** (`3.2d`): `backlog_items` añade las columnas nullable `import_base_title`, `import_base_details_md` e `import_base_priority` (migración idempotente vía `PRAGMA table_info`). `core/backlog_import.py` (`reconcile_import_fields`) reconcilia campo a campo dentro de `BEGIN IMMEDIATE` en `update_backlog_item_from_import` sin pre-filtrar cambios con lecturas previas (y solo actualiza `parent_id` si `current.kind == BacklogItemKind.FEATURE`): preserva ediciones de `kband`/Discovery `ACTIVE`, actualiza cambios solo de Markdown, rellena la base en silencio si coinciden (sin tocar `updated_at`) y devuelve `BacklogImportConflict` (`source_key`, `item_id`, `title`, `fields`) si ambos cambiaron o falta base en fichas pre-migración. `BacklogImportReport` expone `conflicted` y `conflicts` sin hacer fallar CLI (`exit 0`, seguro para `scripts/release.py`), REST (`HTTP 200`, ocultando `import_base_*` en ítems) ni PWA (`BacklogView.tsx`, que ubica `"Importar backlog.md"` en la barra envolvente de filtros para evitar overflow en `375px`). Mantiene intactas las protecciones de estado (`QUEUED`, `RUNNING`, `PAUSED_COOLDOWN`, `AWAITING_APPROVAL`, `FAILED`), `parent_id`, alias, `_format_item_body` y `export_to_markdown`.
   - Subcomando `factory backlog list/add/show/remove/import/export/repair-link`.
5. **Control Center API + PWA `kband` (`web/src/features/backlog/*`)**:
   - Endpoints REST autenticados *fail-closed* (`/api/backlog/*`, `/discuss`, `/launch`, `/import`, `/api/discovery/sessions/{id}/save-backlog`, `/apply-split`), evento SSE `backlog_updated` (filtrado en `TelegramNotifier`) y 4.º espacio `Backlog` en `kband` siguiendo `docs/brain/design.md`. En Spec 33, `BacklogDetail` oculta `"Lanzar a fábrica"` y `"Discutir en Discovery"` si `discovery_status === "CONFIRMED"`, y renderiza el enlace a la fase padre como `<Link>` inline con ajuste de línea verificado en `375x812`.

---

## 2. Corte Vertical (Dominio → Puertos → Adaptadores → Frontend)
- **Dominio (`src/compass_factory/core/`)**: `models.py`, `backlog.py`, `backlog_import.py`, `backlog_link.py`, `backlog_markdown.py`, `discovery.py`.
- **Puertos (`src/compass_factory/ports/`)**: `backlog_store.py` (`BacklogStorePort`, `BacklogItemNotFoundError`), `discovery_store.py`, `task_store.py`.
- **Adaptadores y CLI (`src/compass_factory/`)**: `adapters/sqlite_store.py`, `adapters/web_api.py`, `adapters/notifiers.py`, `cli.py`.
- **Frontend (`web/src/`)**: `shell/spaces.ts`, `router.tsx`, `api/{types,endpoints,keys}.ts`, `realtime/{events,RealtimeProvider}.ts*`, `hooks/{useBacklog,useDiscovery}.ts`, `features/discovery/{LaunchConfigFields,LaunchSheet,SessionChat}.tsx`, `features/backlog/*`.
- **Tests**: `tests/test_backlog_{store_and_service,discovery_integration,markdown_and_cli,link_repair}.py`, `tests/test_web_api_backlog.py`, `tests/test_release_controller.py`, `web/tests/unit/{backlog,backlogShellAndRealtime,discovery,TaskRetry}.test.tsx`, `web/tests/e2e/{backlog,discovery}.spec.ts`.
