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

### [P2] Revisión legible en la PWA (ThreadTab) [DONE]
<!-- key: revision-legible-pwa-threadtab -->
Mostrar Markdown en el Hilo y distinguir el resumen móvil, las instrucciones que recibe el Builder y el detalle consultable. Hoy el orquestador corta a 400 o 3.000 caracteres según la etapa. Probar un criterio situado al final de una salida larga, indicar los recortes históricos y evitar que abrir el detalle añada tokens al siguiente turno.

### [P2] Duración total en TaskHeader y aislamiento de useTaskStream por taskId [DONE]
<!-- key: duracion-total-taskheader-aislamiento-stream -->
Sumar `duration_sec` de `stepRuns` en cabecera y limpiar el estado de consola al cambiar de tarea en vivo (integrado desde `origin/factory/task-41bae11485`).

### [P2] Empaquetado universal "clonar y listo" de dependencias en verify_docker [ARCHIVED]
<!-- key: empaquetado-universal-dependencias-verify-docker -->
Archivada el 2 de enero de 2027: reemplazada por la dirección de un entorno unificado por proyecto para agentes y Verify (`bl-a029e2aadd` en la PWA).

Separar limpiamente la **Capa 1** (herramientas de la fábrica: `compass-harness` instalable desde PyPI/Git, imagen base oficial con Playwright) de la **Capa 2** (dependencias propias de cada repo objetivo como `pyproject.toml` o `package-lock.json`, sin reconstruir imágenes a mano ni depender de overlays locales).

Ver análisis detallado en `docs/VERIFY_DEPENDENCY_PACKAGING.md`.

### [P2] Repartir las pruebas del VPS entre dos procesadores [DONE]
<!-- key: pruebas-vps-dos-procesadores -->
Implementado en [Spec 96](../../specs/96-pruebas-vps-dos-procesadores/spec.md) (`bl-b1fde58679`): VPS ampliado a 2 OCPU / 12 GB, `verify_docker.cpus: 1.5`, `commands.test_cmd: 'PYTHONPATH=src pytest -q -n 2 --dist loadfile'` y `timeouts.command_timeout_sec: 1200` (`2.200×` sobre `545.40 s`), preservando `artifacts.auto_prune_on_complete: True` y los backups `.bak-bl-b1fde58679` (`factory:factory`, `0600`) fuera del clon de trabajo.

