# Relevo de vuelta · Fichas 3.2a y 3.2d integradas en `master` local

Contexto previo: la corrección de despliegue de `3.2` se integró como `83d78d1` (PR 8). En la VPS la ficha se importó como `DONE` y la sesión `CONFIRMED` apunta al intento histórico `FAILED`, aún sin vínculo directo en la ficha. **No se ha tocado producción, no se ha hecho `git push` y no se ha desplegado.**

## Estado de Git

- La rama por defecto del repositorio es **`master`** (no existe rama `main`).
- `origin/master`: `83d78d1` (sin cambios).
- `master` local: merge `aac9276` (adelantado respecto a `origin/master`, pendiente de este commit de documentación/relevo):
  - **`3.2a` · Spec 33** (`codex/33-vinculo-discovery`): commit `8b8845f`, merge `2f15928`.
  - **`3.2d` · Spec 34** (`spec-34/importacion-conserva-ediciones`): commit `c7316be` + fix menor `4c8b038`, merge `aac9276`.

## Resumen de lo entregado y auditorías

- **`3.2a` · [Spec 33](spec.md)** (`vinculo-discovery-tarea-backlog`) — **`VERDICT: APPROVED`** (R2, auditor independiente read-only `pro`):
  - Resueltos los 4 hallazgos del relevo anterior: **Fase** (bloqueo en confirm/API/UI y ocultación de lanzamiento), **Poda** (preservación de evidencia `CONFIRMED` necesaria para reintento/`repair-link` y limpieza de referencias colgantes), **Dos vías de lanzamiento** (encargo completo e idempotencia sin duplicados), y **Móvil `375x812`** (ajuste de línea del enlace de fase en `BacklogDetail`).
  - Bloqueo adicional del `[MAJOR]` R1: `start_discovery_from_item` y `BacklogDetail` impiden reiniciar Discovery sobre fichas con sesión `CONFIRMED` sin enlazar.
- **`3.2d` · [Spec 34](../34-importacion-conserva-ediciones/spec.md)** (`importacion-conserva-ediciones`) — **`VERDICT: APPROVED`** (auditor independiente read-only `pro`):
  - Columnas nullable `import_base_title`, `import_base_details_md` e `import_base_priority` con migración idempotente (`PRAGMA table_info` + `ALTER TABLE`).
  - Reconciliación pura de 3 vías (`src/compass_factory/core/backlog_import.py`) ejecutada dentro de `BEGIN IMMEDIATE` en `update_backlog_item_from_import`, sin pre-filtro sobre lecturas previas en `import_from_markdown`.
  - `BacklogImportReport` expone `conflicted` y `conflicts` sin bloquear CLI (`exit 0`, compatible con `scripts/release.py`), REST (`HTTP 200`, ocultando `import_base_*`) ni PWA (`BacklogView.tsx`, con `"Importar backlog.md"` en la barra envolvente de filtros para evitar overflow en `375px`).
- **Fix menor aplicado antes de integrar (`4c8b038`)**:
  - En `src/compass_factory/adapters/sqlite_store.py:2353` (`update_backlog_item_from_import`), `parent_id` solo se actualiza si `current.kind == BacklogItemKind.FEATURE` dentro de `BEGIN IMMEDIATE`, evitando asignar `parent_id` a una `PHASE` tras un cambio concurrente.
  - En `tests/test_backlog_store_and_service.py`: añadida `test_import_from_markdown_concurrent_feature_to_phase_never_assigns_parent_id` y aserciones de `updated_at` inmutable al rellenar la base en silencio en `test_import_from_markdown_migrates_legacy_table_without_base_columns`.

## Verificación ejecutada

- Tras el fix menor `4c8b038` (y base `c7316be` sin cambios de frontend):
  - `.venv/bin/ruff check`: `All checks passed!`
  - `.venv/bin/pytest`: **`793 passed, 1 warning`** (76.12s).
- Verificación completa previa en `c7316be` (frontend sin cambios desde entonces):
  - `npm --prefix web run test`: `19` ficheros, `115 passed`.
  - `npm --prefix web run typecheck && lint && check:tokens`: `0 errors`, `84 file(s) scanned, 0 violations`.
  - `npm --prefix web run test:e2e`: `91 passed, 1 skipped`.
- `tests/` y `web/tests/`: 0 líneas eliminadas respecto a la base.
- `compass check`: ejecutado tras actualizar este relevo y `docs/brain/` (verificado `COMPASS_CHECK_PASSED`).

## Decisiones pendientes para la sesión principal / operador

1. **Push y despliegue de `master` (`3.2a` + `3.2d`)**: revisar el diff respecto a `origin/master` (`83d78d1`) y decidir cuándo hacer `git push` / desplegar a la VPS. `scripts/release.py` importará `backlog.md` sin fallar ante conflictos.
2. **Qué esperar en la 1.ª importación tras desplegar**: toda ficha pre-migración (`import_base_* = NULL`) cuyo `title`, `details_md` o `priority` en la SQLite de producción difiera de `docs/brain/backlog.md` conservará el valor de `kband` y aparecerá como conflicto (aviso no bloqueante `exit 0` / `HTTP 200`, repetido hasta igualar ficha o Markdown). No se inspeccionó producción; revisar el informe tras desplegar.
3. **Reparación histórica de `3.2` (decisión separada)**: ejecutar primero en seco `factory backlog repair-link <item_id> --db <prod.db>` y solo usar `--apply` con aprobación del operador. **No relanzar `task-b78432e682`.**
4. **Siguiente ficha en el [orden de estabilización](../../docs/brain/ejecucion-bloques-3-4.md)**: **`3.1`** (`telemetria-fabrica-y-etiquetado-movil`).
