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
Completar el cimiento portable de verificación por tarea junto con `contexto-operativo-bajo-demanda`, `retry-tareas-failed-desde-etapa` y el trabajo hermano en `compass-harness` (fix del parser `### [x]` en `compass check`, contrato compartido de criterios y `docs/brain/operational-context.md`).

### [P1] Contrato de criterios y vehículo en Discovery, SDD y ODD [OPEN]
<!-- key: contrato-criterios-discovery-planificador -->
Consumir el formato único de criterios observables y vehículo de verificación definido en `compass-harness` (`existing-test`, `new-seam-test`, `invariant:<id>`, `visual-check`, `manual-only`) desde `DiscoveryService`, `spec` (SDD) y `explore` (ODD), manteniendo cero llamadas LLM adicionales.

Criterios de aceptación propuestos:
1. Discovery propone 2–4 criterios binarios observables con su vehículo explícito en `---DISCOVERY_BRIEF---`; `spec` y `explore` los completan y validan también en tareas lanzadas sin Discovery.
2. Reutilizar tests existentes cuando ya demuestren el criterio y exigir tests nativos en costuras públicas (`pytest`, `Vitest`, `Playwright`) cuando falten, reservando `Spec 22` para invariantes duraderos.
3. Registrar de forma explícita cualquier requisito esencial sin prueba automática (`manual-only`) para impedir `auto_merge`, sin bloquear toda la tarea por preferencias estéticas menores.

### [P1] Auditoría del diff de tests y comprobación Base-Red en shadow [OPEN]
<!-- key: auditoria-tests-y-base-red -->
Verificar que los tests añadidos por el implementador demuestran realmente el requisito pedido sin añadir un modelo juez permanente ni mutantes sintéticos por tarea.

Criterios de aceptación propuestos:
1. Inyectar en el Auditor limpio existente el contrato de criterios junto al diff de tests para contrastar si las aserciones cubren el requisito en costuras públicas sin tautologías ni sobreespecificación (0 llamadas LLM extra).
2. Añadir comprobación determinista *Base-Red* en modo `shadow`: aplicar solo los tests nuevos sobre un checkout aislado de `base_ref` en regresiones reproducibles y registrar fallo previo seguido de pase, clasificando errores de entorno como inconclusos y admitiendo pase-pase en refactors puros.
3. Persistir el resultado en `VerificationEvidence` y mostrarlo separado de los checks ordinarios en PR y `kband`.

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
