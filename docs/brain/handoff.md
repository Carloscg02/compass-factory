# Handoff del Proyecto: `compass-factory`

- **Estado Actual**: **Fase 4 (`Specs 13–15`) COMPLETADA y AUDITADA (`VERDICT: APPROVED`)**. `pytest`: `363 passed`, `ruff check`: OK, `compass check`: OK, `web/` (`typecheck`, `lint`, `check:tokens` 67 archivos 0 violaciones, Vitest `36 passed`, Playwright E2E `59 passed, 1 skipped` incluyendo smoke real con `factory serve --static-dir web/dist`).
- **Ultima Tarea**: Cierre de **Spec 15 (`15-control-center-pwa-ui`)** — Control Center PWA con marca **`kband`**:
  - UI Design Gate cerrado en [`docs/brain/design.md`](design.md) (`precision-light` + negro puro OLED, tokens CSS en `@theme inline`, regla Anti-Carditis, `.num` tabular) y `e2e_cmd` activado con Playwright *Agent Eyes* en [`docs/brain/architecture.md`](architecture.md).
  - PWA completa en `web/`: shell modular de 3 espacios (`Atención`, `Discovery`, `Fábrica`), detalle (`Hilo`, `Diff` con scroll contenido, `Evidencias` PNG/MP4 `Range 206`) + compositor dual `/ask` vs `/feedback`, motor SSE con reconexión y cursores, iconos iOS/maskable y `vite-plugin-pwa`.
  - 3 ajustes backend heredados de Spec 14 resueltos con TDD: `serve_spa` (`404`/`405` JSON en `/api/*`), `_PathLockRegistry.hold()` refcounted y `GET /api/meta` (`list_workflows`).
- **Siguiente Paso**:
  1. Ejecutar el **rename mecánico del paquete Python (`compass-factory` → `kband-factory` / `kband`)** ahora que la PWA ya nace con identidad `kband`.
  2. (Opcional antes de desplegar en VPS ARM64) Ejecutar `npm --prefix web run build` limpio para excluir `_kitchen` (usado solo en `test:e2e`) y desplegar `factory serve --static-dir web/dist` tras Caddy (`docs/Caddyfile.example`).
- **Hallazgos Menores No Bloqueantes de Auditoría**: build `test:e2e` deja `_kitchen` en `web/dist` (rebuild limpio para prod); `TaskHeader` muestra coste/tokens/etapas/timestamp sin suma de duración total; `[NIT]` en `useTaskStream` reset y `isComposing` en `SessionChat`.
- **Bloqueos Activos**: Ninguno.