- Medición histórica (`sha256:958176ddd426...`, `2825` recogidas): serie `1.0` CPU `868.32 s` → `1.5` CPU `561.08 s` (`1.55×`, `189/189` HTTP `200` en `kband`/`kband-chat`) frente a `2.0` CPU `519.98 s` (`1.67×`, solo `-7.3 %`).
- Revalidación en imagen activa (`sha256:0dc5c505048f...`): `2753 passed, 103 skipped` en `545.40 s` (`exit 0`).
- Soporte limpio (`+220/-8` líneas) en `core/base_failure.py`, `core/criterion_tests.py` y `core/orchestrator.py` para conservar `-n 2 --dist loadfile` en el contraste contra base y rechazar filtros/cortes parciales en `ran_every_case()`. Revisión pragmática (Claude Opus 5.6 Medium): `LISTO PARA INTEGRAR`. Ver [ficha](modules/isolated-docker-verify.md#ejecución-paralela-en-vps-spec-96) e [ideas futuras CI](deferred.md#5-optimizaciones-futuras-del-ci-en-vps-payg-4-ocpu-tmpfs-worksteal-y-top-tests-lentos).

### [P2] Automatizar la limpieza periódica (`factory prune`) en la VPS con timer systemd [OPEN]
<!-- key: timer-diario-factory-prune -->
Complementa `artifacts.auto_prune_on_complete: true` (que borra fotos y vídeos al instante en `COMPLETED` y `CANCELLED`, conservando `diff.patch` y `captured_labels`).

Añadir `deploy/compass-prune.service` y `deploy/compass-prune.timer` (ejecución diaria con `factory prune --global-config /home/factory/factory.yaml --repo /home/factory/repos/compass-factory`) y documentar instalación manual como `root` y verificación en `deploy/README.md`.

- Antes de habilitar el timer, revisar `factory prune --dry-run` para confirmar qué worktrees, ramas locales y artefactos `> 7` días se eliminarían y verificar que las tareas `FAILED` recuperables y las protegidas del relevo (`task-ed2d6e15dd`, `task-a482b61388`) quedan a salvo.
- Mantener el timer idempotente y sin efecto cuando no haya elementos vencidos.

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

## Phase: [P0] Bloque 3 · Entrega autónoma verificable [OPEN]
<!-- key: phase-bloque-3-automerge-y-evals-prod -->
Tras Discovery, entregar dentro de los permisos y el presupuesto acordados. Orden de referencia entre objetivos 3.4 → 3.5 → 4.2 → 3.6 → 3.7 → 4.3. Cada objetivo admite entregas pequeñas. Acordar un solo incremento en Discovery y consultar docs/brain/ejecucion-bloques-3-4.md. Factory y Harness requieren aprobación humana de la revisión exacta. Probar sin efectos en producción.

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
**Requiere** 3.2. **Entrada** `core/discovery.py`, `core/backlog.py`, `adapters/sqlite_store.py` y `tests/test_backlog_discovery_integration.py`.

Al confirmar Discovery desde una hija, usar su título, clave, identificador y repositorio. Conservar la fase como contexto. Compartir la vinculación y las transiciones con el lanzamiento directo.
- Confirmar dos veces, incluso tras caída entre encolado y vinculación o desde dos interfaces. Debe quedar una tarea y la misma referencia consultable en ambos sentidos. Una tarea fallida permite recuperar desde la ficha sin crear otra.
- Reproducir el incidente de 3.2 con SQLite temporal. La sesión confirmada conoce la tarea y la ficha permanece en `IN_DISCOVERY` sin vínculo. Ofrecer diagnóstico en seco y reparación idempotente solo con relación inequívoca. Preservar el rescate manual y el historial. No deducir por título, relanzar ni cambiar producción durante las pruebas.
- Verificar importación repetida, sesión sin origen, dos posibles tareas, estado de fallo y acceso desde móvil al detalle correcto.

### [P0] 3.2d · Conservar ediciones locales de kband al importar backlog.md [DONE]
<!-- key: importacion-conserva-ediciones -->
Implementado en [Spec 34](../../specs/34-importacion-conserva-ediciones/spec.md). **Entrada**: `core/backlog.py`, `core/backlog_import.py`, `core/models.py`, `ports/backlog_store.py`, `adapters/sqlite_store.py`, `adapters/web_api.py`, `cli.py`, `web/src/api/types.ts` y `web/src/features/backlog/BacklogView.tsx`.
- **Reconciliación 3 vías atómica (`BEGIN IMMEDIATE`)**: añade columnas nullable `import_base_title`, `import_base_details_md` e `import_base_priority` con migración idempotente (`PRAGMA table_info(backlog_items)` + `ALTER TABLE`). `reconcile_import_fields` decide campo a campo sin pre-filtrar con lecturas previas (y `parent_id` solo se actualiza si `current.kind == BacklogItemKind.FEATURE`): actualiza base si coinciden, aplica cambios solo de Markdown, conserva ediciones solo de `kband` (incluyendo Discovery `ACTIVE`) y conserva `kband` avisando conflicto cuando cambian ambos y difieren o falta base en fichas pre-migración.
- **Aviso no bloqueante y preservación**: `BacklogImportReport` añade `conflicted` y `conflicts`; CLI (`exit 0`, compatible con `scripts/release.py`), REST (`HTTP 200`, ocultando `import_base_*` en ítems) y PWA (`BacklogView`, moviendo `"Importar backlog.md"` a la barra envolvente de filtros para evitar overflow en `375px`) muestran recuento, clave y campos. Mantiene intactas las protecciones de estado, `parent_id`, alias, `_format_item_body` y exportación. Verificado (`793` pytest tras fix menor `4c8b038`; frontend en `c7316be`: `115` Vitest, `91 passed, 1 skipped` Playwright, `ruff`, `typecheck`, `lint`, `check:tokens`, `compass check`) y auditado `VERDICT: APPROVED`.

### [P0] 3.1 · Medir entrega útil, intervención y consumo por tarea [DONE]
<!-- key: telemetria-fabrica-y-etiquetado-movil -->
**Requiere** Spec 31, sin dependencias nuevas. **Entrada** `core/acceptance_report.py`, `cli.py`, `adapters/sqlite_store.py` y `tests/test_acceptance_report.py`.

Empezar con una lectura local de los registros existentes y probarla con el rescate de 3.2. Desglosar llamadas y consumo por etapa, intento y motivo de repetición. Distinguir rechazos de auditoría, checks rotos e infraestructura.

Primera entrega en SQLite y `factory evals-report`. Reutilizar tareas, sesiones de Discovery, intentos y recibos. Sin inferencia adicional. Mantener el informe de aceptación y su JSON existentes. Extenderlos con datos de entrega sin exigir GitHub en cada lectura. Migrar una copia de la base anterior y leerla dos veces.
- Separar ejecución, PR abierta, merge solicitado, fusión confirmada y despliegue observado por revisión. Registrar fuente y fecha. `COMPLETED` por sí solo no acredita entrega.
- Distinguir ejecución autónoma tras Discovery, asistencia, rescate y aprobación final obligatoria de automejoras. Un reintento conserva la tarea y su coste. Un rescate manual nunca cuenta como éxito autónomo.
- Agrupar por repo, workflow, versión, preset y modelo efectivo por etapa. Informar entrada, caché, salida, tiempo, cuota y coste conocido. Distinguir suscripción, coste desconocido y cero real. Incluir fallidas y reintentos en el gasto de la cohorte dividido por entregas útiles únicas. Mostrar ausencia de datos si no hay denominador.
- Probar una PR pendiente de CI, una tarea reintentada y fusionada, un rescate y un registro histórico incompleto. La relectura de eventos no duplica resultados.

### [P0] 3.5b · Reservar presupuesto y parar antes del siguiente gasto [DONE]
<!-- key: presupuesto-acumulado-por-encargo -->
**Requiere** 3.1. **Entrada** `core/models.py` (BudgetConfig), `core/quota.py`, `core/orchestrator.py` y `adapters/sqlite_store.py`.

Priorizar el límite por encargo antes de ampliar la autonomía. Hoy `max_task_tokens=0` lo desactiva y una llamada puede rebasar el saldo. Exigir un límite operativo explícito para el modo autónomo. Si el proveedor no garantiza un máximo, mostrar la incertidumbre y limitar también las llamadas. Conservar el uso acumulado incluso en retry manual, cambio de modelo y reinicio. Ampliar el tope requiere decisión registrada.
- Aplicar límites por encargo y mes con reserva separada para experimentos. Incluir Discovery, subtareas, rechazos y reintentos. Si falta precio, exigir límites explícitos de consumo o llamadas. No contratar ni subir de plan automáticamente.
- Reservar antes de invocar y reconciliar después. Probar dos solicitudes sobre el último saldo, reinicio, respuesta sin consumo y cambio de mes. Una reserva incierta no se libera dos veces ni se interpreta como gasto cero.
- Mostrar saldo, unidad, motivo de parada y cómo reanudar desde CLI y kband. Verificar con proveedor simulado que no se inicia otra llamada al agotar el límite.
- **Nota de vigencia (Spec 89)**: el tope mensual y la bolsa de experimentos se sustituyeron por un límite único de 10 llamadas por tarea (configurable en la web), sin descontar Discovery. Ver [`modules/call-budget.md`](modules/call-budget.md).

### [P0] 3.2b · Conservar hallazgos de auditoría y pruebas de corrección [DONE]
<!-- key: hallazgos-auditoria-verificables -->
**Requiere** 3.1. **Entrada** `core/orchestrator.py`, `core/verification.py`, `core/models.py` y `tests/test_task_retry.py`.

Persistir por revisión cada bloqueo con ID estable, severidad, criterio o riesgo, ubicación, escenario reproducible y evidencia. Separar sugerencias. El Builder recibe todos los bloqueos vigentes con referencia al informe íntegro, incluso al recuperar tras reinicio. Conservar lectura de informes antiguos e indicar información incompleta.
- Asociar cada corrección con el cambio y su prueba antes y después cuando sea reproducible. Una afirmación del Builder o una suite general verde no cierra un hallazgo.
- Mantener independiente al Auditor. Recibe contrato, cambios, comprobaciones y hechos verificables. Comparar después los hallazgos por causa y evidencia, sin trasladar la opinión del auditor anterior ni ocultar riesgos nuevos.
- Probar tres bloqueos con el último fuera del resumen, uno reformulado, uno resuelto y una regresión. Una salida truncada o inválida deja la revisión inconclusa y recuperable.

### [P0] 3.2c · Detener bucles de revisión y recuperar con coste acotado [DONE]
<!-- key: freno-bucles-revision -->
**Requiere** 3.2b y 3.5b. **Entrada** `core/orchestrator.py`, `core/retry.py`, `core/decision_gate.py` y `tests/test_task_retry.py`.

Contar por encargo los ciclos completos de construcción, checks y auditoría aunque cambie la etapa. Permitir una corrección focalizada con presupuesto tras el primer rechazo reproducible. Si falla infraestructura, repetir únicamente la comprobación afectada dentro del límite.
- Por defecto, pausar antes de otro Builder al segundo rechazo, si se repite la causa sin progreso demostrable, aparece un crítico nuevo tras corregir o falta saldo. Medir progreso por evidencia de resolución. Una redacción distinta o menos hallazgos no bastan.
- Conservar worktree, base, revisión, gasto e informe. Ofrecer continuar con tope, dividir, cambiar modelo, aparcar o rescatar. Registrar una sola decisión y reanudar una vez. Una pausa jamás autoriza una fusión.
- Reproducir sin inferencia la secuencia de 3.2 con cinco construcciones, dos checks fallidos y tres auditorías rechazadas. Verificar dónde se habría parado y qué llamadas se evitan, sin imputar un ahorro monetario ficticio. Incluir caso que converge a la primera corrección.

### [P0] 3.3 · Cerrar alcance y decisiones en Discovery [DONE]
<!-- key: discovery-contrato-autonomia -->
**Requiere** 3.2a y 3.2c. **Entrada** `core/discovery.py`, `core/backlog.py`, `core/criteria.py` y `tests/test_backlog_discovery_integration.py`.

Al confirmar, congelar un contrato versionado con resultado esperado, criterios esenciales, decisiones, superficies permitidas, dependencias, destino de entrega y presupuesto. Aprovechar el brief y el desglose existentes.
- Comprobar equivalencia entre Discovery confirmado, ficha lanzada directamente y encargo local documentado. Conservar clave, versión del encargo y requisitos. Una vía sin contrato confirmado permite trabajo asistido y nunca adquiere permisos implícitos. Si cambia un brief tras encolar, mostrar la diferencia antes de reutilizarlo.
- Proponer divisiones por resultados comprobables cuando haya entregas independientes. Mantener el vínculo con el encargo para medir su coste y riesgo conjuntos. Usar 3.2 como ejemplo de varios contratos (política, entrega y canales). Agrupar cambios inseparables y evitar repetir el pipeline completo por archivo. El conjunto conserva todos sus controles.
- En SDD y ODD, impedir que una reformulación del plan elimine un criterio esencial o amplíe permisos sin decisión explícita. Si falta evidencia, explicar el hueco y permitir trabajo asistido.
- Probar que una tarea bien definida llega al Builder sin otra consulta y que una ambigüedad de producto se resuelve antes de gastar un turno de implementación.

### [P0] 3.3b · Revisar correcciones por cambio y auditar el conjunto final [DONE]
<!-- key: revision-incremental-y-auditoria-final -->
**Requiere** 3.3 y 4.1. **Entrada** `core/orchestrator.py`, `core/verification.py` y `core/workflows.py`.

Tras una corrección, comprobar el diff desde la revisión rechazada, las superficies afectadas y las regresiones asociadas. Reutilizar evidencia solo si siguen vigentes sus entradas. Ampliar la revisión si cambia el alcance, el verificador o una dependencia.
- Exigir una auditoría profunda independiente del conjunto final contra la base y el contrato para automejoras y cambios de alto riesgo. Una auditoría completa ya válida para ese mismo candidato satisface el requisito sin otra llamada. Cualquier crítico nuevo bloquea.
- Comparar en el banco dos correcciones locales y una interacción peligrosa entre cambios. Comprobar que se detecta el defecto cruzado, que una revisión obsoleta no autoriza entrega y que se reduce el trabajo repetido frente al flujo anterior. Si falta saldo para la revisión final, pausar.

### [P0] 3.4 · Demostrar cada requisito con pruebas ejecutadas [OPEN]
<!-- key: evidencia-ejecutada-por-criterio -->
Partir de 3.3 y 3.3b. Al revisar una entrega quiero ver qué se probó, en qué versión y qué sigue sin demostrar.
- **Ya entregado**: preparación **A** (Factory 81 y Harness 11, [guía](modules/project-preparation.md)), ausencias y bloqueos en recibos (Specs 65 y 68), enlace de invariantes y pruebas por criterio incluyendo web (Specs 70, 71 y 72), evidencia visible y UX de revisión en `kband` (Specs 77 y 92) y lectura fiel de criterios del plan con encabezados numerados y `target_literal` (Spec 90).
- **Pendiente**: contrastar la preparación **A** con recibos reales en un encargo de producción (controles inactivos y órdenes sustituidas o fuera del plan), ampliar la cobertura automática de `visual-check`/Playwright donde corresponda (ver investigación en curso sobre pruebas visuales en Harness/Factory) y comprobar en un caso real la demostración de interacción móvil con control de JavaScript roto sin llamadas extra a modelos.

### [P0] 3.5 · Resolver fallos y reanudar sin supervisión continua [OPEN]
<!-- key: autonomia-excepciones-presupuesto -->
Con 3.4 y el tope único de llamadas (Spec 89), delegar decisiones técnicas reversibles dentro del alcance y cerrar las barreras de análisis estático y verificación.
- **Ya entregado**: recuperación de auditoría cortada (Spec 74), causa determinista de reintento (Spec 78), Ruff temprano en Claude Code y OpenCode con regla hexagonal `TID251` activa en `compass-factory` ([módulo](modules/early-feedback.md), Spec 84) y pausa unificada por llamadas/revisión con «Continuar con 5 más» idempotente (Spec 89).
- **Activo ahora · medir B**: observar en un encargo real con OpenCode y DeepSeek (`TID251` activo) cuántos defectos desaparecen dentro del turno, cuánto ruido genera y qué llega a Verify antes de valorar otros proveedores.
- **Activo ahora · C · Proteger las comprobaciones** (pendiente de autorización): comparar base y candidato en un caso real de control retirado o debilitado (`TID251`, Ruff, `check:tokens` o comandos obligatorios). Distinguir una actualización normal de dependencia. Ante incertidumbre, revisión. Impedir que el agente se autorice a rebajar una protección obligatoria sin prohibir archivos enteros.
- **Siguiente tras B y C**: contrastar fallos concretos con la base en el mismo entorno (aislar la reparación previa sin editar pruebas ajenas ni omitir checks), manejar cuota temporal con espera o alternativa autorizada y ensayar dos fichas ya autorizadas en orden con tope conjunto, parada y recuperación (sin aprobaciones en lote ni grafo general de dependencias).

### [P1] 3.6 · Decidir el riesgo por impacto y calibrarlo antes de activar [OPEN]
<!-- key: riesgo-por-impacto-y-alcance -->
Con 3.4 y 4.1 comparar en core/risk_gate.py la política vigente con una función pura compartida por simulación, revisión y entrega. Distinguir elegibilidad técnica, permiso humano y bloqueo. Registrar versión, motivos, evidencia y revisión antes de conocer el resultado humano.
- Considerar permisos, criticidad, reversibilidad, alcance e integridad del verificador. Separar producción, pruebas, documentación, generados y dependencias. El tamaño informa. Probar 399/400/401 equivalentes, 1.500 líneas de tests aditivos, una línea de permisos, una migración y pérdida de aserciones. Proteger también instrucciones de gobierno.
- Comparar en sombra con factory bench y entregas observadas. Mostrar falsos permisos y bloqueos con denominadores y casos desconocidos. Una aprobación aislada no prueba corrección. Sin datos suficientes o con falsos permisos pendientes mantener revisión humana.
- Sustituir el veto universal solo tras calibrar. Activar por repositorio, categoría, entorno y versión con autorización y entrega exacta de 3.7 probada. Ensayar desactivación entre decisión y envío, suspensión por regresión y vuelta a revisión manual. Factory y Harness siempre exigen aprobación individual.

### [P1] 3.7 · Verificar la integración y el despliegue de la revisión aprobada [OPEN]
<!-- key: integracion-final-verificada -->
Usar 3.5 y la decisión en sombra de 3.6. Empezar por dos ramas verdes incompatibles entre sí. Reutilizar adapters/gh_pr_delivery.py, CI y scripts/release.py.
- Comprobar la combinación vigente de base y candidato, autorización, pruebas y CI requerido. Si cambia la base renovar lo invalidado. Una revisión sustituida requiere aprobación nueva. Confirmar la fusión real exactamente una vez incluso tras reintento.
- Tras fusionar comprobar SHA servido, salud y comportamiento funcional. Ante error detener, notificar con evidencia y recuperar la versión anterior si es reversible. Escalar migraciones y acciones irreversibles. Probar HTTP 200 con versión errónea, fallo funcional y entorno sin permiso.
- En entorno desechable reproducir un consumidor autorizado de Discovery a servicio activo y una automejora detenida hasta aprobación exacta. Incluir reinicio y decisión nueva. Registrar en 3.1 pruebas, coste e intervenciones. Diferenciar simulación y producción.

## Phase: [P0] Bloque 4 · Aprender de incidentes y proponer mejoras [OPEN]
<!-- key: phase-bloque-4-bench-y-automejora -->
Prevenir reincidencias con cambios comprobables. Empezar 4.2 tras 3.5. Reservar 4.3 para una pregunta de coste concreta. Seguir docs/brain/ejecucion-bloques-3-4.md. Toda mejora de Factory o Harness termina esperando aprobación humana de la revisión exacta.

### [P0] 4.1 · Banco de regresiones sin inferencia y comando factory bench [DONE]
<!-- key: factory-bench-tareas-reales -->
**Requiere** Spec 31, independiente del bloque 3. **Entrada** `cli.py`, `core/acceptance_report.py`, `tests/test_acceptance_pipeline.py` y `specs/31-cuota-fail-fast-y-recuperacion-cancelled/`.

Congelar primero cinco casos internos en `evals/factory-bench/`. Partir de cuota dura frente a transitoria, omisión de comprobaciones frontend, aceptación de cola, PWA sin JavaScript y cambios de riesgo por tamaño.
- Añadir una traza saneada del rescate de 3.2 con controles de rechazo repetido, corrección válida y defecto cruzado. Mantener el banco ejecutable aunque alguna política siga pendiente.
- Guardar por caso origen, versión base, entrada saneada, resultado esperado independiente y control negativo. Ejecutar contra dos versiones de reglas en entornos desechables sin red, proveedor, credenciales ni cola de producción.
- Informar por caso detección, regresión, bloqueo erróneo, resultado inconcluso y duración. Repetir con igual entrada debe producir el mismo veredicto. Incorporar el historial de diffs desde Spec 25 para 3.6 sin tratar la clasificación antigua como verdad.
- Entregar comando reproducible, salida legible y JSON, con fallo detectable en automatización al introducir una regresión de control. Funcionar en un clon sin historial completo usando ejemplos congelados y declarar ausencias.

### [P0] 4.2 · Convertir incidentes en mejoras verificadas y propuestas de PR [OPEN]
<!-- key: incidentes-regresiones-reincidencia -->
**D · Primera automejora bajo demanda** (pendiente de autorización). Reutilizar los dos casos del incidente 64 que la spec 73 congeló en factory bench. Probar en contenedor aislado la protección mínima con un caso defectuoso, uno válido y controles protegidos. Medir llamadas evitables y coste de mantenimiento.
- Distinguir la falta de bwrap en base y candidato de un fallo exclusivo del candidato. Conservar el bloqueo por un MAJOR aunque el informe añada seis comprobaciones sin hallazgos previos. Rechazar un cierre sin prueba válida y cualquier candidato que debilite la prueba o el verificador. Usar datos sintéticos.

Después de D, separar la detección de oportunidades de su investigación. Ver docs/brain/ejecucion-bloques-3-4.md.
- Registrar señales deterministas de cada intento con 3.1, 3.4, 3.5 y early_feedback, sin llamada de IA por tarea. Agrupar por proyecto, etapa y causa conocida. Separar reintento, recurrencia entre tareas y defecto posterior atribuible. Conservar evidencia saneada, gasto, intervención y lagunas de seguimiento.
- Priorizar defectos graves o repetidos. Un agente separado, bajo demanda y con presupuesto reservado, investiga fallos, rescates, reintentos y éxitos con coste o avisos anómalos. Tratar extractos acotados y saneados como datos no fiables, aislados por proyecto. Presentar evidencia, hipótesis y prueba propuesta para que Carlos decida qué promover.
- Preferir diseño o API, luego análisis estático, verificación e instrucciones breves si hace falta juicio. Retirar reglas ruidosas. Corregir en el proyecto afectado o en Factory si falla el motor. Generalizar en Harness solo tras demostrar utilidad en otro proyecto compatible sin transferir datos privados.
- Con autorización y presupuesto, preparar una única PR por propuesta en rama aislada. Mostrar en kband y PR el incidente, fallo anterior, prueba corregida, regresiones, coste y reversión. Sin recursión, cambios de sus propios permisos o presupuesto, fusión ni despliegue automáticos.
- Probar rechazo, revisión sustituida y aprobación del SHA exacto con proveedor simulado. Detenerse ante rechazo o resultado inconcluso. Un cambio de SHA invalida la aprobación. Mantener la entrega manual hasta 3.7 y la aprobación humana de Factory y Harness. Medir aceptación, falsos positivos y reaparición tras integrar.
- Reservar el muestreo de éxitos ordinarios para consultas acotadas con cuota propia y las comparaciones de proveedores para 4.3. Diferir el análisis periódico a fase 5, sujeto a resultados medidos, autorización explícita y presupuesto separado.

### [P2] 4.3 · Optimizar coste por entrega útil sin perder calidad [OPEN]
<!-- key: bench-agentico-presupuestado -->
Después de 4.2 y 3.7, partir de una hipótesis medible con datos de 3.1. Ejemplo: ¿compensa el refutador en ODD? Separar comparaciones con proveedor de las regresiones deterministas de 4.1.
- Congelar encargo, base, entorno y verificador, reservar casos independientes y variar un factor. Medir primer intento, reintentos, intervención, errores, tokens y coste por entrega útil. Separar cuota y coste desconocido de gasto cero.
- Ensayar sin proveedor real. Exigir cero llamadas sin reserva, corte al límite y ninguna promoción automática ante incertidumbre o pérdida de calidad. Experimentos de pago solo con autorización aparte. Publicar comandos, resultados y límites.

## Phase: [P2] Validación comercial · Primer encargo de pago [ARCHIVED]
<!-- key: phase-validacion-comercial -->
Archivada el 2 de enero de 2027: la búsqueda de un producto comercial queda en pausa según [`ejecucion-bloques-3-4.md`](ejecucion-bloques-3-4.md) y pasa a [`deferred.md`](deferred.md#4-validación-comercial-y-primer-encargo-de-pago). Mantener contactos y datos comerciales fuera del repositorio público.

### [P2] Comparar demanda, alternativas y canales para el primer piloto [DONE]
<!-- key: estudio-inicial-demanda-piloto -->
Se compararon 38 encargos publicados, 16 referencias locales y 12 alternativas. Se prepararon una muestra sintética, una simulación de costes y un guion de validación. El estudio y la hoja de cálculo permanecen en local. Las referencias públicas no demuestran intención de compra.

### [P2] Investigar comercio con asistentes de IA y elegir el primer experimento [ARCHIVED]
<!-- key: investigar-comercio-asistentes -->
Conclusión del 27 de diciembre de 2026: es muy difícil meter cabeza en la conexión de webs con asistentes de IA. Los asistentes ya encuentran y comparan productos sin una integración propia. Lo que sigue es la hipótesis anterior.

Explorar la adopción temprana de asistentes de compra o reserva en webs existentes. La pregunta inicial es qué consigue un cliente al pegar una URL desde una cuenta gratuita en el móvil y qué aportaría una integración. Comparar con el recorrido actual del comercio.
- Contrastar WebMCP, MCP, Agentic Commerce Protocol, enlaces de carrito o reserva y asistente integrado. Registrar fuentes vigentes, dispositivos, planes, región, permisos, límites y competencia nativa. Separar lo documentado, lo probado y lo simulado.
- Proponer una demo privada previa al contacto con una muestra del catálogo público. Distinguir lo que se puede enseñar sin acceso de lo que exige colaboración. Identificar un resultado medible para el negocio.
- Comparar pago único, cuota y servicio a medida. Estimar coste por demo, instalación y soporte con y sin planes adicionales. Dejar una recomendación de sector, plataforma, acción, precio de prueba y criterio de descarte, o explicar por qué conviene esperar.

### [P2] Validar una necesidad antes de construir [ARCHIVED]
<!-- key: validar-primer-encargo -->
Archivada el 2 de enero de 2027: en pausa junto a la fase comercial ([`deferred.md`](deferred.md#4-validación-comercial-y-primer-encargo-de-pago)).

Tras elegir el experimento, el operador decide si preparar la demo, abrir un proyecto e iniciar contactos. Priorizar presentaciones de confianza y agencias. Conservar los pedidos personalizados como alternativa.
- Comparar la tarea con y sin ayuda en ejemplos equivalentes. Medir pasos, tiempo, errores y resultado. No ejecutar compras, reservas ni mensajes reales en la demostración.
- Contrastar el valor con negocios y proponer un piloto acotado. Distinguir interés por la demo, aceptación de precio, cobro y repetición.
- Medir horas de captación, entrega y soporte. Considerar convertir el servicio en producto tras repetirlo en un segundo negocio con margen suficiente.
