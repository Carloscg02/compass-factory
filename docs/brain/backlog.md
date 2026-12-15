# Backlog — compass-factory

> Backlog operativo del proyecto en formato canónico compatible con `factory backlog import` / `export` y la vista **Backlog** de la PWA `kband`. Las ideas pospuestas sin compromiso viven en [`deferred.md`](deferred.md).

## Standalone Features

### [P1] CI/CD automático en GitHub Actions hacia la VPS [DONE]
<!-- key: cicd-automatico-github-actions-vps -->
GitHub Actions prueba los cambios y publica la PWA al actualizar master. El VPS instala la revisión aprobada en un directorio independiente, guarda SQLite, comprueba los tres servicios y los archivos servidos y recupera la versión previa si falla la activación. El clon de trabajo se adelanta solo si está limpio en master.

Primera entrega verificada en [cb5dca7](https://github.com/Carloscg02/compass-factory/actions/runs/49012094339). La tarea original `task-e5c1b3b7a6` conserva su fallo histórico. Ver [operación y rollback](../../deploy/README.md).

### [P1] Sincronización automática de Discovery con origin [DONE]
<!-- key: sync-automatica-discovery-origin -->
Ejecutar `git fetch` + `ff-only` de forma segura (cuando el árbol local esté limpio) antes de responder en `DiscoveryService`, igual que ya hace `GitWorktreeManager` en tareas (integrado desde `origin/factory/task-99ef092bd1` / PR #2).

### [P1] Merge automático en GitHub al aprobar PR desde PWA/Telegram [DONE]
<!-- key: merge-automatico-aprobar-pr-pwa -->
Implementado en Spec 26 (`26-merge-automatico-aprobar-pr-pwa`, auditada `APPROVED` en Neon): `DeliveryConfig.merge_on_human_approval` (default `False`), merge directo `gh pr merge` con fallback acotado a `--auto` si hay checks requeridos pendientes (propagando conflictos/errores como `PrDeliveryError`), overrides por superficie en PWA `kband` (`Aprobar y mergear` / `Solo aprobar`), Telegram (`approve_merge:` / `approve_only:` / `/approve --merge|--no-merge` / `/approve_merge`), CLI (`factory approve --merge/--no-merge`), REST `POST /api/tasks/{id}/approve` (`merge`) y sincronización inmediata del backlog a `DONE` (`BacklogService.sync_task_status`), bloqueando cualquier merge en checkpoints intermedios (`pause_after_spec`).

### [P1] Sincronizar contexto vivo entre consolidate, Discovery y Backlog SQLite [OPEN]
<!-- key: sincronizacion-contexto-discovery-backlog-consolidate -->
Resolver de raíz los tres desfases de contexto observados en producción tras el merge de la Spec 27 (`task-d2625d329a`, PR #5 `ded4056` y sesión `disc-e3604ffb`):
1. En ODD (`compass-odd`), `consolidate` corre **antes** de `risk_gate`/merge y escribió en `handoff.md` *«Pendiente confirmar verificación completa y merge de la PR»* (contradiciendo además el `verify` de `docker_checker` ya verde y sin marcar `[DONE]` en `docs/brain/backlog.md`), de modo que tras el merge quedó texto obsoleto en `master`.
2. Al preguntar después en `DiscoveryService`, el agente leyó ese `handoff.md` recién mergeado sin recibir el estado real de `tasks`/`backlog_items` en `factory.db` ni el `git log` reciente del repo ya sincronizado, afirmando que la PR seguía pendiente de merge cuando ya estaba mergeada.
3. `BacklogService.import_from_markdown` es *insert-only* (`skipped_existing` ignora ítems ya existentes) y no se refresca tras promocionar código en producción (`deploy/README.md` / `scripts/promote.py`), dejando títulos, descripciones y estados `[DONE]` desfasados en SQLite respecto a `docs/brain/backlog.md`.

**Contexto técnico y costuras de lanzamiento (`compass-odd` / SDD)**:
- **Capas afectadas**: `src/compass_factory/workflows/compass-odd.yaml` (instrucciones de etapa `consolidate`), `src/compass_factory/core/orchestrator.py` (inyección de resumen compacto de `VerificationEvidence` de `verify` y referencia de backlog si existe, sin reabrir etapas previas del Auditor), `src/compass_factory/ports/worktree_manager.py` y `src/compass_factory/adapters/git_worktree.py` (lectura read-only acotada de últimos commits `git log` en el repo), `src/compass_factory/core/discovery.py` (`DiscoveryService` / `build_discovery_prompt` para inyectar contexto vivo compacto read-only de `factory.db` y `git log`), `src/compass_factory/core/backlog.py` (`BacklogService.import_from_markdown`), `src/compass_factory/cli.py` (`factory backlog import`), `src/compass_factory/adapters/web_api.py` (`POST /api/backlog/import`) y documentación/hook seguro post-promote (`deploy/README.md` / `scripts/promote.py` si aplica).
- **Restricciones**: 0 llamadas LLM adicionales; 100 % retrocompatibilidad con `factory.db`, recibos y sesiones existentes; respetar arquitectura hexagonal (`Zero Personal Hardcoding`); nunca sobrescribir ni perder `item_id`, `task_id` histórico o ítems con tarea activa (`QUEUED`/`RUNNING`/`AWAITING_APPROVAL`) o en `IN_DISCOVERY`.

**Criterios observables**:
- **CA-1 · Consolidación post-verify sin afirmaciones pre-merge obsoletas**
  - **Criterio**: En `compass-odd.yaml` y `core/orchestrator.py`, la etapa `consolidate` recibe el resumen compacto de `VerificationEvidence` (resultado real de `verify`/`docker_checker`) y redacta `handoff.md` reflejando el cambio como entregado (sin afirmar «pendiente de mergear PR» ni contradecir `verify` verde), marcando `[DONE]` en `docs/brain/backlog.md` si el brief/contexto enlaza un `source_key` existente.
  - **Vehículo**: `new-seam-test` (`tests/test_consolidate_and_discovery_context.py`)
  - **Esencial**: `sí`
- **CA-2 · Verdad viva en `DiscoveryService` desde `factory.db` y `git log` (0 LLM extra)**
  - **Criterio**: `DiscoveryService` inyecta en `build_discovery_prompt` un bloque compacto y acotado read-only con los últimos commits de `origin/master` (`git log`) y el estado reciente de `tasks` y `backlog_items` de `factory.db` para ese repositorio, instruyendo explícitamente a priorizar esos hechos vivos sobre prosa potencialmente desfasada de `handoff.md` y manteniendo 0 llamadas LLM adicionales.
  - **Vehículo**: `new-seam-test` (`tests/test_consolidate_and_discovery_context.py`, `tests/test_discovery_service.py`)
  - **Esencial**: `sí`
- **CA-3 · Refresco idempotente y seguro en `BacklogService.import_from_markdown`**
  - **Criterio**: `BacklogService.import_from_markdown` (expuesto por `factory backlog import` y `POST /api/backlog/import`) actualiza de forma segura `title`, `details_md`, `priority`, `parent_id` y `status` de ítems existentes emparejados por `source_key` preservando `item_id` y `task_id` históricos, sin duplicar filas y omitiendo cambios de estado sobre ítems vinculados a una tarea activa (`QUEUED`, `RUNNING`, `AWAITING_APPROVAL`) o sesión `IN_DISCOVERY` activa.
  - **Vehículo**: `new-seam-test` (`tests/test_backlog_store_and_service.py`, `tests/test_web_api_backlog.py`)
  - **Esencial**: `sí`
- **CA-4 · Integridad hexagonal y cero regresiones**
  - **Criterio**: Las suites completas `pytest -q`, `ruff check src tests` y `compass check` pasan sin errores, sin dependencias de infraestructura en `core/` ni rutas o datos personales hardcodeados (`Zero Personal Hardcoding`).
  - **Vehículo**: `existing-test` (`pytest -q`, `ruff check src tests`, `compass check`)
  - **Esencial**: `sí`

### [P1] Resolver contexto operativo bajo demanda por proyecto y entorno [DONE]
<!-- key: contexto-operativo-bajo-demanda -->
Implementado en Spec 24 (`24-contexto-operativo-bajo-demanda`, auditada `APPROVED`): motor puro `core/operational_context.py` alineado con `compass-harness` (Spec 10), guarda UI anti-falsos-positivos, frontera global vs repo en `CascadeConfigLoader`, sondas saneadas `SubprocessOperationalProbe` con `cwd`/`HOME` neutros y timeout `<= 10 s` en Discovery, redacción anti-fugas y bloqueo `PRIVATE_LOCAL.md`, e integración en Discovery, SDD, ODD (`default-PROCEED`), Auditor limpio y `VerificationEvidence.operational_context`. Ver [ficha](modules/operational-context.md).

### [P1] Captura automática de evidencias visuales (COMPASS_ARTIFACTS_DIR) en tareas UI [DONE]
<!-- key: captura-automatica-evidencias-visuales-ui -->
Implementado en Spec 23 ([PR #4](https://github.com/Carloscg02/compass-factory/pull/4), `c4ffe93`): `smoke-real.spec.ts` sobre build limpio y servidor real, `captureMobileEvidence` acotado a etiquetas explícitas en `COMPASS_ARTIFACTS_DIR`, vinculación por SHA-256/`candidate_digest`/`build_digest` en recibo y API (`200`/`206`/`304`/`409`), e invalidación de evidencia desactualizada en `EvidenceTab`.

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

## Phase: [P1] Bloque 2 · Verificación por criterio, contraste de tests y Base-Red [OPEN]
<!-- key: phase-bloque-2-verificacion-criterio -->
Completar el cimiento portable de verificación por tarea y autonomía operativa real:
- **Ya completado y desplegado en producción (`master`)**: Specs 09–10 de `compass-harness`, **Spec 24** (`contexto-operativo-bajo-demanda`), **Spec 25** (`contrato-criterios-discovery-planificador`), **Spec 26** (`merge-automatico-aprobar-pr-pwa`, `bf630bd`) y **Spec 27** (`auditoria-tests-y-base-red`, `ded4056` / PR #5).
- **Única tarea pendiente de Bloque 2**: **Spec 28 (`retry-tareas-failed-desde-etapa`)**, lista para lanzar directamente desde la PWA `kband` sin dependencias previas.
- **Reglas transversales de Bloque 2**: 0 llamadas LLM adicionales, sin modelo juez permanente ni mutantes sintéticos por tarea, sin ampliar `Spec 22` a features puntuales, 100 % retrocompatibilidad con `factory.db` y recibos históricos, arquitectura hexagonal y `Zero Personal Hardcoding`.

### [P1] Contrato de criterios y vehículo en Discovery, SDD y ODD [DONE]
<!-- key: contrato-criterios-discovery-planificador -->
Implementado en Spec 25 (`25-contrato-criterios-discovery-planificador`, auditada `APPROVED` en Neon): vocabulario cerrado (`existing-test`, `new-seam-test`, `invariant:<id>`, `visual-check`, `manual-only`) e inyección determinista en `DiscoveryService`, `spec` (`sdd`) y `explore` (`odd`, `compass-odd`, `odd-no-rdd`) con 0 llamadas LLM extra, propagación a `build`/`implement` y Auditor limpio, preservación del handoff ODD, veto `auto_merge` en `RiskGate` por `manual-only` esencial o incidencias de validación, y persistencia retrocompatible en `VerificationEvidence.criteria`. Ver [ficha](modules/criteria-contract.md).

### [P1] Auditoría del diff de tests y comprobación Base-Red en shadow [DONE]
<!-- key: auditoria-tests-y-base-red -->
Implementado en Spec 27 (`task-d2625d329a`, [PR #5](https://github.com/Carloscg02/compass-factory/pull/5), `ded4056`): motor puro `core/base_red.py`, extracción de diff de tests y checkout aislado de `base_ref` en `GitWorktreeManager` (`ports/worktree_manager.py`), contraste del diff acotado de tests junto al contrato de criterios en el Auditor limpio existente (0 LLM extra), ejecución determinista *Base-Red* en `shadow` (`fail_then_pass`, `pass_then_pass`, `inconclusive`, `skipped`), persistencia retrocompatible en `VerificationEvidence.base_red` y visualización separada en Markdown PR, REST JSON y `BaseRedReceipt.tsx` (`EvidenceTab` de `kband`). Ver [ficha](modules/verification-harness-and-evidence-loop.md#4-auditoría-de-tests-y-base-red).

### [P1] Recuperar tareas FAILED sin perder el trabajo realizado [OPEN]
<!-- key: retry-tareas-failed-desde-etapa -->
**Spec 28 (`Bloque 2`, única tarea pendiente del bloque)** · Permitir reanudar una tarea `FAILED` desde la etapa adecuada del workflow conservando su identidad, rama, worktree, archivos nuevos sin seguimiento y coste acumulado. Hoy `FAILED` es terminal y `feedback` solo acepta `AWAITING_APPROVAL`. En la tarea histórica `task-e5c1b3b7a6` el motor terminó en `FAILED` tras tres auditorías y el backlog seguía mostrando `QUEUED`. La Spec 27 (`ded4056`) ya está mergeada en `master`, por lo que esta tarea puede lanzarse directamente.

**Contexto técnico y costuras de lanzamiento (SDD / `compass-odd`)**:
- **Capas afectadas**: `core/fsm.py` (`FAILED -> QUEUED`), `core/models.py`, `core/orchestrator.py` (reanudación selectiva, nuevo presupuesto sin borrar intentos ni contaminar al Auditor limpio), `core/hygiene.py` (proteger trabajo recuperable ante poda ordinaria), `core/backlog.py` (estado independiente ítem vs tarea), `adapters/sqlite_store.py`, `cli.py` (`factory retry <task-id> [--stage <stage_id>]`), `adapters/web_api.py`, `core/telegram_bot.py` y `web/` (PWA `kband`).
- **UI Design Gate (obligatorio para `web/`)**: leer `docs/brain/design.md` antes de editar `web/`, mantener `precision-light` + modo oscuro sin *carditis*, y verificar con `npm --prefix web run check:tokens`, Vitest y Playwright.
- **Restricciones**: 100 % retrocompatible con `factory.db` y recibos históricos; prohibido duplicar commits, PRs o entregas; respetar arquitectura hexagonal (`Zero Personal Hardcoding`); usar `task-e5c1b3b7a6` únicamente como referencia histórica en solo lectura sin modificarla ni relanzarla.

**Criterios observables**:
- **CA-1 · Diagnóstico recuperable y desacoplo tarea/backlog**
  - **Criterio**: Mostrar motivo, etapa fallida, intentos previos, evidencias y cambios recuperables desde la tarea y el ítem de backlog vinculado, distinguiendo el estado real de la tarea (`FAILED`) frente al del ítem sin abrir una nueva tarea duplicada al reintentar.
  - **Vehículo**: `new-seam-test` (`tests/test_task_retry.py`)
  - **Esencial**: `sí`
- **CA-2 · Transición atómica `FAILED -> QUEUED` en CLI, API, PWA y Telegram**
  - **Criterio**: Ofrecer `factory retry <task-id> [--stage <stage_id>]`, endpoint REST, acción en PWA `kband` y Telegram con transición atómica `FAILED -> QUEUED`, rechazando dobles envíos concurrentes, dependencias incumplidas o etapas inválidas y permitiendo posponer/aparcar el trabajo sin perderlo.
  - **Vehículo**: `new-seam-test` (`tests/test_task_retry.py`, `tests/test_web_api.py`)
  - **Esencial**: `sí`
- **CA-3 · Destino recomendado por causa y override por tarea**
  - **Criterio**: Proponer etapa destino según causa (si falla entrega, reintentar solo entrega pendiente tras comprobar efectos previos; tras auditoría, permitir volver al constructor con el informe, revisar `spec`/`explore` o pedir nueva auditoría independiente) y aceptar cambios puntuales de `runner`/`model` por rol para esa tarea.
  - **Vehículo**: `new-seam-test` (`tests/test_task_retry.py`)
  - **Esencial**: `sí`
- **CA-4 · Preservación integral de worktree, trazabilidad y presupuesto limpio**
  - **Criterio**: Conservar rama, worktree, archivos nuevos sin seguimiento, `spec`/`plan`/`tasks`, evidencias previas, historial y consumos; registrar solicitante, destino y overrides; asignar nuevo presupuesto de intentos sin borrar los anteriores ni inyectar informes previos en el Auditor limpio.
  - **Vehículo**: `new-seam-test` (`tests/test_task_retry.py`)
  - **Esencial**: `sí`
- **CA-5 · Validación de integridad, poda protegida, idempotencia y UI `kband`**
  - **Criterio**: Validar disponibilidad/correspondencia de worktree, revisión base y workflow explicando opciones sin sobrescribir cambios; proteger el worktree frente a poda ordinaria; invalidar evidencias afectadas conservando controles posteriores sin duplicar commits/PRs/entregas; renderizar el flujo de retry en `kband` cumpliendo `check:tokens`, Vitest y Playwright.
  - **Vehículo**: `visual-check` (`web/tests/e2e/smoke-real.spec.ts`, `npm --prefix web run check:tokens`)
  - **Esencial**: `sí`
- **CA-6 · Cobertura cruzada SDD y ODD sin regresiones**
  - **Criterio**: Validar SDD y ODD con fixtures de rechazo de auditoría, entrega interrumpida, worktree ausente, doble reintento y archivos sin seguimiento (manteniendo intacta `task-e5c1b3b7a6`), pasando la suite completa `pytest`, `ruff check src tests` y `compass check`.
  - **Vehículo**: `existing-test` (`pytest -q`, `ruff check src tests`, `compass check`)
  - **Esencial**: `sí`

## Phase: [P1] Bloque 3 · Motor de Auto-Merge graduado y Evals en producción [OPEN]
<!-- key: phase-bloque-3-automerge-y-evals-prod -->
Evolucionar `RiskGate` hacia el enrutamiento por carriles inspirado en Claude Code con calibración en modo sombra (`WOULD_AUTO_MERGE`) y telemetría real de escapes, reversiones y falsos bloqueos para subir el porcentaje de merge sin revisión humana con datos.

### [P1] Modo Sombra de Auto-Merge (WOULD_AUTO_MERGE) por cobertura y riesgo [OPEN]
<!-- key: automerge-graduado-modo-sombra -->
Ampliar `RiskGate` y la política declarativa por repo en `factory.yaml` para decidir carriles de entrega (`AUTO_MERGE`, `REVISIÓN_MÓVIL`, `BLOQUEO_HUMANO`) y calibrarlos primero en modo sombra sin riesgo.

Criterios de aceptación propuestos:
1. Exigir simultáneamente para `AUTO_MERGE`: carril de riesgo permitido por el repo (sin rutas protegidas ni `Anti-Gaming`), 100 % de criterios esenciales cubiertos por prueba real, checks y evidencia vigentes (`evidence_stale: false`) y Auditor independiente `APPROVED`.
2. Soportar modo sombra registrando en `factory.db` la decisión simulada (`WOULD_AUTO_MERGE` vs `NEEDS_HUMAN`) y sus motivos mientras el operador sigue aprobando manualmente.
3. Impedir siempre el `auto_merge` sobre reglas de gobernanza de la propia fábrica (`RiskGate`, `Anti-Gaming`, `compass check`, workflows de seguridad) y mantener compatibilidad con repos sin configuración extra.

### [P1] Telemetría de fábrica y etiquetado de fricción en 1 toque en kband [OPEN]
<!-- key: telemetria-fabrica-y-etiquetado-movil -->
Separar las métricas de mejora de la fábrica de las decisiones de cada PR y capturar la causa raíz real de las intervenciones humanas con coste 0 tokens.

Criterios de aceptación propuestos:
1. Añadir en la PWA `kband` (y API/CLI) un etiquetado opcional en 1 toque al aprobar tras rechazo, dar feedback, cancelar o marcar una reversión: `Faltó contexto`, `Test flojo`, `Auditor quisquilloso`, `Spec ambigua`, `Bug real` o `Riesgo aceptado`.
2. Exponer en `factory evals-report` y la vista **Fábrica** métricas por repo, workflow y preset de modelos: tasa de escape en `WOULD_AUTO_MERGE`, reversiones/parches a 7 días, falsos bloqueos y coste/tokens totales por tarea útil fusionada.
3. Distinguir tareas de intentos y conservar compatibilidad con tareas históricas en `factory.db`.

## Phase: [P2] Bloque 4 · Banco offline de tareas reales y automejora del Harness [OPEN]
<!-- key: phase-bloque-4-bench-y-automejora -->
Adaptar la recursión a nivel de arnés de Harness² (`arXiv:2610.14224`) de forma offline, determinista y compatible con presupuesto `10–20 €/mes`, sin recursión online por tarea ni auto-modificación sin aprobación humana.

### [P2] Banco congelado de tareas reales y comando factory bench [OPEN]
<!-- key: factory-bench-tareas-reales -->
Medir de forma reproducible si los cambios en prompts, skills, modelos o metodologías (`SDD` vs `ODD`) mejoran realmente la fábrica antes de desplegarlos.

Criterios de aceptación propuestos:
1. Definir un formato ligero en `evals/factory-bench/` para congelar 5–10 tareas reales históricas (de `compass-factory` y al menos un proyecto externo) como `(commit_base, brief, verificador_de_resultado)`.
2. Implementar `factory bench` offline en entornos desechables comparando dos configuraciones (p. ej. `SDD` vs `ODD`, modelo A vs modelo B o arnés viejo vs nuevo) sobre las mismas tareas.
3. Reportar tasa de resolución real (`pass^k`), coste y tokens por tarea resuelta, reintentos y rechazos del Auditor, sin tocar colas de producción ni credenciales reales.

### [P2] Ciclo offline de mejora recursiva del Harness (Propose-Probe-Compose) [OPEN]
<!-- key: mejora-recursiva-offline-harness -->
Cerrar el bucle de automejora a partir de fallos repetidos en `factory.db`, validando cada cambio con `factory bench` y propagando aprendizajes generales a cualquier producto vía `compass-harness`.

Criterios de aceptación propuestos:
1. Ante patrones repetidos en la telemetría de `factory.db`, generar un informe de diagnóstico con trazas anonimizadas y proponer una PR acotada sobre `compass-harness` (skills, plantillas, `compass check`) o `compass-factory` (prompts, workflows).
2. Ejecutar automáticamente `factory bench` contrastando arnés anterior vs candidato para demostrar mejora en resolución, autonomía o coste sin regresiones.
3. Exigir aprobación humana explícita para fusionar cualquier mejora sobre la propia fábrica o el arnés, permitiendo después propagar los cambios de `compass-harness` a otros repos mediante `compass update`.
