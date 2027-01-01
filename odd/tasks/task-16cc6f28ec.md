# Task Tracker: task-16cc6f28ec

Title: Un único límite de llamadas por tarea, con continuar desde la web

## Specs
- S1 (CA-1): El único límite es el de llamadas por tarea, 10 por defecto y configurable desde los ajustes de la web. No hay límite mensual ni bolsa de experimentos, y Discovery no descuenta de la tarea.
- S2 (CA-2): Al agotar las llamadas, la tarea queda en pausa sin iniciar otro agente, conserva su trabajo y muestra las usadas y lo que falta.
- S3 (CA-3): Continuar desde la web amplía y reanuda en un solo paso desde la etapa pendiente. Repetir la petición no amplía dos veces y un agente o bot no puede hacerlo.
- S4 (CA-4): La pausa por rechazos repetidos usa la misma pantalla, sin pedir un número, y continuar nunca falla al momento por falta de llamadas.
- S5 (CA-5): Una configuración con los campos antiguos sigue cargando y las tareas anteriores se pueden leer y continuar.
- S0 (Alcance): Se mantiene el comportamiento actual del chat; reserva previa de cada llamada y contabilización de las inciertas; estados de tarea existentes y Hilo; comprobación móvil 375 px; documentar `call-budget.md` y `review-breaker.md`.

## Tasks
- [x] T1: RED tests de costura para CA-1..CA-5 (límite único, Discovery sin descontar, pausa y continuar, freno de revisión unificado, compatibilidad).
- [x] T2: GREEN en dominio, SQLite, configuración, orquestador y API/CLI (límite único, sin mes/experimentos, pausa unificada, continuar idempotente y solo operador humano).
- [x] T3: GREEN en settings web y UI del Hilo (ajuste de 10 por defecto, saldo usado/falta, pausa unificada, Continuar con 5 más / Dejarla aquí, sin selector de correcciones).
- [x] T4: Actualizar pruebas existentes afectadas y pruebas UI/e2e (375 px, ausencia de mes/experimentos, pausa unificada).
- [x] T5: Actualizar `docs/brain/modules/call-budget.md`, `review-breaker.md` y verificar lint/tests.

## Log
- L1: Original request: "Task ID: task-16cc6f28ec
Task Title: Un único límite de llamadas por tarea, con continuar desde la web
Stage: implement
Role: worker
Skills: tdd
Instructions: Implement strictly within the `## Allowed edit surfaces` from the Explore Stage Handoff; never widen the surface on your own. For Small tasks, proceed directly with TDD; for Large tasks, first create a single lightweight tracker at `odd/tasks/<task_id>.md` containing `## Specs` (numbered `S1..Sn` quoting exact requirements verbatim without inventing scope), `## Tasks`, and `## Log` last (starting with `L1` holding the original request verbatim, then appending evidence and progress) before writing source code. Follow strict TDD: at least 1 RED test per requested rule plus 1 regression test per touched shared surface, then minimal GREEN implementation, and verify existing behaviors sharing modified code remain intact. Run lint and every test related to what you touched, including those of its callers; the next stage runs the whole suite. Close your summary with `Risk: item <1-6> (<reason>)` (explicitly check item 3 if you touched shared helpers/parsers/options) or `Risk: none`."

