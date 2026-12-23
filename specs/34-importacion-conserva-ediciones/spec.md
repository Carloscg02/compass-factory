# Spec 34 · Conservar ediciones locales al importar `backlog.md`

Ficha `3.2d`, `importacion-conserva-ediciones`. Base integrada: `master` local tras fusionar `3.2a` (`codex/33-vinculo-discovery`).

## Problema
Reimportar el mismo `docs/brain/backlog.md` (manual o vía `scripts/release.py`) sobrescribe silenciosamente `title`, `details_md` y `priority` editados en `kband` o guardados desde una sesión de Discovery `ACTIVE`, porque `_is_import_status_protected` solo protege el estado.

## Criterios esenciales (binarios observables)

- **CA-1** · Importar dos veces el mismo `backlog.md` tras editar `title`/`details_md`/`priority` en la PWA (`update_item`) o guardar desde Discovery `ACTIVE` (`save_discovery_to_backlog`) conserva íntegros los valores locales (`updated == 0`, `conflicted == 0`). Vehículo: `new-seam-test`.
- **CA-2** · Una ficha sin editar en `kband` sigue recibiendo cambios de `title`, `details_md` y `priority` desde el Markdown y actualiza su base de importación (`import_base_*`). Vehículo: `new-seam-test`.
- **CA-3** · Ante un conflicto (ambos cambiaron y difieren, o ficha pre-migración sin base con valores distintos), no se pierde ninguna versión: se conserva `kband`, se informa `source_key` y `fields`, y el aviso se repite en cada importación hasta que ambas versiones coincidan. Vehículo: `new-seam-test`.
- **CA-4** · La comparación campo a campo ocurre íntegramente dentro de la transacción de escritura (`BEGIN IMMEDIATE`), sin pre-filtrar cambios con lecturas previas; una edición simultánea entre lectura e importación nunca se pierde. Vehículo: `new-seam-test`.
- **CA-5** · La migración SQLite que añade `import_base_title`, `import_base_details_md` e `import_base_priority` es idempotente y conserva todas las fichas existentes. Vehículo: `new-seam-test`.
- **CA-6** · CLI, API (`POST /api/backlog/import`) y PWA (`BacklogView`) muestran cuántas fichas tienen conflicto y cuáles son (clave y campos). Un conflicto nunca hace fallar la importación ni el despliegue (`exit 0` / HTTP `200`). Vehículo: `new-seam-test` y `visual-check`.
- **CA-7** · Se mantienen intactas las protecciones de estado, la fase padre (`parent_id`), la consolidación de alias, la equivalencia `_format_item_body` y `export_to_markdown`. Vehículo: `new-seam-test`.

## Registro de Cobertura Pendiente
- No se inspecciona ni modifica la base de producción; el análisis de posibles conflictos iniciales en producción se basa únicamente en el comportamiento de la migración sobre el historial conocido.
- Fuera de alcance: pantalla de comparación/fusión manual, escritura automática en `backlog.md` y cambios en el chat de Discovery. La resolución de conflictos se realiza editando la ficha en `kband` o el Markdown.
