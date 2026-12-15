# Módulo Vertical: `backlog-management` (`Spec 17`)

> **Spec de referencia**: [`specs/17-backlog-management/spec.md`](../../../specs/17-backlog-management/spec.md)  
> **Estado**: Implementado, verificado (`417 passed` Python, `45 passed` Vitest, `63 passed, 1 skipped` Playwright E2E, `check:tokens` 0 violaciones, `compass check` OK) y auditado en contexto limpio por Neon Medium (`VERDICT: APPROVED`).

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
3. **Lanzamiento Directo a la Fábrica (`launch_item`)**:
   - Si ya existe una tarea vinculada y no está cancelada, se bloquea el lanzamiento duplicado. El estado del ítem se distingue del de la tarea. Si esta figura en `FAILED`, usa la [recuperación por etapa](task-retry.md) con el mismo identificador.
   - Compone `context_brief` (fase padre + ítem) y encola vía `SddPipelineOrchestrator.enqueue_task` con selección de workflow (`sdd`/`odd`/etc.), preset de modelo, overrides por rol, `pause_after_spec` y `depends_on_task_id` (con auto-sugerencia de la tarea hermana previa en la PWA).
4. **Híbrido con `docs/brain/backlog.md` y CLI *Thin Client***:
   - Parser/render puro `core/backlog_markdown.py` con round-trip determinista e importación read-only idempotente (*anti-path-traversal*, sin escribir nunca en worktrees Git desde `factory serve`).
   - Subcomando `factory backlog list/add/show/remove/import/export`.
5. **Control Center API + PWA `kband` (`web/src/features/backlog/*`)**:
   - Endpoints REST autenticados *fail-closed* (`/api/backlog/*`, `/discuss`, `/launch`, `/import`, `/api/discovery/sessions/{id}/save-backlog`, `/apply-split`), evento SSE `backlog_updated` (filtrado en `TelegramNotifier`) y 4.º espacio `Backlog` en `kband` siguiendo `docs/brain/design.md` (Anti-Carditis, `LaunchConfigFields` compartido y Playwright *Agent Eyes*).

---

## 2. Corte Vertical (Dominio → Puertos → Adaptadores → Frontend)
- **Dominio (`src/compass_factory/core/`)**: `models.py`, `backlog.py`, `backlog_markdown.py`, `discovery.py`.
- **Puertos (`src/compass_factory/ports/`)**: `backlog_store.py` (`BacklogStorePort`, `BacklogItemNotFoundError`), `discovery_store.py`.
- **Adaptadores y CLI (`src/compass_factory/`)**: `adapters/sqlite_store.py`, `adapters/web_api.py`, `adapters/notifiers.py`, `cli.py`.
- **Frontend (`web/src/`)**: `shell/spaces.ts`, `router.tsx`, `api/{types,endpoints,keys}.ts`, `realtime/{events,RealtimeProvider}.ts*`, `hooks/{useBacklog,useDiscovery}.ts`, `features/discovery/{LaunchConfigFields,LaunchSheet,SessionChat}.tsx`, `features/backlog/*`.
- **Tests**: `tests/test_backlog_{store_and_service,discovery_integration,markdown_and_cli}.py`, `tests/test_web_api_backlog.py`, `web/tests/unit/{backlog,backlogShellAndRealtime,discovery}.test.tsx`, `web/tests/e2e/backlog.spec.ts`.
