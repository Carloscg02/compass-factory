# Plan · Spec 34 (`importacion-conserva-ediciones`)

## Alineación arquitectónica y ADR Gate
- Cumple ADR 0001 (hexagonal), ADR 0002 (SQLite WAL + puertos) y ADR 0003 (PWA `kband` + tokens de `docs/brain/design.md`).
- **Dominio puro**: nuevo módulo `src/compass_factory/core/backlog_import.py` sin I/O con `ImportFieldReconciliation` y `reconcile_import_fields` para aplicar la tabla de 5 casos campo a campo (`title`, `details_md`, `priority`), reutilizando `_format_item_body` de `core/backlog_markdown.py`.
- **Modelos (`core/models.py`)**: ampliar `BacklogItemRecord` con `import_base_title`, `import_base_details_md` e `import_base_priority` (`None` por defecto), añadir `BacklogImportConflict` y `BacklogImportItemResult`, y extender `BacklogImportReport` con `conflicts` y `conflicted`.
- **Puerto (`ports/backlog_store.py`)**: añadir kwargs opcionales `import_base_*` en `create_backlog_item` y cambiar el retorno de `update_backlog_item_from_import` a `BacklogImportItemResult`.
- **Adaptador SQLite (`adapters/sqlite_store.py`)**: columnas en `_SCHEMA_SQL` + migración idempotente vía `PRAGMA table_info(backlog_items)` + `ALTER TABLE`; reconciliación atómica dentro de `with self._connect(write=True)`; actualización silenciosa de base sin alterar `updated_at` cuando no hay cambios visibles.
- **Servicio (`core/backlog.py`)**: pasar siempre `repo_alias`, `title`, `details_md`, `priority` y `status` al store sin pre-filtrar con la lectura previa; poblar `import_base_*` al crear ítems importados; recopilar `BacklogImportConflict` sin bloquear la importación.
- **API, CLI y PWA**: ocultar `import_base_*` en `_serialize_backlog_item`; mostrar recuento y detalle de conflictos en `factory backlog import` (exit `0`) y `BacklogView.tsx` (tokens `precision-light`/dark, Anti-Carditis, `SignalLabel tone="attention"` y enlaces al detalle).

## Seams bajo prueba
- Seam de dominio/servicio/SQLite (`tests/test_backlog_store_and_service.py`): CA-1..CA-5 y CA-7 incluyendo carrera inyectada entre lectura y transacción y migración desde esquema sin columnas base.
- Seam CLI (`tests/test_backlog_markdown_and_cli.py`): CA-6 salida texto y `--json` con exit `0`.
- Seam REST (`tests/test_web_api_backlog.py`): CA-6 respuesta `200` con `conflicted`/`conflicts`.
- Seam UI (`web/tests/unit/backlog.test.tsx` + `web/tests/e2e/backlog.spec.ts`): CA-6 aviso, recuento, clave, campos, enlace al detalle, `ariaSnapshot` y 0 overflow en `375x812` y `1280x800`.