- L2: Implementado y verificado con TDD. Dominio: límite único `max_order_calls` (10 por defecto), campos antiguos ignorados, Discovery con cuenta propia registrada sin descontar tareas, pausa `budget_breaker` reutilizando `FAILED` recuperable, continuar idempotente con 5 llamadas o las que falten en revisión y solo actor humano; chat conserva su rama mensual. Web: `CallBudgetSection` muestra usadas/faltantes sin mes ni experimentos; `TaskRecoverySection` unifica pausas con «Continuar con 5 más»/«Dejarla aquí»; `RetryTaskSheet` sin selector de correcciones; panel de límite por tarea en Fábrica (`PATCH /api/settings/budget`). Evidencia: `pytest tests/test_call_budget_unified.py tests/test_chat_budget.py tests/test_sqlite_budget.py tests/test_budget_policy.py tests/test_call_budget_runners.py tests/test_review_breaker.py tests/test_review_pause_channels.py tests/test_order_contract.py tests/test_order_contract_channels.py tests/test_incremental_review.py tests/test_stage_results.py tests/test_chat_state.py` OK; `pytest tests/test_config_loader.py tests/test_web_api*.py tests/test_web_config_and_live_log.py tests/test_web_spa_fallback.py tests/test_cli_commands.py tests/test_cli_orchestrator.py tests/test_orchestrator*.py tests/test_task_retry.py` OK (salvo fallo de entorno preexistente al importar CLI sin PYTHONPATH en subproceso); `ruff check src tests` OK; `npm --prefix web run typecheck`, `lint`, `check:tokens`, `test` (354) OK; Playwright `call-budget.spec.ts`, `review-pause.spec.ts` (12) y `factory.spec.ts` (8) OK en 375 px y desktop.

- L3: Comprobaciones específicas pendientes completadas tras el reintento: `pytest` focalizado (`test_call_budget_unified`, `test_chat_budget`, `test_sqlite_budget`, `test_budget_policy`, `test_call_budget_runners`, `test_review_breaker`, `test_review_pause_channels`, `test_order_contract`, `test_chat_state`): 351 passed, 1 skipped; `ruff check src tests`: OK; web `typecheck`, `lint`, `check:tokens` (0 violaciones) y `test` (354) OK; Playwright `call-budget.spec.ts`, `review-pause.spec.ts` y `factory.spec.ts`: 20 passed en móvil 375 px y escritorio.

- L4: Corregidos los fallos del rechazo: `test_build_session` usa `BudgetConfig(max_order_calls=0)` para su doble sin límites; `test_worker` configura explícitamente límite 0 y verifica el mensaje de ajustes; `specs/89-limite-unico-llamadas/tasks.md` añade Prueba Observada por tarea T1..T5. Verde: `pytest tests/test_worker.py tests/test_build_session.py` → 22 passed; `ruff check src tests` OK; `compass check` → `=== COMPASS_CHECK_PASSED ===` (391 completadas válidas).

- L5: Corregido fallo E2E `EEXIST /compass-artifacts/call-budget.png`: la captura `call-budget` solo se toma una vez (estado `blocked`) para evitar escrituras concurrentes entre los casos parametrizados. Verde: `COMPASS_ARTIFACTS_DIR=/tmp/compass-artifacts-test COMPASS_EVIDENCE_LABELS=call-budget,review-pause npm --prefix web run test:e2e -- tests/e2e/call-budget.spec.ts tests/e2e/review-pause.spec.ts` → 12 passed; `lint` y `typecheck` OK; capturas `call-budget.png` y `review-pause.png` generadas.

- L6: Corregidos los 7 hallazgos de auditoría con pruebas nuevas: preview/launch usan `max_order_calls` de ajustes web; `chat_calls` ya no reactiva el tope mensual en tareas; pausa por llamadas reanuda en la etapa pendiente; continuar añade 5 más (o las necesarias) descontando déficit si bajan el tope; pausa de tokens y de llamadas se distinguen; las ampliaciones solo se registran tras validar el reintento; copy de pausa por llamadas sin rechazos ficticios. Verde: `pytest` focalizado (136 passed, 1 skipped; 245 passed; 118 passed), `ruff check src tests`, web `typecheck`, `lint`, unit `failureExplain`+`TaskRetry` (21), Playwright `call-budget`+`review-pause` (12) y `compass check` pendiente de confirmar.

- L7: `compass check` → `=== COMPASS_CHECK_PASSED ===` (391 tareas completadas válidas); capturas `call-budget.png` y `review-pause.png` generadas en móvil 375 px.
