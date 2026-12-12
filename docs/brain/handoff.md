# Handoff del Proyecto: `compass-factory`

- **Estado Actual**: **Spec 17 (`17-backlog-management`) COMPLETADA y AUDITADA (`VERDICT: APPROVED`)**. `pytest`: `417 passed`, `ruff check`: OK, `web` (`typecheck`, `lint`, `check:tokens`): `0` violaciones, Vitest: `45 passed`, Playwright E2E (*Agent Eyes*): `63 passed, 1 skipped`, `web/dist` compilado, `compass check`: OK.
- **Última Tarea**: Implementación del sistema híbrido de Backlog (`factory.db` + `docs/brain/backlog.md`) integrado en CLI, Control Center API + SSE y PWA `kband`:
  - **Backend**: `BacklogStorePort` / `BacklogItemNotFoundError` (`ports/backlog_store.py`), migración idempotente SQLite WAL (`backlog_items` + `discovery_sessions.{backlog_item_id, latest_split_json}`), `BacklogService` (jerarquía `phase -> feature` de 1 nivel, `launch_item` con contexto padre+hijo y workflow/modelos/dependencias, `start_discovery_from_item`, `save_discovery_to_backlog`, `apply_discovery_split`), parser/render puro `core/backlog_markdown.py`, CLI `factory backlog` y endpoints REST `/api/backlog/*` + `/api/discovery/sessions/{id}/{save-backlog,apply-split}` + SSE `backlog_updated`.
  - **Frontend (`web/`)**: 4.º espacio **`Backlog`** (`Atención · Backlog · Discovery · Fábrica`), `LaunchConfigFields` compartido entre `Discovery` y `Backlog`, `BacklogView`/`BacklogList`/`BacklogDetail`/`BacklogItemSheet`/`BacklogLaunchSheet` (Anti-Carditis), botones `Guardar en Backlog` y `Crear N specs en Backlog` en `SessionChat`, y `docs/brain/backlog.md` migrado desde `deferred.md`.
- **Siguiente Paso**:
  1. Desplegar Spec 17 en la VPS ARM64 (pull + `web/dist` + reiniciar `compass-serve` / `compass-worker`) e importar `docs/brain/backlog.md` desde la vista **Backlog** de `kband`.
  2. Elegir el siguiente ítem del backlog directamente desde la PWA `kband` (p. ej. CI/CD automático a VPS, `factory retry` para tareas `FAILED`, o captura automática de evidencias UI).
  3. Ejecutar el rename mecánico del paquete Python (`compass-factory` → `kband-factory` / `kband`) cuando toque.
- **Bloqueos Activos**: Ninguno.
