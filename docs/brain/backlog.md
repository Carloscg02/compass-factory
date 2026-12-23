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

### [P1] Sincronizar contexto vivo entre consolidate, Discovery y Backlog SQLite [DONE]
<!-- key: sincronizacion-contexto-discovery-backlog-consolidate -->
Implementado en [`task-3267b81ade`](../../odd/tasks/task-3267b81ade.md):
- **Consolidación grounded (`consolidate`)**: `format_consolidate_verification_context` en `core/verification.py`, `_resolve_consolidate_backlog_link_for_task` en `core/orchestrator.py` (incluyendo enlaces desde sesiones Discovery `CONFIRMED`) e instrucciones actualizadas en `compass-odd.yaml` y `sdd.yaml` para redactar `handoff.md` (`<= 30` líneas) como entregado sin afirmaciones pre-merge ni contradicciones con `verify` verde y marcar `[DONE]` el `source_key` vinculado en `docs/brain/backlog.md`.
- **Verdad viva en `DiscoveryService` (0 LLM extra)**: `RecentCommitsResult` / `WorktreeManagerPort.list_recent_commits` en `adapters/git_worktree.py`, consultas filtradas por `repo_path` y ordenadas por `updated_at DESC` en `adapters/sqlite_store.py`, y bloque `live_context` con presupuestos independientes en `core/discovery.py` priorizando hechos de `git log` y `factory.db` sobre prosa desfasada de `handoff.md`.
- **Refresco idempotente y seguro del Backlog SQLite**: `BacklogService.import_from_markdown` (`BacklogImportReport.updated`) y `update_backlog_item_from_import` transaccional en SQLite actualizan `title`, `details_md`, `priority`, `parent_id` y `status` emparejados por `source_key` preservando `item_id`/`task_id`, consolidando alias del mismo `repo_path` y protegiendo estados con trabajo activo (`QUEUED`, `RUNNING`, `PAUSED_COOLDOWN`, `AWAITING_APPROVAL`), sesiones `ACTIVE` o tareas `COMPLETED`; refresco post-sync no fatal añadido en `scripts/release.py` y documentado en [`deploy/README.md`](../../deploy/README.md). Ver [Discovery](modules/prespec-discovery-session.md#4-contexto-vivo-read-only-factorydb--git-log), [Backlog](modules/backlog-management.md) y [Verificación](modules/verification-harness-and-evidence-loop.md#5-contexto-de-verificación-en-consolidate).

### [P1] Aprobación comprensible y tarjeta de decisión humana en kband [DONE]
<!-- key: aprobacion-comprensible-tarjeta-decision-kband -->
Implementado en [Spec 29](../../specs/29-aprobacion-comprensible-tarjeta-decision-kband/spec.md) (`task-3e9ce8ec56`, rescate completo + arreglo estructural de `extra_checks`):
- **Resumen ejecutivo y dictamen del Auditor (`core/verification.py` + `adapters/web_api.py`)**: proyección determinista `approval_summary` en `GET /api/tasks/{id}` (0 LLM extra, retrocompatible con recibos históricos) con el último resumen de construcción saneado, explicación de reglas de riesgo, desglose de checks pasados/fallidos y atribución temporal estricta del último veredicto del Auditor ante `tampering`.
- **Tarjetas comprensibles en `kband`**: `AttentionBlock.tsx` muestra qué cambió, por qué requiere aprobación, pruebas + dictamen del Auditor y miniaturas clicables de capturas vigentes antes de *Aprobar y mergear*; `EvidenceTab.tsx` y `BaseRedReceipt.tsx` distinguen riesgo humano, validación del Auditor y módulos nuevos ausentes en `base_ref`; `TaskRecoverySection.tsx` (`failureExplain.ts`) traduce fallos `FAILED` en lenguaje claro con detalle técnico plegable.
- **Cierre de trampa `CA-4` (`extra_checks`)**: `VerificationCommands.extra_checks` y `CascadeConfigLoader` cargan y ejecutan determinísticamente en `SubprocessChecker`/`DockerChecker` las comprobaciones `Frontend Unit` y `Frontend Static` de `docs/brain/architecture.md`.

### [P1] Resolver contexto operativo bajo demanda por proyecto y entorno [DONE]
<!-- key: contexto-operativo-bajo-demanda -->
Implementado en Spec 24 (`24-contexto-operativo-bajo-demanda`, auditada `APPROVED`): motor puro `core/operational_context.py` alineado con `compass-harness` (Spec 10), guarda UI anti-falsos-positivos, frontera global vs repo en `CascadeConfigLoader`, sondas saneadas `SubprocessOperationalProbe` con `cwd`/`HOME` neutros y timeout `<= 10 s` en Discovery, redacción anti-fugas y bloqueo `PRIVATE_LOCAL.md`, e integración en Discovery, SDD, ODD (`default-PROCEED`), Auditor limpio y `VerificationEvidence.operational_context`. Ver [ficha](modules/operational-context.md).

### [P1] Captura automática de evidencias visuales (COMPASS_ARTIFACTS_DIR) en tareas UI [DONE]
<!-- key: captura-automatica-evidencias-visuales-ui -->
Implementado en Spec 23 ([PR #4](https://github.com/Carloscg02/compass-factory/pull/4), `c4ffe93`): `smoke-real.spec.ts` sobre build limpio y servidor real, `captureMobileEvidence` acotado a etiquetas explícitas en `COMPASS_ARTIFACTS_DIR`, vinculación por SHA-256/`candidate_digest`/`build_digest` en recibo y API (`200`/`206`/`304`/`409`), e invalidación de evidencia desactualizada en `EvidenceTab`.

### [P2] Revisión legible en la PWA (ThreadTab) [OPEN]
<!-- key: revision-legible-pwa-threadtab -->
Mostrar Markdown en el Hilo y distinguir el resumen móvil, las instrucciones que recibe el Builder y el detalle consultable. Hoy el orquestador corta a 400 o 3.000 caracteres según la etapa. Probar un criterio situado al final de una salida larga, indicar los recortes históricos y evitar que abrir el detalle añada tokens al siguiente turno.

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

## Phase: [P1] Bloque 2 · Verificación por criterio, contraste de tests y Base-Red [DONE]
<!-- key: phase-bloque-2-verificacion-criterio -->
Bloque 2 completado al 100 % y desplegado en producción (`master`):
- Specs 09–10 de `compass-harness`, **Spec 24** (`contexto-operativo-bajo-demanda`, `f9c6602`), **Spec 25** (`contrato-criterios-discovery-planificador`, `b6cb477`), **Spec 26** (`merge-automatico-aprobar-pr-pwa`, `bf630bd`), **Spec 27** (`auditoria-tests-y-base-red`, `ded4056` / PR #5) y **Spec 28** (`retry-tareas-failed-desde-etapa`, `0e3c5bb` / PR #6).

### [P1] Contrato de criterios y vehículo en Discovery, SDD y ODD [DONE]
<!-- key: contrato-criterios-discovery-planificador -->
Implementado en Spec 25 (`25-contrato-criterios-discovery-planificador`, auditada `APPROVED` en Neon): vocabulario cerrado (`existing-test`, `new-seam-test`, `invariant:<id>`, `visual-check`, `manual-only`) e inyección determinista en `DiscoveryService`, `spec` (`sdd`) y `explore` (`odd`, `compass-odd`, `odd-no-rdd`) con 0 llamadas LLM extra, propagación a `build`/`implement` y Auditor limpio, preservación del handoff ODD, veto `auto_merge` en `RiskGate` por `manual-only` esencial o incidencias de validación, y persistencia retrocompatible en `VerificationEvidence.criteria`. Ver [ficha](modules/criteria-contract.md).

### [P1] Auditoría del diff de tests y comprobación Base-Red en shadow [DONE]
<!-- key: auditoria-tests-y-base-red -->
Implementado en Spec 27 (`task-d2625d329a`, [PR #5](https://github.com/Carloscg02/compass-factory/pull/5), `ded4056`): motor puro `core/base_red.py`, extracción de diff de tests y checkout aislado de `base_ref` en `GitWorktreeManager` (`ports/worktree_manager.py`), contraste del diff acotado de tests junto al contrato de criterios en el Auditor limpio existente (0 LLM extra), ejecución determinista *Base-Red* en `shadow` (`fail_then_pass`, `pass_then_pass`, `inconclusive`, `skipped`), persistencia retrocompatible en `VerificationEvidence.base_red` y visualización separada en Markdown PR, REST JSON y `BaseRedReceipt.tsx` (`EvidenceTab` de `kband`). Ver [ficha](modules/verification-harness-and-evidence-loop.md#4-auditoría-de-tests-y-base-red).

### [P1] Recuperar tareas FAILED sin perder el trabajo realizado [DONE]
<!-- key: retry-tareas-failed-desde-etapa -->
Implementado en Spec 28 (`task-3065536067`, [PR #6](https://github.com/Carloscg02/compass-factory/pull/6), `0e3c5bb`): transición `FAILED -> QUEUED` en `core/fsm.py`, módulo puro `core/retry.py`, diagnóstico recuperable, preservación de rama/worktree/untracked/coste acumulado y presupuesto limpio en `orchestrator.py` y `sqlite_store.py`, protección en `hygiene.py`, comandos `factory retry` (CLI), endpoints REST (`web_api.py`), Telegram (`telegram_bot.py`) y flujo completo en `kband` (`RetryTaskSheet.tsx`, `TaskRecoverySection.tsx`, `BacklogDetail.tsx`). Ver [ficha](modules/task-retry.md).

## Phase: [P0] Bloque 3 · Autonomía verificable desde Discovery hasta el despliegue [OPEN]
<!-- key: phase-bloque-3-automerge-y-evals-prod -->
Tras Discovery, llegar al despliegue dentro del alcance y presupuesto autorizados. Cada ficha es un encargo SDD independiente para PWA, Codex o Antigravity. Comprobar requisitos en la base integrada según `docs/brain/ejecucion-bloques-3-4.md`. Si faltan, informar antes de construir. Conservar la clave. Probar éxito y bloqueo en aislamiento, auditar y adjuntar evidencia. Toda fusión de Factory o Harness exige aprobación expresa del operador para esa revisión. Sin operaciones sobre producción en pruebas. Cierre en 3.10.

### [P0] 3.2 · Exigir autorización humana para fusionar automejoras [DONE]
<!-- key: aprobacion-humana-automejoras -->
**Requiere** Spec 31, independiente de 3.1. **Entrada** `core/orchestrator.py`, `adapters/gh_pr_delivery.py` y `tests/test_human_approval_merge.py`.

Antes de habilitar trabajo autónomo sobre la fábrica, identificar desde configuración de confianza los repos de fábrica y arnés y las superficies de gobernanza en consumidores. Proteger también verificadores, políticas, workflows, CI, hooks y permisos.
- Permitir diagnosticar, implementar, verificar y abrir una PR. Ningún agente puede autorizar su propia mejora. El operador aprueba explícitamente la fusión de la PR y revisión concretas. Confirmar Discovery, aprobar una etapa o elegir «Solo aprobar» no otorga ese permiso.
- Aplicar la misma regla en ejecución normal, reintento de entrega, reanudación, CLI, API, kband y Telegram. Invalidar la autorización si cambia el candidato. Comprobar que ni los valores heredados de auto-merge ni un cambio de configuración del candidato levantan el veto.
- Verificar con una automejora de una línea, una PR mixta y otra con nueva revisión tras aprobar. Registrar decisión, identidad y revisión. El CI/CD puede desplegar la revisión fusionada conforme a la política del entorno.
- Probar también el reintento solo de entrega, un alias del mismo repo y un destino de identidad incierta. Fallar de forma segura si falta identidad o autorización. Verificar en el adaptador que no se solicita merge automático. El proceso que ejecuta al candidato no debe recibir credenciales capaces de eludir la decisión.

### [P0] 3.2a · Vincular ficha, Discovery y tarea sin duplicar lanzamientos [DONE]
<!-- key: vinculo-discovery-tarea-backlog -->
Implementado en [Spec 33](../../specs/33-vinculo-discovery-tarea-backlog/spec.md) (`codex/33-vinculo-discovery`, pendiente de aprobación humana de fusión; sin despliegue ni reparación en producción):
- **Enlace atómico y compartido (`core/backlog_link.py`, `adapters/sqlite_store.py`, `core/discovery.py`, `core/backlog.py`)**: `compose_item_context_brief` y `compose_discovery_task_brief` preservan título, repo, `item_id`, `source_key`, fase padre, `latest_brief` y conversación. `create_task` valida identidad y propiedad exclusiva dentro de `BEGIN IMMEDIATE` (idempotente para `confirm_session`, `allow_confirmed_reuse=False` en `launch_item` para no silenciar opciones ni duplicar eventos `"launched"`). `find_backlog_item_for_task` expone `backlog_item_id` en `GET /api/tasks/{id}`.
- **Protecciones, poda y reparación**: `FAILED` queda protegido ante importación; `start_discovery_from_item` y `BacklogDetail` bloquean redescubrir fichas con sesión `CONFIRMED` sin enlazar; `PHASE` se bloquea en confirm/API/UI exponiendo `backlog_item_kind` en lote sin N+1; `prune_discovery_sessions` preserva evidencia necesaria para reintento/`repair-link` y limpia referencias colgantes (reseteando `IN_DISCOVERY -> OPEN` cuando `task_id IS NULL` o `CANCELLED`); `factory backlog repair-link` (`mode=ro` en dry-run, `--apply` transaccional e idempotente) restaura solo vínculos inequívocos y captura `sqlite3.Error`.
- **UI móvil y verificación**: `BacklogDetail` sustituye `ButtonLink` por `<Link>` inline con ajuste de línea verificado con el título real de fase 3 en `375x812` y `1280x800`; `SessionChat` oculta `"Lanzar a fábrica"` en fases y distingue `CONFIRMED` sin tarea; `useDiscardDiscoverySession` invalida `backlogRoot`. Verificado (`768` pytest, `114` Vitest, `89 passed, 1 skipped` Playwright, `ruff`, `typecheck`, `lint`, `check:tokens`, `compass check`) y re-auditado `VERDICT: APPROVED`.

### [P0] 3.2d · Conservar ediciones locales de kband al importar backlog.md [DONE]
<!-- key: importacion-conserva-ediciones -->
Implementado en [Spec 34](../../specs/34-importacion-conserva-ediciones/spec.md) (integrado en `master` local como `aac9276`, commits `c7316be` + fix menor `4c8b038`; sin push ni despliegue). **Entrada**: `core/backlog.py`, `core/backlog_import.py`, `core/models.py`, `ports/backlog_store.py`, `adapters/sqlite_store.py`, `adapters/web_api.py`, `cli.py`, `web/src/api/types.ts` y `web/src/features/backlog/BacklogView.tsx`.
- **Reconciliación 3 vías atómica (`BEGIN IMMEDIATE`)**: añade columnas nullable `import_base_title`, `import_base_details_md` e `import_base_priority` con migración idempotente (`PRAGMA table_info(backlog_items)` + `ALTER TABLE`). `reconcile_import_fields` decide campo a campo sin pre-filtrar con lecturas previas (y `parent_id` solo se actualiza si `current.kind == BacklogItemKind.FEATURE`): actualiza base si coinciden, aplica cambios solo de Markdown, conserva ediciones solo de `kband` (incluyendo Discovery `ACTIVE`) y conserva `kband` avisando conflicto cuando cambian ambos y difieren o falta base en fichas pre-migración.
- **Aviso no bloqueante y preservación**: `BacklogImportReport` añade `conflicted` y `conflicts`; CLI (`exit 0`, compatible con `scripts/release.py`), REST (`HTTP 200`, ocultando `import_base_*` en ítems) y PWA (`BacklogView`, moviendo `"Importar backlog.md"` a la barra envolvente de filtros para evitar overflow en `375px`) muestran recuento, clave y campos. Mantiene intactas las protecciones de estado, `parent_id`, alias, `_format_item_body` y exportación. Verificado (`793` pytest tras fix menor `4c8b038`; frontend en `c7316be`: `115` Vitest, `91 passed, 1 skipped` Playwright, `ruff`, `typecheck`, `lint`, `check:tokens`, `compass check`) y auditado `VERDICT: APPROVED`.

### [P0] 3.1 · Medir entrega útil, intervención y consumo por tarea [OPEN]
<!-- key: telemetria-fabrica-y-etiquetado-movil -->
**Requiere** Spec 31, sin dependencias nuevas. **Entrada** `core/acceptance_report.py`, `cli.py`, `adapters/sqlite_store.py` y `tests/test_acceptance_report.py`.

Empezar con una lectura local de los registros existentes y probarla con el rescate de 3.2. Desglosar llamadas y consumo por etapa, intento y motivo de repetición. Distinguir rechazos de auditoría, checks rotos e infraestructura.

Primera entrega en SQLite y `factory evals-report`. Reutilizar tareas, sesiones de Discovery, intentos y recibos. Sin inferencia adicional. Mantener el informe de aceptación y su JSON existentes. Extenderlos con datos de entrega sin exigir GitHub en cada lectura. Migrar una copia de la base anterior y leerla dos veces.
- Separar ejecución, PR abierta, merge solicitado, fusión confirmada y despliegue observado por revisión. Registrar fuente y fecha. `COMPLETED` por sí solo no acredita entrega.
- Distinguir ejecución autónoma tras Discovery, asistencia, rescate y aprobación final obligatoria de automejoras. Un reintento conserva la tarea y su coste. Un rescate manual nunca cuenta como éxito autónomo.
- Agrupar por repo, workflow, versión, preset y modelo efectivo por etapa. Informar entrada, caché, salida, tiempo, cuota y coste conocido. Distinguir suscripción, coste desconocido y cero real. Incluir fallidas y reintentos en el gasto de la cohorte dividido por entregas útiles únicas. Mostrar ausencia de datos si no hay denominador.
- Probar una PR pendiente de CI, una tarea reintentada y fusionada, un rescate y un registro histórico incompleto. La relectura de eventos no duplica resultados.

### [P0] 3.5b · Reservar presupuesto y parar antes del siguiente gasto [OPEN]
<!-- key: presupuesto-acumulado-por-encargo -->
**Requiere** 3.1. **Entrada** `core/models.py` (BudgetConfig), `core/quota.py`, `core/orchestrator.py` y `adapters/sqlite_store.py`.

Priorizar el límite por encargo antes de ampliar la autonomía. Hoy `max_task_tokens=0` lo desactiva y una llamada puede rebasar el saldo. Exigir un límite operativo explícito para el modo autónomo. Si el proveedor no garantiza un máximo, mostrar la incertidumbre y limitar también las llamadas. Conservar el uso acumulado incluso en retry manual, cambio de modelo y reinicio. Ampliar el tope requiere decisión registrada.
- Aplicar límites por encargo y mes con reserva separada para experimentos. Incluir Discovery, subtareas, rechazos y reintentos. Si falta precio, exigir límites explícitos de consumo o llamadas. No contratar ni subir de plan automáticamente.
- Reservar antes de invocar y reconciliar después. Probar dos solicitudes sobre el último saldo, reinicio, respuesta sin consumo y cambio de mes. Una reserva incierta no se libera dos veces ni se interpreta como gasto cero.
- Mostrar saldo, unidad, motivo de parada y cómo reanudar desde CLI y kband. Verificar con proveedor simulado que no se inicia otra llamada al agotar el límite.

### [P0] 3.2b · Conservar hallazgos de auditoría y pruebas de corrección [OPEN]
<!-- key: hallazgos-auditoria-verificables -->
**Requiere** 3.1. **Entrada** `core/orchestrator.py`, `core/verification.py`, `core/models.py` y `tests/test_task_retry.py`.

Persistir por revisión cada bloqueo con ID estable, severidad, criterio o riesgo, ubicación, escenario reproducible y evidencia. Separar sugerencias. El Builder recibe todos los bloqueos vigentes con referencia al informe íntegro, incluso al recuperar tras reinicio. Conservar lectura de informes antiguos e indicar información incompleta.
- Asociar cada corrección con el cambio y su prueba antes y después cuando sea reproducible. Una afirmación del Builder o una suite general verde no cierra un hallazgo.
- Mantener independiente al Auditor. Recibe contrato, cambios, comprobaciones y hechos verificables. Comparar después los hallazgos por causa y evidencia, sin trasladar la opinión del auditor anterior ni ocultar riesgos nuevos.
- Probar tres bloqueos con el último fuera del resumen, uno reformulado, uno resuelto y una regresión. Una salida truncada o inválida deja la revisión inconclusa y recuperable.

### [P0] 3.2c · Detener bucles de revisión y recuperar con coste acotado [OPEN]
<!-- key: freno-bucles-revision -->
**Requiere** 3.2b y 3.5b. **Entrada** `core/orchestrator.py`, `core/retry.py`, `core/decision_gate.py` y `tests/test_task_retry.py`.

Contar por encargo los ciclos completos de construcción, checks y auditoría aunque cambie la etapa. Permitir una corrección focalizada con presupuesto tras el primer rechazo reproducible. Si falla infraestructura, repetir únicamente la comprobación afectada dentro del límite.
- Por defecto, pausar antes de otro Builder al segundo rechazo, si se repite la causa sin progreso demostrable, aparece un crítico nuevo tras corregir o falta saldo. Medir progreso por evidencia de resolución. Una redacción distinta o menos hallazgos no bastan.
- Conservar worktree, base, revisión, gasto e informe. Ofrecer continuar con tope, dividir, cambiar modelo, aparcar o rescatar. Registrar una sola decisión y reanudar una vez. Una pausa jamás autoriza una fusión.
- Reproducir sin inferencia la secuencia de 3.2 con cinco construcciones, dos checks fallidos y tres auditorías rechazadas. Verificar dónde se habría parado y qué llamadas se evitan, sin imputar un ahorro monetario ficticio. Incluir caso que converge a la primera corrección.

### [P0] 3.3 · Cerrar alcance y decisiones en Discovery [OPEN]
<!-- key: discovery-contrato-autonomia -->
**Requiere** 3.2a y 3.2c. **Entrada** `core/discovery.py`, `core/backlog.py`, `core/criteria.py` y `tests/test_backlog_discovery_integration.py`.

Al confirmar, congelar un contrato versionado con resultado esperado, criterios esenciales, decisiones, superficies permitidas, dependencias, destino de entrega y presupuesto. Aprovechar el brief y el desglose existentes.
- Comprobar equivalencia entre Discovery confirmado, ficha lanzada directamente y encargo local documentado. Conservar clave, versión del encargo y requisitos. Una vía sin contrato confirmado permite trabajo asistido y nunca adquiere permisos implícitos. Si cambia un brief tras encolar, mostrar la diferencia antes de reutilizarlo.
- Proponer divisiones por resultados comprobables cuando haya entregas independientes. Mantener el vínculo con el encargo para medir su coste y riesgo conjuntos. Usar 3.2 como ejemplo de varios contratos (política, entrega y canales). Agrupar cambios inseparables y evitar repetir el pipeline completo por archivo. El conjunto conserva todos sus controles.
- En SDD y ODD, impedir que una reformulación del plan elimine un criterio esencial o amplíe permisos sin decisión explícita. Si falta evidencia, explicar el hueco y permitir trabajo asistido.
- Probar que una tarea bien definida llega al Builder sin otra consulta y que una ambigüedad de producto se resuelve antes de gastar un turno de implementación.

### [P0] 3.3b · Revisar correcciones por cambio y auditar el conjunto final [OPEN]
<!-- key: revision-incremental-y-auditoria-final -->
**Requiere** 3.3 y 4.1. **Entrada** `core/orchestrator.py`, `core/verification.py` y `core/workflows.py`.

Tras una corrección, comprobar el diff desde la revisión rechazada, las superficies afectadas y las regresiones asociadas. Reutilizar evidencia solo si siguen vigentes sus entradas. Ampliar la revisión si cambia el alcance, el verificador o una dependencia.
- Exigir una auditoría profunda independiente del conjunto final contra la base y el contrato para automejoras y cambios de alto riesgo. Una auditoría completa ya válida para ese mismo candidato satisface el requisito sin otra llamada. Cualquier crítico nuevo bloquea.
- Comparar en el banco dos correcciones locales y una interacción peligrosa entre cambios. Comprobar que se detecta el defecto cruzado, que una revisión obsoleta no autoriza entrega y que se reduce el trabajo repetido frente al flujo anterior. Si falta saldo para la revisión final, pausar.

### [P0] 3.4 · Demostrar cada criterio sobre el candidato verificado [OPEN]
<!-- key: evidencia-ejecutada-por-criterio -->
**Requiere** 3.3. **Entrada** `core/verification.py`, `core/acceptance.py` y `tests/test_criteria_risk_and_verification.py`.

Vincular `VerificationEvidence.criteria` con resultados reales. Cubrir pytest y escenarios de aceptación. Dejar los vehículos de frontend pendientes hasta 3.4b.
- Registrar por criterio identificador de prueba o escenario, resultado, intento, origen y huellas del candidato y verificador. Distinguir aprobado, fallido, omitido, inconcluso y ausente. La suite global en verde no cubre automáticamente cada criterio.
- Contrastar las aserciones con el Auditor independiente. Para defectos reproducibles, contrastar base y candidato con la misma prueba y causa del fallo. Una importación fallida o un Base-Red agregado no acreditan el criterio.
- Comprobar test inexistente, `skip`, escenario opcional sin ejecutar, captura sin aserción y evidencia caducada. Ninguno habilita fusión autónoma si es la única prueba esencial. Conservar lectura de recibos históricos.

### [P1] 3.4b · Vincular evidencia de Vitest y Playwright al criterio ejecutado [OPEN]
<!-- key: evidencia-frontend-por-criterio -->
**Requiere** 3.4. **Entrada** `core/verification.py`, `web/tests/unit/`, `web/tests/e2e/` y `tests/test_orchestrator_verification_evidence.py`.

Extender el mismo recibo a Vitest y Playwright con identificador de prueba, navegador o proyecto, revisión, intento y aserción observable. Reutilizar resultados de los checks sin repetir la suite para cada criterio.
- Probar una interacción correcta y un control negativo con JavaScript roto. Un test omitido, otro navegador o una captura aislada no cubren la interacción. Un check ajeno en verde tampoco.
- Mostrar el criterio y su evidencia o el motivo de la ausencia en kband. Comprobar la vista en móvil con Playwright y la lectura de recibos antiguos.

### [P1] 3.5 · Resolver excepciones y reanudar sin supervisión continua [OPEN]
<!-- key: autonomia-excepciones-presupuesto -->
**Requiere** 3.3 y 3.5b. **Entrada** `core/decision_gate.py`, `core/retry.py`, `core/quota.py` y `tests/test_task_retry.py`.

Reutilizar Decision Gate, cuotas y recuperación por etapa. Tras Discovery, corregir fallos reproducibles dentro del presupuesto. Detectar reintentos sin progreso mediante la causa y evidencia registrada.
- Ante una decisión nueva de producto, cambio de alcance, acción irreversible sin permiso o ampliación de presupuesto, pausar en un punto recuperable y notificar por kband o Telegram con opciones, recomendación, coste y consecuencias. Reanudar una sola vez tras responder. El silencio no autoriza cambios.
- Probar corrección sin consulta, pregunta tras reinicio, respuesta duplicada, cuota agotada y fallo de infraestructura sin reenviar innecesariamente al Builder.

### [P1] 3.5c · Encadenar fichas autorizadas y retomar desde otra interfaz [OPEN]
<!-- key: secuencia-backlog-con-prerrequisitos -->
**Requiere** 3.5 y 3.3b. **Entrada** `core/backlog.py`, `core/worker.py`, `adapters/sqlite_store.py`, `web/src/features/backlog/BacklogLaunchSheet.tsx` y `web/tests/e2e/backlog.spec.ts`.

Permitir seleccionar una secuencia acotada de fichas por clave, incluso entre fases. Compartir validación entre CLI, API y kband. Previsualizar orden, dependencias, revisión de partida, alcance y tope conjunto. Conservar el lanzamiento individual. No volver a dividir las fases.
- Declarar dependencias por `source_key` con ida y vuelta Markdown ↔ SQLite y compatibilidad con fichas antiguas. Migrar los requisitos de estos bloques sin inferirlos del texto o del orden visual. Validar ciclos, ausencias y trabajo activo antes de encolar. Admitir entregas de Codex o Antigravity comprobadas en la base sin inventar una tarea ni gasto. Encolar solo la siguiente ficha lista dentro de lo confirmado.
- Una tarea completada sin integrar, una PR rechazada, un cambio del encargo, una nueva decisión o falta de saldo detienen el avance. Tras aprobación humana y fusión comprobada, actualizar la base y continuar una vez. Si el entorno necesita la nueva versión de la fábrica, verificarla antes de avanzar.
- Ensayar en móvil dos fichas, reinicio y confirmación duplicada. Consultar y detener desde CLI lo iniciado en PWA. Probar que una segunda interfaz no duplica el lanzamiento ni autoriza fusiones en lote.

### [P1] 3.6 · Sustituir el veto universal de 400 líneas por riesgo según impacto [OPEN]
<!-- key: riesgo-por-impacto-y-alcance -->
**Requiere** 3.2, 3.4 y 4.1. **Entrada** `core/risk_gate.py`, `core/models.py`, `tests/test_risk_gate_and_snapshots.py` y `tests/test_rdd_risk_tiered_review.py`.

Comparar una política nueva con la actual sobre los mismos diffs mediante 4.1. Mantener la regla anterior como referencia durante la calibración. En la nueva política cruzar ámbito autorizado, criticidad, reversibilidad, alcance transversal y evidencia. Compartir la clasificación con RDD y reintentos de entrega. Conservar la lectura de `max_diff_lines` en la política anterior. La decisión efectiva se cambia en 3.9b.
- Contabilizar por separado producción, tests, documentación, generados y dependencias. Clasificar primero por función y ruta protegida. Una instrucción de gobierno en Markdown sigue protegida. Mostrar tamaño y dispersión como señales explicables, sin un corte global ni otro número arbitrario.
- Distinguir ampliación o reorganización de tests de pérdida de aserciones, exclusiones o debilitamiento del verificador. Escalar cambios ambiguos y mantener los vetos de integridad. Una clasificación incierta no concede autonomía.
- Probar en una política de consumidor simulada que 399, 400 y 401 líneas equivalentes reciben la misma decisión, que 1.500 líneas de tests aditivos con un cambio acotado pueden ser elegibles y que una línea de permisos o una migración exige revisión. Una mejora de Compass siempre conserva el veto de 3.2.
- Informar por separado cuántas decisiones cambian por tamaño, integridad, superficie protegida y falta de evidencia. Cualquier umbral específico futuro necesita datos del repositorio y versión de política.

### [P1] 3.7 · Calibrar decisiones de entrega en sombra [OPEN]
<!-- key: automerge-graduado-modo-sombra -->
**Requiere** 3.1, 3.4b, 3.5b y 3.6. **Entrada** `core/orchestrator.py`, `core/risk_gate.py` y `core/acceptance_report.py`.

Si existe `task-a1859b4dfb` asociada, diagnosticar primero y contrastar el brief, la rama y la base con esta ficha. Reutilizar solo trabajo compatible. Registrar en SQLite la simulación antes de la decisión humana, sin ejecutar fusiones ni despliegues por esa predicción.
- Separar bloqueo técnico, decisión humana y `WOULD_AUTO_MERGE`. Exigir contrato con criterios esenciales, cobertura ejecutada completa y vigente, checks, Auditor independiente `APPROVED`, alcance permitido y ausencia de vetos. Si falta contrato o auditoría, dejarlo explícito.
- Guardar versión de política, motivos, revisión y resultado humano. Para Compass, distinguir elegibilidad técnica hipotética de permiso real. Un simulacro favorable jamás autoriza automejoras.
- Contrastar positivos, defectos conocidos y casos inciertos. Informar falsos permisos y bloqueos con denominadores y casos sin etiqueta. La aprobación humana aislada no demuestra corrección.
- Usar las mismas entradas y la misma función de decisión que consumirá 3.9b. Reproducir sin efectos un incidente conocido y una entrega válida. Separar simulaciones internas de observaciones reales.

### [P1] 3.8 · Etiquetar fricción y observar defectos tras la entrega [OPEN]
<!-- key: friccion-y-seguimiento-entrega -->
**Requiere** 3.7. **Entrada** `adapters/web_api.py`, `cli.py`, `web/src/features/` y `tests/test_web_api_backlog.py`.

Ampliar 3.1 en kband, API y CLI. Etiqueta opcional de un toque al corregir, aprobar, cancelar, rescatar o revertir. Separar hechos automáticos de la valoración del operador sobre contexto, pruebas, auditoría, alcance, infraestructura, cuota, defecto o riesgo aceptado.
- Vincular correcciones y reversiones atribuibles durante siete días desde la entrega. Distinguir ventana abierta, sin seguimiento y sin defecto observado. No contar todo parche posterior como regresión.
- Mostrar por cohorte tasa de intervención, entregas útiles, coste, reincidencias y discrepancias de 3.7. Probar múltiples intentos y etiquetas sin duplicar la tarea.

### [P1] 3.9 · Verificar la integración final y confirmar el merge [OPEN]
<!-- key: integracion-final-verificada -->
**Requiere** 3.7. **Entrada** `core/orchestrator.py`, `adapters/gh_pr_delivery.py`, `tests/test_human_approval_merge.py` y `tests/test_task_retry.py`.

Unificar decisión en entrega, aprobación y reintentos. Vincular autorización, evidencia, revisión de PR y base de integración. Si avanza la base, comprobar el resultado combinado aunque Git fusione limpiamente. Renovar las verificaciones invalidadas antes de entregar.
- Exigir CI requerido sobre la integración vigente y confirmar la revisión fusionada. Si no se puede garantizar esa correspondencia, dejar la PR para revisión. Una solicitud de auto-merge pendiente no es una fusión.
- Probar ramas verdes incompatibles entre sí, revisión sustituida, CI pendiente, conflicto resuelto y reintento idempotente. Preservar 3.2 incluso con todos los checks verdes.

### [P1] 3.9b · Activar la política calibrada solo donde esté autorizada [OPEN]
<!-- key: activar-entrega-autonoma-por-politica -->
**Requiere** 3.8 y 3.9. **Entrada** `core/risk_gate.py`, `core/orchestrator.py`, `adapters/gh_pr_delivery.py` y los informes de 3.7.

Cerrar el paso de predicción a entrega efectiva. Distinguir política de riesgo de permiso de fusión. Permitir usar impacto en Factory y Harness manteniendo siempre la aprobación humana de la revisión exacta. En consumidores exigir habilitación expresa por repo, categoría, versión de política y entorno. Por defecto, revisión humana.
- Mostrar resultados de calibración, casos sin evidencia y criterio acordado antes de activar. Bloquear si faltan datos exigidos o hay un falso permiso conocido sin resolver. Suspender ante una regresión atribuida. Un indicador antiguo de auto-merge no concede permisos nuevos.
- Ensayar con adaptador simulado una entrega permitida que se fusiona exactamente una vez, una denegada y otra detenida entre evaluación y envío. Invalidar permisos pendientes al desactivar. Demostrar vuelta a revisión manual sin perder el historial ni reactivar la regla de tamaño como veto universal.

### [P1] 3.10 · Desplegar y comprobar la revisión autorizada [OPEN]
<!-- key: despliegue-autonomo-verificado -->
**Requiere** 3.5c, 3.8 y 3.9b. **Entrada** `scripts/release.py`, `.github/workflows/deploy.yml`, `tests/test_release_controller.py` y `tests/test_deploy_workflow_and_scripts.py`.

Reutilizar el CI/CD actual de Compass. En un entorno desechable ensayar el recorrido desde Discovery hasta servicio activo. Para futuros consumidores, habilitar por repositorio, categoría y entorno solo tras revisar la calibración y aprobar la política. Mantener un interruptor de parada.
- Comprobar revisión servida, salud y comportamiento funcional. Ante fallo, detener promoción, recuperar la última versión comprobada cuando sea reversible y notificar con evidencia. Escalar migraciones y recuperaciones irreversibles.
- Probar despliegue correcto, HTTP 200 con versión equivocada, fallo funcional con rollback y entorno sin autorización. Registrar el resultado real en 3.1. En Compass, desplegar solo después de la fusión aprobada por el operador.
- **Cierre del bloque 3.** Reproducir desde un comando documentado una entrega de consumidor simulado sin intervención tras Discovery y otra de Factory detenida hasta autorización exacta. Incluir una decisión nueva, reinicio y recuperación. Guardar revisión, criterios, intervenciones, coste y resultado servido. Separar simulación de despliegue real. Verificar las fichas anteriores antes de cerrar la fase.

## Phase: [P1] Bloque 4 · Aprender de incidentes y construir mejoras supervisadas [OPEN]
<!-- key: phase-bloque-4-bench-y-automejora -->
Aprender con casos internos de Compass y regresiones ejecutables sin una llamada retrospectiva por tarea. Cada ficha es un encargo SDD independiente para PWA, Codex o Antigravity. Verificar requisitos en la base integrada según `docs/brain/ejecucion-bloques-3-4.md`. Conservar la clave, probar con datos saneados, auditar y adjuntar evidencia. Toda fusión de Factory o Harness exige aprobación expresa del operador para esa revisión. Cierre con el ciclo de 4.3 y los límites de 4.4, sin exigir consumo de pago.

### [P0] 4.1 · Banco de regresiones sin inferencia y comando factory bench [OPEN]
<!-- key: factory-bench-tareas-reales -->
**Requiere** Spec 31, independiente del bloque 3. **Entrada** `cli.py`, `core/acceptance_report.py`, `tests/test_acceptance_pipeline.py` y `specs/31-cuota-fail-fast-y-recuperacion-cancelled/`.

Congelar primero cinco casos internos en `evals/factory-bench/`. Partir de cuota dura frente a transitoria, omisión de comprobaciones frontend, aceptación de cola, PWA sin JavaScript y cambios de riesgo por tamaño.
- Añadir una traza saneada del rescate de 3.2 con controles de rechazo repetido, corrección válida y defecto cruzado. Mantener el banco ejecutable aunque alguna política siga pendiente.
- Guardar por caso origen, versión base, entrada saneada, resultado esperado independiente y control negativo. Ejecutar contra dos versiones de reglas en entornos desechables sin red, proveedor, credenciales ni cola de producción.
- Informar por caso detección, regresión, bloqueo erróneo, resultado inconcluso y duración. Repetir con igual entrada debe producir el mismo veredicto. Incorporar el historial de diffs desde Spec 25 para 3.6 sin tratar la clasificación antigua como verdad.
- Entregar comando reproducible, salida legible y JSON, con fallo detectable en automatización al introducir una regresión de control. Funcionar en un clon sin historial completo usando ejemplos congelados y declarar ausencias.

### [P1] 4.2 · Registrar incidentes y medir reincidencia [OPEN]
<!-- key: incidentes-regresiones-reincidencia -->
**Requiere** 3.1 y 4.1. **Entrada** `core/acceptance_report.py`, `adapters/sqlite_store.py` y los casos de `evals/factory-bench/`.

Con 3.1, agrupar fallos por etapa, causa y evidencia saneada. Vincular incidente, tareas afectadas, coste, corrección, prueba y versión que la incorporó. Distinguir un fallo repetido en una tarea de recurrencias en tareas distintas.
- Ante un escape grave o patrón repetido, preparar un diagnóstico acotado. Priorizar por impacto y gasto evitable. Probar deduplicación, exclusión de secretos y reaparición tras una corrección.
- Preferir test, invariante o preflight determinista. Reservar instrucciones para conocimiento que requiera juicio y cargarlo solo cuando proceda.

### [P1] 4.3 · Construir una mejora y presentar su PR al operador [OPEN]
<!-- key: mejora-recursiva-offline-harness -->
**Requiere** 3.5b, 3.9 y 4.2. **Entrada** `core/orchestrator.py`, `core/backlog.py`, `adapters/gh_pr_delivery.py` y `factory bench`.

Permitir que la fábrica proponga, implemente y verifique en una rama aislada una mejora por incidente priorizado. Elegir entre regla local de proyecto, orquestación de Factory o contrato portable de Harness.
- Deduplicar propuestas, acotar gasto y evitar que una mejora dispare otra recursivamente. Validar con controles protegidos, comparar anterior y candidato y presentar evidencia, coste, regresiones y reversión en la PR. Si el resultado es inconcluso, indicarlo.
- Terminar esperando aprobación humana explícita de esa revisión. Probar rechazo, revisión sustituida y aprobación. Tras fusión, medir recurrencia. Para cambios portables ofrecer `compass update --preview` sin propagación automática.
- **Cierre del ciclo.** Reproducir un incidente interno desde su detección hasta la PR en un entorno desechable. Incluir una mejora válida y un candidato que debilita el verificador. El mismo caso debe fallar antes y pasar después de la mejora válida sin romper los controles. Mostrar en kband el incidente, la comparación y la decisión pendiente. Un rechazo detiene el ciclo.

### [P2] 4.4 · Comparar modelos, prompts y workflows con gasto limitado [OPEN]
<!-- key: bench-agentico-presupuestado -->
**Requiere** 4.3. **Entrada** `core/workflows.py`, `core/quota.py` y `factory bench`.

Solo cuando haya una hipótesis concreta y reserva disponible. Separar estas ejecuciones con proveedor de la reproducción determinista de 4.1. Usar casos internos con base, encargo, entorno y verificador congelados. Reservar casos no usados para diseñar la mejora.
- Variar un factor por comparación. Medir resolución al primer intento, intervención, coste por tarea útil y reintentos. Informar fiabilidad `pass^k` solo si se repiten ensayos independientes y se exige acertar todos.
- Mostrar coste previsto y cortar al límite. Si no hay presupuesto o evidencia suficiente, conservar la configuración actual. Diferir la recursión experimental de Harness².
- **Cierre del bloque 4.** Exigir el recorrido de 4.3 y un ensayo de comparación con proveedor simulado. Demostrar cero llamadas reales sin reserva, corte al límite y ausencia de promoción con resultados inconclusos. Documentar comandos y resultados reproducibles, coste observado y límites de la evidencia. La comparación de pago es opcional, con autorización aparte.

## Phase: [P2] Validación comercial · Primer encargo de pago [OPEN]
<!-- key: phase-validacion-comercial -->
Investigar en paralelo mientras los bloques 3 y 4 avanzan con casos propios. La prioridad es mejorar kband. Mantener contactos y datos comerciales fuera del repositorio público.

### [P2] Comparar demanda, alternativas y canales para el primer piloto [DONE]
<!-- key: estudio-inicial-demanda-piloto -->
Se compararon 38 encargos publicados, 16 referencias locales y 12 alternativas. Se prepararon una muestra sintética, una simulación de costes y un guion de validación. El estudio y la hoja de cálculo permanecen en local. Las referencias públicas no demuestran intención de compra.

### [P2] Investigar comercio con asistentes de IA y elegir el primer experimento [OPEN]
<!-- key: investigar-comercio-asistentes -->
Explorar la adopción temprana de asistentes de compra o reserva en webs existentes. La pregunta inicial es qué consigue un cliente al pegar una URL desde una cuenta gratuita en el móvil y qué aportaría una integración. Comparar con el recorrido actual del comercio.
- Contrastar WebMCP, MCP, Agentic Commerce Protocol, enlaces de carrito o reserva y asistente integrado. Registrar fuentes vigentes, dispositivos, planes, región, permisos, límites y competencia nativa. Separar lo documentado, lo probado y lo simulado.
- Proponer una demo privada previa al contacto con una muestra del catálogo público. Distinguir lo que se puede enseñar sin acceso de lo que exige colaboración. Identificar un resultado medible para el negocio.
- Comparar pago único, cuota y servicio a medida. Estimar coste por demo, instalación y soporte con y sin planes adicionales. Dejar una recomendación de sector, plataforma, acción, precio de prueba y criterio de descarte, o explicar por qué conviene esperar.

### [P2] Validar una necesidad antes de construir [OPEN]
<!-- key: validar-primer-encargo -->
Tras elegir el experimento, el operador decide si preparar la demo, abrir un proyecto e iniciar contactos. Priorizar presentaciones de confianza y agencias. Conservar los pedidos personalizados como alternativa.
- Comparar la tarea con y sin ayuda en ejemplos equivalentes. Medir pasos, tiempo, errores y resultado. No ejecutar compras, reservas ni mensajes reales en la demostración.
- Contrastar el valor con negocios y proponer un piloto acotado. Distinguir interés por la demo, aceptación de precio, cobro y repetición.
- Medir horas de captación, entrega y soporte. Considerar convertir el servicio en producto tras repetirlo en un segundo negocio con margen suficiente.
