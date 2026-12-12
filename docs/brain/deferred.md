# Ideas Pospuestas / Diferidas (`deferred.md`)

> **Regla de lectura (O(1) bajo demanda)**: NO cargar este archivo en sesiones rutinarias. Consultar **únicamente** cuando el usuario pida explícitamente retomar o evaluar alguna idea archivada/pospuesta.

---

## 1. Holdout Scenarios (Pruebas Externas Invisibles al Builder)
- **Origen**: Exploración de *Verification Engineering* previa a la Spec 11 (2026-12-05; referencias StrongDM Software Factory / Addy Osmani).
- **Qué es**: Mantener una carpeta de escenarios de aceptación críticos **fuera del repositorio** (`holdout_dir` + `holdout_cmd` en `factory.yaml`, nunca montada durante `build` en `DockerAgentRunner`) ejecutada solo durante `check`/`verify` con feedback conductual saneado, para impedir que el Builder haga *overfitting* leyendo los tests del repo.
- **Por qué se pospone**: Requiere mantenimiento humano paralelo de tests fuera del Git del proyecto. Solo compensa en proyectos críticos de alto impacto o cuando se quiera operar `auto_merge_low_risk: true` con muy alta autonomía.
- **Cuándo retomarlo**: Cuando exista al menos un repositorio real de negocio crítico en producción operado por `compass-factory` donde los tests in-repo + Anti-Gaming + Auditor 4R no basten.

## 2. Checks Condicionales al Riesgo y Políticas de Bloqueo Estricto (`high_risk_checks` / `tampering_policy: block`)
- **Origen**: Diseño exploratorio de la Spec 11 (2026-12-05).
- **Qué es**: Añadir `extra_checks` / `high_risk_checks` declarativos (p. ej. *mutation testing* acotado al diff como `mutmut` solo en cambios `HIGH_RISK`, o *property-based testing* pesado) y un modo `tampering_policy: block` con escape hatch `--allow-check-edits`.
- **Por qué se pospone**: Evitar sobreingeniería y perillas de configuración prematuras antes de observar patrones reales de fallo en proyectos externos (Spec 12).
- **Cuándo retomarlo**: Si tras varias semanas de *dogfooding* en repos reales se detectan regresiones recurrentes que `test_cmd` + `lint_cmd` + `e2e_cmd` + Anti-Gaming (`HIGH_RISK`) + Auditor no atrapen.

---

## 3. Backlog Comprometido (A Realizar Seguro — Próximas Specs / Tareas)

> **Estado**: Confirmado por el usuario (2026-12-11) tras las primeras pruebas reales en VPS + iPhone PWA. A diferencia de las secciones 1–2, estos puntos **sí se van a implementar**.

1. **`[Completada en Spec 16]` Aislamiento de dependencias en `verify` (`DockerChecker`) por proyecto**:
   - Implementado en Spec 16 (`DockerChecker`, `VerifyDockerConfig`, `docker/Dockerfile.verify`, Docker Rootless dedicado en VPS).
2. **CI/CD automático en GitHub Actions hacia la VPS**:
   - Al hacer push/merge a `master`: compilar `web/dist`, sincronizar a `/home/factory/src/compass-factory`, actualizar `.venv`, hacer `git pull --ff-only` en `/home/factory/repos/compass-factory` y reiniciar `compass-worker` / `compass-serve`.
3. **Sincronización automática de `Discovery` con `origin`**:
   - Hacer `git fetch` + `ff-only` (de forma segura cuando el árbol local está limpio) antes de responder en `DiscoveryService`, igual que ya hace `GitWorktreeManager` en tareas.
4. **Revisión legible en la PWA (`ThreadTab`)**:
   - Renderizar `step_runs.summary` en Markdown (como `/ask`) y evitar cortes bruscos de texto al revisar `explore`/`spec` desde el móvil.
5. **Duración total en `TaskHeader` + aislamiento de `useTaskStream` por `taskId`**:
   - Sumar `duration_sec` de `stepRuns` en cabecera y limpiar el estado de consola al cambiar de tarea en vivo (la primera tarea real que falló en VPS por falta de `httpx`/`npm`).
6. **Backlog de ideas integrado (`compass-harness` + `factory` + vista visual en PWA)**:
   - Gestión estructurada de ideas/backlog integrada con el cerebro del proyecto y accesible visualmente desde la PWA para priorizar y lanzar directo a `Discovery`.
7. **Empaquetado universal "clonar y listo" de las dos capas de dependencias en `verify_docker`**:
   - Separar limpiamente la **Capa 1** (herramientas de la fábrica: `compass-harness` instalable desde PyPI/Git, imagen base oficial con Playwright) de la **Capa 2** (dependencias propias de cada repo objetivo como `pyproject.toml` o `package-lock.json`, sin reconstruir imágenes a mano ni depender de overlays locales).
   - Ver análisis detallado de opciones y criterio de diseño en [`docs/VERIFY_DEPENDENCY_PACKAGING.md`](../VERIFY_DEPENDENCY_PACKAGING.md).
8. **Reintento de tareas `FAILED` desde la etapa fallida (`factory retry` + botón en PWA/Telegram)**:
   - Hoy `TaskStatus.FAILED` es terminal (`feedback` solo aplica a `AWAITING_APPROVAL`), por lo que un fallo externo recuperable al final del pipeline (p. ej. permisos/red en `pr_delivery` o `git_sync` dentro de `risk_gate`) impide reanudar la tarea desde `current_stage` conservando el worktree y los tokens ya invertidos.
   - Objetivo: añadir transición controlada `FAILED -> QUEUED` (`factory retry <task-id> [--stage <stage_id>]`, endpoint en Control Center API y botón "Reintentar" en la PWA y Telegram).
9. **Captura automática de evidencias visuales (`COMPASS_ARTIFACTS_DIR`) en tareas UI**:
   - **Problema observado (`task-41bae11485`)**: aunque la tarea modificó `TaskHeader.tsx` y pasó `test:e2e`, en `artifacts` solo se guardó `diff.patch` sin ninguna imagen por dos causas: (1) `ArtifactsConfig.scan_dirs` solo escanea en raíz (`test-results`, `playwright-report`, `artifacts`), pero el frontend en `web/` escribe en `web/test-results/`; (2) el prompt del `builder` no le indica usar `COMPASS_ARTIFACTS_DIR` para generar capturas de los cambios visuales nuevos (el agente solo añadió tests unitarios en Vitest).
   - **Objetivo**: (a) incluir `web/test-results` en `scan_dirs` (o vía `factory.yaml` del repo) y hacer que `agentEyes.ts` / Playwright exporte capturas a `process.env.COMPASS_ARTIFACTS_DIR` cuando esté definido; (b) instruir en el prompt de `implement`/`build` (cuando `e2e_cmd` esté activo y se toque UI) a añadir/actualizar un test E2E que guarde capturas de las vistas modificadas en `$COMPASS_ARTIFACTS_DIR` para verlas automáticamente en la pestaña **Evidencias** de la PWA.
