# Backlog — compass-factory

> Backlog operativo del proyecto en formato canónico compatible con `factory backlog import` / `export` y la vista **Backlog** de la PWA `kband`. Las ideas pospuestas sin compromiso viven en [`deferred.md`](deferred.md).

## Standalone Features

### [P1] CI/CD automático en GitHub Actions hacia la VPS [OPEN]
<!-- key: cicd-automatico-github-actions-vps -->
Al hacer push o merge a `master`:
1. Compilar `web/dist` (`npm --prefix web ci && npm --prefix web run build`) en el runner de GitHub Actions (la VPS no tiene Node.js instalado).
2. Sincronizar el código fuente + `web/dist` compilado a `/home/factory/src/compass-factory` (directorio de runtime sin `.git`, propiedad de `factory`) y actualizar `/home/factory/.venv` si cambia `pyproject.toml` (`uv pip install --python /home/factory/.venv/bin/python -e "/home/factory/src/compass-factory[web]"`).
3. Hacer `git pull --ff-only origin master` en `/home/factory/repos/compass-factory` (si el árbol está limpio) para mantener actualizado el repo objetivo de la fábrica.
4. Reiniciar `compass-serve.service`, `compass-worker.service` y `compass-telegram.service` y verificar `/api/health`.

### [P1] Sincronización automática de Discovery con origin [OPEN]
<!-- key: sync-automatica-discovery-origin -->
Ejecutar `git fetch` + `ff-only` de forma segura (cuando el árbol local esté limpio) antes de responder en `DiscoveryService`, igual que ya hace `GitWorktreeManager` en tareas.

### [P1] Reintento de tareas FAILED desde la etapa fallida [OPEN]
<!-- key: retry-tareas-failed-desde-etapa -->
Hoy `TaskStatus.FAILED` es terminal (`feedback` solo aplica a `AWAITING_APPROVAL`), por lo que un fallo externo recuperable al final del pipeline (p. ej. permisos/red en `pr_delivery` o `git_sync` dentro de `risk_gate`) impide reanudar la tarea desde `current_stage` conservando el worktree y los tokens ya invertidos.

Objetivo: añadir transición controlada `FAILED -> QUEUED` (`factory retry <task-id> [--stage <stage_id>]`, endpoint en Control Center API y botón "Reintentar" en la PWA y Telegram).

### [P1] Captura automática de evidencias visuales (COMPASS_ARTIFACTS_DIR) en tareas UI [OPEN]
<!-- key: captura-automatica-evidencias-visuales-ui -->
Problema observado (`task-41bae11485`): aunque la tarea modificó `TaskHeader.tsx` y pasó `test:e2e`, en `artifacts` solo se guardó `diff.patch` sin ninguna imagen por dos causas:
1. `ArtifactsConfig.scan_dirs` solo escanea en raíz (`test-results`, `playwright-report`, `artifacts`), pero el frontend en `web/` escribe en `web/test-results/`.
2. El prompt del `builder` no le indica usar `COMPASS_ARTIFACTS_DIR` para generar capturas de los cambios visuales nuevos.

Objetivo:
- Incluir `web/test-results` en `scan_dirs` (o vía `factory.yaml` del repo) y hacer que `agentEyes.ts` / Playwright exporte capturas a `process.env.COMPASS_ARTIFACTS_DIR` cuando esté definido.
- Instruir en el prompt de `implement`/`build` (cuando `e2e_cmd` esté activo y se toque UI) a añadir/actualizar un test E2E que guarde capturas de las vistas modificadas en `$COMPASS_ARTIFACTS_DIR` para verlas automáticamente en la pestaña **Evidencias** de la PWA.

### [P2] Revisión legible en la PWA (ThreadTab) [OPEN]
<!-- key: revision-legible-pwa-threadtab -->
Renderizar `step_runs.summary` en Markdown (como `/ask`) y evitar cortes bruscos de texto al revisar `explore`/`spec` desde el móvil.

### [P2] Duración total en TaskHeader y aislamiento de useTaskStream por taskId [DONE]
<!-- key: duracion-total-taskheader-aislamiento-stream -->
Sumar `duration_sec` de `stepRuns` en cabecera y limpiar el estado de consola al cambiar de tarea en vivo (integrado desde `origin/factory/task-41bae11485`).

### [P2] Empaquetado universal "clonar y listo" de dependencias en verify_docker [OPEN]
<!-- key: empaquetado-universal-dependencias-verify-docker -->
Separar limpiamente la **Capa 1** (herramientas de la fábrica: `compass-harness` instalable desde PyPI/Git, imagen base oficial con Playwright) de la **Capa 2** (dependencias propias de cada repo objetivo como `pyproject.toml` o `package-lock.json`, sin reconstruir imágenes a mano ni depender de overlays locales).

Ver análisis detallado en `docs/VERIFY_DEPENDENCY_PACKAGING.md`.

### [P1] Aislamiento de dependencias en verify (DockerChecker) por proyecto [DONE]
<!-- key: spec-16-isolated-docker-verify -->
Implementado en Spec 16 (`DockerChecker`, `VerifyDockerConfig`, `docker/Dockerfile.verify`, Docker Rootless dedicado en VPS).

### [P0] Backlog integrado, Fases/Specs y puerta a Discovery/Fábrica [DONE]
<!-- key: spec-17-backlog-management -->
Implementado en Spec 17 (`BacklogStorePort`, `BacklogService`, `docs/brain/backlog.md` import/export, CLI `factory backlog`, REST `/api/backlog/*`, 4.º espacio `Backlog` en PWA `kband` e integración bidireccional con `Discovery` y desglose `---BACKLOG_SPLIT---`).
