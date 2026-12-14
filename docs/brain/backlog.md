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

### [P1] Merge automático en GitHub al aprobar PR desde PWA/Telegram [OPEN]
<!-- key: merge-automatico-aprobar-pr-pwa -->
Problema observado en `task-99ef092bd1` (PR #2): al aprobar una tarea en `AWAITING_APPROVAL` dentro de `risk_gate` desde la PWA (o Telegram), `GhPrDelivery` solo pasa el Draft PR a `pr_ready` (Ready for review) y marca la tarea como `COMPLETED`, pero no realiza el merge en GitHub ni siquiera cuando el operador humano acaba de aprobar explícitamente.

Objetivo:
1. Revisar el flujo `human_governance -> pr_delivery` en `SddPipelineOrchestrator` y `GhPrDelivery` para que la aprobación humana explícita en `risk_gate` pueda ejecutar el merge de la PR en GitHub (p. ej. flag/configuración `merge_on_human_approval` o acción explícita "Aprobar y mergear" en PWA/Telegram), respetando checks de branch protection si existen.
2. Registrar el resultado (`merged` vs `pr_ready`) en `step_runs` y sincronizar el estado del ítem de backlog vinculado.

### [P1] Recuperar tareas FAILED sin perder el trabajo realizado [OPEN]
<!-- key: retry-tareas-failed-desde-etapa -->
**Spec 27 (`Bloque 2`, paso 2 tras Spec 26)** · Permitir reanudar una tarea `FAILED` desde la etapa adecuada del workflow conservando su identidad, rama, worktree, archivos nuevos sin seguimiento y coste acumulado. Hoy `FAILED` es terminal y `feedback` solo acepta `AWAITING_APPROVAL`. En la tarea histórica `task-e5c1b3b7a6` el motor terminó en `FAILED` tras tres auditorías y el backlog seguía mostrando `QUEUED`.

**Contexto técnico y costuras de lanzamiento (SDD / `compass-odd`)**:
- **Capas afectadas**: `core/fsm.py` (`FAILED -> QUEUED`), `core/models.py`, `core/orchestrator.py` (reanudación selectiva, nuevo presupuesto sin borrar intentos ni contaminar al Auditor limpio), `core/hygiene.py` (proteger trabajo recuperable ante poda ordinaria), `core/backlog.py` (estado independiente ítem vs tarea), `adapters/sqlite_store.py`, `cli.py` (`factory retry <task-id> [--stage <stage_id>]`), `adapters/web_api.py`, `core/telegram_bot.py` y `web/` (PWA `kband`).
- **UI Design Gate (obligatorio para `web/`)**: leer `docs/brain/design.md` antes de editar `web/`, mantener `precision-light` + modo oscuro sin *carditis*, y verificar con `npm --prefix web run check:tokens`, Vitest y Playwright.
- **Restricciones**: 100 % retrocompatible con `factory.db` y recibos históricos; prohibido duplicar commits, PRs o entregas; respetar arquitectura hexagonal (`Zero Personal Hardcoding`); usar `task-e5c1b3b7a6` únicamente como referencia histórica en solo lectura sin modificarla ni relanzarla. **Orden recomendado**: lanzar después de `auditoria-tests-y-base-red` (o con `depends_on_task_id` hacia Spec 26) porque ambas tocan `orchestrator.py` y `web/`.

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
- **Ya integrado en `compass-harness` (`3abfaa8`) y `compass-factory` (`f9c6602`, `b6cb477`)**: Specs 09–10 de `compass-harness`, **Spec 24** (`contexto-operativo-bajo-demanda`) y **Spec 25** (`contrato-criterios-discovery-planificador`).
- **Pendiente de lanzar desde la PWA (`Paso 1 -> Paso 2`)**:
  - **Paso 1 (`auditoria-tests-y-base-red`, Spec 26)**: contraste de diff de tests en Auditor limpio + *Base-Red* determinista en `shadow` + `EvidenceTab`.
  - **Paso 2 (`retry-tareas-failed-desde-etapa`, Spec 27)**: recuperación atómica `FAILED -> QUEUED` en CLI/API/PWA/Telegram (encadenar tras Spec 26 o con `depends_on_task_id` porque ambas tocan `orchestrator.py` y `web/`).
- **Reglas transversales de Bloque 2**: 0 llamadas LLM adicionales, sin modelo juez permanente ni mutantes sintéticos por tarea, sin ampliar `Spec 22` a features puntuales, 100 % retrocompatibilidad con `factory.db` y recibos históricos, arquitectura hexagonal y `Zero Personal Hardcoding`.

### [P1] Contrato de criterios y vehículo en Discovery, SDD y ODD [DONE]
<!-- key: contrato-criterios-discovery-planificador -->
Implementado en Spec 25 (`25-contrato-criterios-discovery-planificador`, auditada `APPROVED` en Neon): vocabulario cerrado (`existing-test`, `new-seam-test`, `invariant:<id>`, `visual-check`, `manual-only`) e inyección determinista en `DiscoveryService`, `spec` (`sdd`) y `explore` (`odd`, `compass-odd`, `odd-no-rdd`) con 0 llamadas LLM extra, propagación a `build`/`implement` y Auditor limpio, preservación del handoff ODD, veto `auto_merge` en `RiskGate` por `manual-only` esencial o incidencias de validación, y persistencia retrocompatible en `VerificationEvidence.criteria`. Ver [ficha](modules/criteria-contract.md).

### [P1] Auditoría del diff de tests y comprobación Base-Red en shadow [OPEN]
<!-- key: auditoria-tests-y-base-red -->
**Spec 26 (`Bloque 2`, paso 1 inmediato)** · Verificar que los tests añadidos por el implementador demuestran realmente los criterios comprometidos en costuras públicas sin añadir un modelo juez permanente ni mutantes sintéticos por tarea.

**Contexto técnico y costuras de lanzamiento (SDD / `compass-odd`)**:
- **Capas afectadas**: `core/models.py` (extensión retrocompatible de `VerificationEvidence` con resultado `BaseRedReceipt`/`base_red`), `core/verification.py` (serialización, resumen y sección separada en `format_pr_evidence_markdown`), `core/criteria.py` / nuevo módulo puro `core/base_red.py` (clasificación `fail_then_pass`, `pass_then_pass`, `inconclusive`, `skipped` y extracción de diff de tests), `ports/worktree_manager.py` + `adapters/git_worktree.py` (extracto acotado de diff de tests y checkout aislado/efímero de `base_ref` aplicando solo cambios de tests sin ensuciar el worktree candidato), `core/orchestrator.py` (inyectar en el Auditor limpio existente el contrato de criterios + diff de tests; ejecutar *Base-Red* determinista en modo `shadow` antes del gate), `adapters/web_api.py` (exposición JSON) y `web/` (`EvidenceTab` en `kband` mostrando *Base-Red* separado de checks ordinarios).
- **UI Design Gate (obligatorio para `web/`)**: leer `docs/brain/design.md` antes de tocar `web/`, respetar `precision-light` + modo oscuro sin *carditis*, y verificar con `npm --prefix web run check:tokens`, Vitest y Playwright (captura móvil `visual-check`).
- **Restricciones**: 0 llamadas LLM adicionales; 0 modelo juez permanente; 0 mutantes sintéticos; *Base-Red* estrictamente en modo `shadow` (errores de entorno/setup/timeout clasificados como `inconclusive` sin romper checks ordinarios ni falsos bloqueos; `pass -> pass` aceptado en refactors puros o ampliaciones sobre código existente); 100 % retrocompatible con `factory.db` y recibos históricos; arquitectura hexagonal y `Zero Personal Hardcoding`. **Orden recomendado**: lanzar primero (antes que `retry-tareas-failed-desde-etapa`).

**Criterios observables**:
- **CA-1 · Auditor limpio con diff de tests y contrato de criterios (0 LLM extra)**
  - **Criterio**: Inyectar en el Auditor limpio existente (`code_audit` / `review`) el `CriteriaContract` junto al diff de tests del candidato para contrastar si las aserciones prueban lo pedido en costuras públicas sin tautologías ni sobreespecificación, manteniendo 0 llamadas LLM extra y sin fugar revisiones previas ni tocar `consolidate`.
  - **Vehículo**: `new-seam-test` (`tests/test_criteria_integration.py`, `tests/test_base_red_audit.py`)
  - **Esencial**: `sí`
- **CA-2 · Comprobación determinista Base-Red en modo shadow sobre checkout aislado de base_ref**
  - **Criterio**: Ejecutar únicamente las pruebas nuevas/modificadas del candidato sobre un checkout aislado de `base_ref`, registrando `fail -> pass` en regresiones reproducibles, admitiendo `pass -> pass` en refactors puros, clasificando errores de entorno/dependencias/timeout como `inconclusive` sin afectar `all_checks_passed` ni dejar artefactos residuales en el worktree candidato.
  - **Vehículo**: `new-seam-test` (`tests/test_base_red_audit.py`)
  - **Esencial**: `sí`
- **CA-3 · Persistencia retrocompatible en VerificationEvidence, API y Markdown PR**
  - **Criterio**: Persistir el recibo `base_red` en `VerificationEvidence` preservando lectura de recibos históricos sin esa clave y renderizándolo separado de los checks ordinarios en `format_pr_evidence_markdown` y respuestas JSON de `web_api.py`.
  - **Vehículo**: `new-seam-test` (`tests/test_verification_core.py`, `tests/test_web_api.py`)
  - **Esencial**: `sí`
- **CA-4 · Visualización separada en PWA kband (`EvidenceTab`)**
  - **Criterio**: Mostrar el estado de *Base-Red* separado de los checks ordinarios en `EvidenceTab` dentro de `kband` cumpliendo `docs/brain/design.md`, `npm --prefix web run check:tokens`, Vitest y prueba móvil Playwright.
  - **Vehículo**: `visual-check` (`web/tests/e2e/smoke-real.spec.ts`, `npm --prefix web run check:tokens`)
  - **Esencial**: `sí`
- **CA-5 · Integridad hexagonal y cero regresiones**
  - **Criterio**: Toda la suite `pytest`, `ruff check src tests` y `compass check` pasan sin errores, sin dependencias de adaptadores en `core/` ni datos personales (`Zero Personal Hardcoding`).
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
