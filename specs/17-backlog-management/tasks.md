# Tasks — Spec 17: Backlog Integrado (`17-backlog-management`)

**Spec**: [spec.md](spec.md) · **Plan**: [plan.md](plan.md)  
**Ciclo obligatorio**: `RED -> GREEN -> REFACTOR` + **Prueba Observada** en consola por tarea.

---

### [x] T1 — Modelos de Dominio, `BacklogStorePort`, SQLite WAL y `BacklogService` (`CA-1`, `CA-2`, `CA-3`)
- **Seam de Pruebas**: `tests/test_backlog_store_and_service.py`
- **Archivos Objetivo**: `src/compass_factory/core/models.py`, `src/compass_factory/ports/backlog_store.py`, `src/compass_factory/ports/discovery_store.py`, `src/compass_factory/adapters/sqlite_store.py`, `src/compass_factory/core/backlog.py`
- **Pasos TDD**:
  1. **RED**: Tests de migración idempotente desde Spec 16, CRUD `BacklogStorePort` (`ON DELETE CASCADE`, `find_by_source_key`), invariantes 1-nivel `phase -> feature`, `launch_item` (composición de `context_brief` padre+hijo + workflow/modelos/pausa/dependencias) y sincronización de `task_status`.
  2. **GREEN / REFACTOR**: Implementación en dominio, puerto y SQLite WAL.
- **Prueba Observada**:
  - `.venv/bin/pytest tests/test_backlog_store_and_service.py -q` -> `5 passed`; `.venv/bin/ruff check` -> `All checks passed!`.

---

### [x] T2 — Integración Bidireccional con `Discovery` y Desglose `---BACKLOG_SPLIT---` (`CA-4`, `CA-5`)
- **Seam de Pruebas**: `tests/test_backlog_discovery_integration.py`
- **Archivos Objetivo**: `src/compass_factory/core/discovery.py`, `src/compass_factory/core/backlog.py`
- **Pasos TDD**:
  1. **RED**: Tests de `start_discovery_from_item` (reutilización de sesión `ACTIVE` + prompt de fase), `parse_discovery_response` con `---BACKLOG_SPLIT---` válido/inválido, `save_discovery_to_backlog` y `apply_discovery_split`.
  2. **GREEN / REFACTOR**: Extensión retrocompatible de `DiscoveryService` y métodos en `BacklogService`.
- **Prueba Observada**:
  - `.venv/bin/pytest tests/test_backlog_discovery_integration.py -q` -> `3 passed`; `.venv/bin/ruff check` -> `All checks passed!`.

---

### [x] T3 — Parser/Render `docs/brain/backlog.md` y CLI `factory backlog` (`CA-6`, `CA-7`)
- **Seam de Pruebas**: `tests/test_backlog_markdown_and_cli.py`
- **Archivos Objetivo**: `src/compass_factory/core/backlog_markdown.py`, `src/compass_factory/core/backlog.py`, `src/compass_factory/cli.py`
- **Pasos TDD**:
  1. **RED**: Tests de round-trip `parse_backlog_markdown`/`render_backlog_markdown`, anti-path-traversal en `import_from_markdown` y CLI `factory backlog list/add/show/remove/import/export`.
  2. **GREEN / REFACTOR**: Parser puro sin I/O y subcomando *thin client* en `cli.py`.
- **Prueba Observada**:
  - `.venv/bin/pytest tests/test_backlog_markdown_and_cli.py -q` -> `4 passed`; `.venv/bin/ruff check` -> `All checks passed!`.

---

### [x] T4 — Endpoints REST `/api/backlog/*`, Discovery Save/Split y SSE `backlog_updated` (`CA-8`)
- **Seam de Pruebas**: `tests/test_web_api_backlog.py`
- **Archivos Objetivo**: `src/compass_factory/adapters/web_api.py`, `src/compass_factory/adapters/notifiers.py`, `src/compass_factory/cli.py`
- **Pasos TDD**:
  1. **RED**: Tests de auth *fail-closed* (`401`), CRUD `/api/backlog`, `/discuss`, `/launch`, `/import`, `/save-backlog`, `/apply-split`, SSE `backlog_updated` y filtrado en `TelegramNotifier`.
  2. **GREEN / REFACTOR**: Rutas en `web_api.py`, filtro `_FINE_GRAINED_EVENTS` en `notifiers.py` y cableado en `serve_command`.
- **Prueba Observada**:
  - `.venv/bin/pytest -q` -> `416 passed`; `.venv/bin/ruff check` -> `All checks passed!`.

---

### [x] T5 — Refactor `LaunchConfigFields`, Tipos API, Hooks, SSE y Espacio `Backlog` (`CA-9`, `CA-10`)
- **Seam de Pruebas**: `web/tests/unit/backlogShellAndRealtime.test.tsx`, `web/tests/unit/apiClient.test.ts`
- **Archivos Objetivo**: `web/src/api/{types,endpoints,keys}.ts`, `web/src/realtime/{events,RealtimeProvider}.ts*`, `web/src/hooks/{useBacklog,useDiscovery}.ts`, `web/src/features/discovery/{LaunchConfigFields,LaunchSheet}.tsx`, `web/src/shell/spaces.ts`, `web/src/router.tsx`
- **Pasos TDD**:
  1. **RED / GREEN / REFACTOR**: 4.º espacio `Backlog`, invalidación SSE `backlog_updated`, extracción de `LaunchConfigFields` reutilizable.
