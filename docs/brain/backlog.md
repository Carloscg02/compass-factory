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

### [P1] Sincronización automática de Discovery con origin [DONE]
<!-- key: sync-automatica-discovery-origin -->
Ejecutar `git fetch` + `ff-only` de forma segura (cuando el árbol local esté limpio) antes de responder en `DiscoveryService`, igual que ya hace `GitWorktreeManager` en tareas (integrado desde `origin/factory/task-99ef092bd1` / PR #2).

### [P1] Merge automático en GitHub al aprobar PR desde PWA/Telegram [OPEN]
<!-- key: merge-automatico-aprobar-pr-pwa -->
Problema observado en `task-99ef092bd1` (PR #2): al aprobar una tarea en `AWAITING_APPROVAL` dentro de `risk_gate` desde la PWA (o Telegram), `GhPrDelivery` solo pasa el Draft PR a `pr_ready` (Ready for review) y marca la tarea como `COMPLETED`, pero no realiza el merge en GitHub ni siquiera cuando el operador humano acaba de aprobar explícitamente.

Objetivo:
1. Revisar el flujo `human_governance -> pr_delivery` en `SddPipelineOrchestrator` y `GhPrDelivery` para que la aprobación humana explícita en `risk_gate` pueda ejecutar el merge de la PR en GitHub (p. ej. flag/configuración `merge_on_human_approval` o acción explícita "Aprobar y mergear" en PWA/Telegram), respetando checks de branch protection si existen.
2. Registrar el resultado (`merged` vs `pr_ready`) en `step_runs` y sincronizar el estado del ítem de backlog vinculado.

### [P1] Recuperar tareas FAILED sin perder el trabajo realizado [OPEN]
<!-- key: retry-tareas-failed-desde-etapa -->
Permitir reanudar una tarea fallida desde la etapa adecuada del workflow conservando su identidad, worktree y coste acumulado. Hoy FAILED es terminal y feedback solo acepta AWAITING_APPROVAL. En la tarea de CI/CD el motor terminó en FAILED tras tres auditorías y el backlog seguía mostrando QUEUED.

Criterios de aceptación propuestos
1. Mostrar el motivo, etapa, intentos, evidencias y cambios recuperables desde el backlog vinculado. Distinguir el estado de la tarea del estado del ítem. No lanzar otra tarea al reintentar.
2. Ofrecer una transición explícita y atómica FAILED → QUEUED mediante factory retry <task-id> [--stage <stage_id>], API, PWA y Telegram. Rechazar dobles envíos, dependencias incumplidas y etapas inválidas. Permitir posponer sin perder el trabajo.
3. Proponer destino según la causa. Si falla la entrega, reintentar solo la operación pendiente tras comprobar sus efectos previos. Tras una auditoría, permitir volver al constructor con el informe, revisar la spec o solicitar otra revisión independiente. Permitir cambiar runner/modelo por rol para esa tarea.
4. Preservar rama, cambios incluidos los archivos nuevos sin seguimiento, spec, plan, tareas, evidencias, historial, configuración y consumos. Registrar cada reanudación, quién la pidió y los cambios de modelo. Asignar un nuevo presupuesto de intentos sin borrar los anteriores. Mantener al auditor libre de informes previos.
5. Validar disponibilidad y correspondencia del worktree, revisión base y workflow. Si faltan o han divergido, explicar opciones sin sobrescribir cambios. Proteger el trabajo recuperable frente a la poda ordinaria. Invalidar evidencias afectadas por cambios y conservar los controles posteriores, sin duplicar commits, PR o entregas.
6. Probar SDD y ODD con fixtures de rechazo de auditoría, entrega interrumpida, worktree ausente, doble reintento y archivos nuevos. Usar el incidente de CI/CD como referencia sin modificar ni relanzar la tarea real.

### [P1] Resolver contexto operativo bajo demanda por proyecto y entorno [OPEN]
<!-- key: contexto-operativo-bajo-demanda -->
Consumir el contrato de contexto operativo de compass-harness desde la fábrica. En CI/CD el planificador asumió la URL de salud de la guía genérica. El servicio real escuchaba en otra interfaz. El worktree no incluía la información privada local. Hoy el contexto de decisión automático extrae hasta 2000 caracteres de arquitectura e índice de ADR.

Criterios de aceptación propuestos
1. Resolver por repositorio, entorno, tarea y etapa solo las fichas pertinentes desde el índice del cerebro. Alinear el formato con docs/brain/operational-context.md de compass-harness. Mantener compatibilidad con repos sin fichas.
2. Incorporar contexto en Discovery y antes de planificar en SDD (spec) u ODD (explore). Transmitir hechos relevantes al constructor y a cada auditoría limpia, sin informes previos ni contexto global permanente.
3. Combinar referencias versionadas, configuración operativa autorizada por instalación y observaciones de solo lectura permitidas. Registrar fuente, entorno, fecha y vigencia. No copiar PRIVATE_LOCAL.md, credenciales ni datos de otros proyectos a prompts, logs o Git. Limitar tamaño y explicar qué se omitió.
4. Ante datos necesarios ausentes, contradictorios o caducados, verificar con una fuente autorizada o pedir aclaración antes de fijar la spec. Un ejemplo de documentación nunca debe convertirse por defecto en un hecho de producción.
5. Probar con dos proyectos y entornos simulados, un endpoint documentado distinto del observado, un dato obsoleto y una tarea UI sin necesidad de infraestructura. Verificar selección, aislamiento, trazabilidad y límites de contexto en SDD y ODD. Consultar docs/brain/modules/operational-context.md.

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
