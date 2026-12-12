# Handoff del Proyecto: `compass-factory`

- **Estado Actual**: **Spec 16 (`16-isolated-docker-verify`) COMPLETADA (`VERDICT: APPROVED`)** + mejora ODD `task-41bae11485` en la PWA `kband` (`web/`). `ruff check`: OK, `compass check`: OK.
- **Ultima Tarea (`task-41bae11485`)**: Duración total de etapas en `TaskHeader` y reseteo de consola SSE al cambiar de tarea:
  - `formatDurationSec` en `web/src/features/attention/time.ts` (maneja `<= 0`/no finitos, `< 60s`, `Xm YYs` y `Xh YYm` sin carry bugs) integrado en `TaskHeader.tsx` con `.num` y `<MetaSep />` sumando `stepRuns[*].duration_sec`.
  - `useTaskStream.ts` clavea buffer (`500` líneas / `200` eventos) y `streamStatus` por `taskId`, devolviendo arrays vacíos y estado `idle` de inmediato al cambiar `taskId` o deshabilitar el stream (sin `setState` síncrono en `useEffect`).
  - Tests unitarios en `web/tests/unit/TaskHeader.test.tsx` y `web/tests/unit/useTaskStream.test.tsx`.
- **Siguiente Paso**:
  1. Validar en vivo la ejecución de una tarea completa sobre `compass-factory` en la VPS ARM64 con `verify_docker` + Docker Rootless dedicado.
  2. Ejecutar el **rename mecánico del paquete Python (`compass-factory` → `kband-factory` / `kband`)** alineado con la PWA `kband`.
  3. Rebuild limpio de `web/dist` (`npm --prefix web run build`) sin `_kitchen` al desplegar cambios de `web/`.
- **Hallazgos Menores No Bloqueantes de Auditoría**: `[NIT]` consolidar `_cleanup_container` entre `DockerAgentRunner`/`DockerChecker` y validar path absoluto runtime en `artifacts_container_dir`.
- **Bloqueos Activos**: Ninguno.