- **Prueba Observada**:
  - `npm --prefix web run typecheck && npm --prefix web run test` -> `0 errors`, `13 passed (13)`, `45 passed (45)`.

---

### [x] T6 — Vistas `BacklogView`, `BacklogList`, `BacklogDetail`, `BacklogItemSheet` y `BacklogLaunchSheet` (`CA-9`, `CA-10`)
- **Seam de Pruebas**: `web/tests/unit/backlog.test.tsx`
- **Archivos Objetivo**: `web/src/features/backlog/{backlogStatus.ts,BacklogView.tsx,BacklogList.tsx,BacklogDetail.tsx,BacklogItemSheet.tsx,BacklogLaunchSheet.tsx}`
- **Pasos TDD**:
  1. **RED / GREEN / REFACTOR**: 4 estados `QueryState`, Fases+hijos + Features independientes, filtros, CRUD, `Importar backlog.md`, `Discutir` y `Lanzar a fábrica` con `LaunchConfigFields` + `Depende de`.
- **Prueba Observada**:
  - `npm --prefix web run test && npm --prefix web run lint && npm --prefix web run check:tokens` -> `45 passed`, `0 errors`, `75 file(s) scanned, 0 violations`.

---

### [x] T7 — Integración en `SessionChat` (`Guardar en Backlog` + `Propuesta de desglose`) (`CA-10`)
- **Seam de Pruebas**: `web/tests/unit/discovery.test.tsx`
- **Archivos Objetivo**: `web/src/features/discovery/SessionChat.tsx`
- **Pasos TDD**:
  1. **RED / GREEN / REFACTOR**: Botón `Guardar en Backlog` en sesiones activas y sección `// PROPUESTA DE DESGLOSE` con `Crear N specs en Backlog`.
- **Prueba Observada**:
  - `npm --prefix web run test && npm --prefix web run check:tokens` -> `45 passed`, `0 violations`.

---

### [x] T8 — Verificación E2E *Agent Eyes* (Playwright) y Build Limpio (`CA-12`)
- **Seam de Pruebas**: `web/tests/e2e/backlog.spec.ts`
- **Archivos Objetivo**: `web/tests/e2e/backlog.spec.ts`, `web/tests/e2e/helpers/mockApi.ts`, `web/tests/e2e/shell.spec.ts`, `web/tests/e2e/discovery.spec.ts`
- **Pasos TDD**:
  1. **RED / GREEN / REFACTOR**: Flujo E2E completo `Backlog -> Discovery -> Guardar -> Lanzar`, `ariaSnapshot`, `0` overflow en `375x812`/`1280x800` y `0` errores de consola.
- **Prueba Observada**:
  - `npm --prefix web run test:e2e` -> `63 passed, 1 skipped`; `npm --prefix web run build` -> clean build.

---

### [x] T9 — Correcciones de Auditoría (`BacklogItemNotFoundError` hexagonal, DOM `ul > li` en `BacklogList` y `compass check`)
- **Seam de Pruebas**: `tests/test_backlog_store_and_service.py`, `web/tests/unit/backlog.test.tsx`, `compass check`
- **Archivos Objetivo**: `src/compass_factory/ports/backlog_store.py`, `src/compass_factory/core/backlog.py`, `src/compass_factory/adapters/sqlite_store.py`, `web/src/features/backlog/BacklogList.tsx`, `specs/17-backlog-management/tasks.md`
- **Pasos TDD**:
  1. **RED / GREEN / REFACTOR**:
     - Mover `BacklogItemNotFoundError` a `src/compass_factory/ports/backlog_store.py`, importarlo en `core/backlog.py` (cero imports de `adapters` en `core/`) y re-exportarlo desde `adapters/sqlite_store.py`.
     - Corregir `web/src/features/backlog/BacklogList.tsx` para evitar `ul > div > li` (usar `<Fragment>` con `<li>` hermanos dentro de `<RowList>`).
     - Ejecutar toda la suite + `compass check` + `npm --prefix web run build` y registrar **Prueba Observada**.
- **Prueba Observada**:
  - `.venv/bin/pytest -q` -> `417 passed, 1 warning in 37.13s`; `.venv/bin/ruff check` -> `All checks passed!`.
  - `npm --prefix web run typecheck && npm --prefix web run lint && npm --prefix web run check:tokens` -> `0 errors`, `75 file(s) scanned, 0 violations.`.
  - `npm --prefix web run test` -> `13 passed (13)`, `45 passed (45)`; `npm --prefix web run build` -> `✓ built in 427ms`; `npm --prefix web run test:e2e` -> `63 passed, 1 skipped (24.3s)`; `compass check` -> `=== COMPASS_CHECK_PASSED ===`.
