# Contrato de criterios observables (`Spec 25`)

Implementado en la **Spec 25 (`25-contrato-criterios-discovery-planificador`)** integrando el vocabulario cerrado de verificación de `compass-harness` (`specs/09-task-verification-and-criteria/spec.md`) en Discovery, planificadores SDD/ODD, `RiskGate` y `VerificationEvidence` con **0 llamadas LLM adicionales** y **100 % retrocompatibilidad** con `factory.db`.

## Del plan a Verify

La [spec 90](../../../specs/90-criterios-verificables/spec.md) incorpora `parse_planned_criteria` para la salida de `spec` y `explore`. Acepta Markdown, un bloque `contrato` o la [variante YAML del piloto TID251](../../../specs/90-criterios-verificables/plan.md#caso-observado-reducido), incluidos encabezados numerados (por ejemplo `### 4. Criteria Verification Contract`). El contrato de lanzamiento conserva su formato y su autoridad.

El orquestador reserva los IDs previos y de los archivos modificados antes de numerar filas YAML. Las fuentes de una misma etapa conservan las incidencias y los conflictos vetan la aprobación automática. Un refinamiento explícito posterior puede corregirlos.

Verify persiste `target_literal` para que un objetivo YAML conserve el identificador de prueba hasta el recibo. Las rutas de pytest son relativas a la raíz del repositorio. El prefijo `./` puede producir falsos ausentes en JUnit. Los recibos históricos conservan su interpretación. [Resultados y límites de la validación](../../../specs/90-criterios-verificables/tasks.md#cierre-local).

## Vocabulario Cerrado de Vehículos

Definido en `VerificationVehicleKind` ([`core/models.py`](../../../src/compass_factory/core/models.py)):

1. `existing-test`: criterio ya cubierto por tests nativos existentes del producto.
2. `new-seam-test`: criterio que `build`/`implement` debe demostrar con un test nativo nuevo en costuras públicas.
3. `invariant:<id>`: escenario externo registrado en `config.acceptance.scenarios` cuando `acceptance.mode != "off"`.
4. `visual-check`: verificación visual o captura móvil asociada al candidato (`Spec 23` / Playwright / Agent Eyes).
5. `manual-only`: requisito sin prueba automática viable; exige nota en `Registro de Cobertura Pendiente` y **veta `auto_merge`** si `essential=True`.

## Arquitectura y Costuras Públicas

- **Dominio puro ([`core/criteria.py`](../../../src/compass_factory/core/criteria.py) + [`core/models.py`](../../../src/compass_factory/core/models.py))**:
  - `parse_verification_vehicle` / `active_acceptance_scenarios`: validan el vocabulario cerrado e impiden inventar `invariant:<id>` no registrados (tratando `mode == "off"` como cero invariantes activos).
  - `parse_criteria_markdown` / `extract_criteria_from_context_brief`: extraen criterios en formato Discovery (`---DISCOVERY_BRIEF---`), encabezados (`### CA-x: ...`), listas en negrita (`- **CA-x · ...**`), líneas inline (`|`) y tablas Markdown junto con `Registro de Cobertura Pendiente` (incluidos encabezados numerados y marcadores vacíos `Ninguna...`/`Ningún...`), deduplican por ID y aíslan `Latest Structured Brief:` para que turnos antiguos de conversación no pisen criterios ya refinados.
  - `merge_criteria_contracts` / `extract_criteria_from_worktree`: fusionan Discovery -> Planificador (`spec`/`explore`) por `id` limpiando cobertura pendiente obsoleta de criterios ya automatizados, y leen solo archivos `specs/**/spec.md` del worktree presentes en `changed_files` con bloqueo anti-*traversal*.
  - `format_discovery_invariants_context` / `format_criteria_prompt_context`: inyectan el catálogo de invariantes reales y el contrato activo sin llamadas LLM extra.
- **Discovery y Orquestación ([`core/discovery.py`](../../../src/compass_factory/core/discovery.py), [`core/orchestrator.py`](../../../src/compass_factory/core/orchestrator.py), [`workflows/*.yaml`](../../../src/compass_factory/workflows/sdd.yaml))**:
  - **Discovery**: `start_session` y `_execute_reply` inyectan los invariantes registrados en `build_discovery_prompt`.
  - **SDD y ODD**: `spec` y `explore` reciben invariantes + contrato inicial y persisten el contrato refinado desde stdout y/o `spec.md`; `build`/`implement` y el Auditor limpio (`code_audit`/`review`, incluso tras `REQUEST_CHANGES` sin fugar revisiones previas) reciben el contrato; `consolidate` queda excluido. `_NON_AGENT_STEP_RUNNERS` excluye `criteria_contract`, `operational_context` y `human_governance` de `attempt_counts`, `_latest_handoff_summary` (preservando intacto `Explore Stage Handoff:` en ODD) y `_capture_labels`.
- **Gate y Evidencia ([`core/risk_gate.py`](../../../src/compass_factory/core/risk_gate.py), [`core/verification.py`](../../../src/compass_factory/core/verification.py))**:
  - `evaluate_risk(..., criteria=...)` impide `auto_merge` (`auto_merge_allowed=False`, `requires_human_approval=True`) con `"criteria:essential-manual-only"` o `"criteria:validation-issues"` manteniendo `LOW_RISK` salvo otros disparadores; un `manual-only` con `essential=False` no bloquea `auto_merge`.
  - `VerificationEvidence.criteria` serializa/deserializa con tolerancia a recibos históricos sin `criteria` y valores JSON `null`, reflejándose en `format_pr_evidence_markdown` y `format_evidence_compact_summary`.

## Cómo leer una entrega · [Spec 68](../../../specs/68-evidencia/spec.md)

Al revisar una tarea, compara el resumen de evidencia de los diagnósticos o de la CLI con la sección `Criteria Coverage` de la PR. Los comandos contestan si la suite pasó. Para saber qué parte del encargo se comprobó hace falta además relacionar cada criterio con una aserción ejecutada en esa revisión. La 68 identifica esa limitación. La 70 cubre la aceptación estructurada y la 71 las pruebas de pytest y la 72 las de Vitest y Playwright.

| Entrada | Qué observar | Prueba en [test_evidence_coverage_gap.py](../../../tests/test_evidence_coverage_gap.py) |
|---|---|---|
| Pedir un filtro en prosa, planificar tres huecos y ejecutar una suite verde | Cero criterios identificados. El resumen cuenta las tres notas y la PR conserva su contenido. Siguen pendientes aunque pase la suite. | `test_pending_notes_gap_survives_green_verify_in_sdd_and_odd` |
| Verificar sin criterios ni notas | El recibo nuevo del encargo señala el hueco. Un recibo antiguo sin datos sobre criterios conserva su lectura original. | `test_processed_empty_contract_differs_from_historical_receipt_without_criteria` y `test_new_verify_receipt_without_criteria_or_notes_shows_the_gap` |
| Confirmar un criterio que el plan omite | La PR conserva el criterio y su prueba prevista. Falta acreditar su resultado individual. | `test_confirmed_protected_criteria_are_not_reported_as_zero` |

El orquestador conserva el contrato en el recibo de comandos. `criteria=None` indica ausencia de información. Un contrato explícito sin elementos indica cero criterios identificados. Las notas cuentan huecos registrados, no requisitos deducidos del texto. Los formateadores de `core/verification.py` explican esa diferencia sin votar en la puerta de riesgo. El aviso por sí solo no veta una fusión.

## Qué escenario se ejecutó · [Spec 70](../../../specs/70-evidencia-aceptacion/spec.md)

En Discovery, cuando el proyecto tenga el [escenario de la cola](../../../examples/factory-shadow/README.md) activo, usa `invariant:queue-dependencies` como prueba de un criterio sobre el orden de tareas. Una vez verificado el cambio, busca el ID del criterio en el resumen de evidencia o en los resultados por criterio de la PR nueva.

- Una observación positiva en `shadow` dice que el escenario devolvió la salida prevista. La decisión de fusión conserva sus reglas. Comprueba además si el escenario cubre todo lo pedido.
- Los criterios que citan pytest se leen como explica la spec 71, más abajo. Si la revisión cambia o falta la huella, no uses el resultado anterior como prueba vigente. La excepción es la consolidación que solo toca documentos: el resultado sigue valiendo y la PR indica que se comprobó antes.
- En una PR reutilizada el cuerpo conserva la revisión inicial. Contrasta el último recibo de la tarea y los comentarios de aceptación, que pueden actualizar la sección de aceptación sin repetir el desglose por criterio.

En `shadow`, el resumen que recibe el agente que consolida omite el resultado. En `enforce` lo incluye. Si preguntas por una tarea, el agente que te contesta puede leerlo en los dos modos.

La regla pura en `core/criterion_evidence.py` consulta el recibo al mostrarlo. No lanza comandos ni guarda una segunda copia. El intento identifica la verificación asociada. En `enforce` se puede volver a observar el candidato al entregar. La huella de la suite identifica la configuración registrada, sin garantizar que un ejecutable externo siga intacto.

Para reproducir el recorrido, ejecutar `.venv/bin/python -m pytest -q tests/test_criterion_evidence.py tests/test_criteria_integration.py::test_sdd_pipeline_refines_propagates_and_checks_auto_merge`. Para comprobar el escenario real, seguir el [piloto local](../../../examples/factory-shadow/README.md). La secuencia esperada es `parent independent idle child`. Al cambiar la expectativa por `parent child idle independent` debe fallar la comparación.

## Qué prueba lo demuestra · [Spec 71](../../../specs/71-pruebas-por-criterio/spec.md)

Un criterio `existing-test` o `new-seam-test` nombra su prueba exacta en `objetivo`, por ejemplo `tests/test_app.py::test_ok`, aunque todavía no exista. Discovery la pide así. Al revisar la PR, busca el criterio en «Resultados por criterio»:

| Lectura | Qué significa |
|---|---|
| PASS | Esa prueba se ejecutó y pasó. Si tiene varios casos, pasaron todos. |
| FAIL, ERROR | Falló, o no pudo prepararse o cerrarse. |
| OMITIDO | La suite puede estar en verde, pero esa prueba se saltó o su fallo está previsto (`xfail`). |
| AUSENTE | No figura en el informe. Suele indicar otro nombre o que no se escribió. |
| PENDIENTE | Se cita solo un archivo, no se entiende alguna de las citas, no hubo informe o este no basta para afirmarlo. |

PASS dice que la prueba pasó, no que compruebe lo pedido. Eso lo contrasta el Auditor. El resultado informa y no cambia riesgo ni fusión.

La fábrica añade `--junitxml` a la ejecución normal de `test_cmd`, sin repetir la suite, solo cuando hay pruebas citadas y la orden es un pytest claro. Una orden con `&&` u otra sintaxis de shell se queda como estaba y sin informe. También se respeta el fin de opciones `--`, incluso entre comillas o al final de la orden. Añadir opciones después haría que pytest las buscara como archivos. Tampoco lo pide si el proyecto ya configura el suyo, elige otra raíz o tiene una configuración de pytest más cerca de las pruebas, porque los nombres no empezarían en la raíz del repositorio. Cuando la suite filtra pruebas o se corta, una prueba con varios casos no figura como PASS: el informe no dice cuáles faltan. El recibo conserva la orden original y, por prueba, el identificador y el resultado. La lectura está en `core/criterion_tests.py` y las reglas en `core/criterion_evidence.py`.

Para reproducirlo: `.venv/bin/python -m pytest -q tests/test_criterion_tests.py`.

### Pruebas de la web · [Spec 72](../../../specs/72-web-por-criterio/spec.md)

En Vitest y Playwright, `objetivo` es la ruta desde la raíz y el título: `web/tests/e2e/chat.spec.ts::Filtro > oculta un proyecto`. Basta el último título si en ese archivo no se repite, ni siquiera en otro grupo. Los estados son los mismos. Con Playwright la fila dice qué pasó en cada proyecto, por ejemplo `mobile: PASS, desktop: FAIL`, y cuenta el peor. `[mobile]` al final limita la cita a ese proyecto.

- Si la fila solo muestra `mobile`, la prueba no se ejecutó en escritorio.
- Una prueba de Playwright que pasa al reintentar figura como PASS.
- Si ningún informe incluye el archivo citado, queda PENDIENTE: no se sabe si su herramienta llegó a ejecutarse. AUSENTE significa que el archivo sí se ejecutó y esa prueba no estaba, o que el título vale para varias.
- Vitest no distingue en su informe una prueba `it.fails`, que figura como PASS.

La fábrica no cambia las órdenes de la web. Lee los `criterion-tests-*.json` que el proyecto deja en `COMPASS_ARTIFACTS_DIR`, la carpeta de las capturas. Para activarlo en otro proyecto, copiar el reporter `json` condicionado a esa variable, con un nombre distinto en cada ejecución, de [vite.config.ts](../../../web/vite.config.ts) y [playwright.config.ts](../../../web/playwright.config.ts). Sin él, esos criterios quedan PENDIENTES y la entrega sigue igual. Un `--reporter` en la orden sustituye al de la configuración y deja la fábrica sin informe.

## Pruebas TDD

- [`tests/test_criteria_core.py`](../../../tests/test_criteria_core.py), [`tests/test_criteria_risk_and_verification.py`](../../../tests/test_criteria_risk_and_verification.py) y [`tests/test_criteria_integration.py`](../../../tests/test_criteria_integration.py) (verificación cruzada con `sdd`, `odd`, `compass-odd` y `odd-no-rdd`).

## Leer una entrega en kband · [77](../../../specs/77-evidencia-visible/spec.md)

En una tarea abre **Evidencia → Resultados por criterio**. Lee los avisos y los resultados pendientes o fallidos antes de los superados. Pulsa una fila para consultar la prueba o escenario, su intento, la huella de las fuentes comprobadas y las plataformas registradas. Si falla en móvil aunque funcione en escritorio, la fila sigue fallida. Comprueba que la prueba demuestra lo acordado. La vista no cambia permisos.

El detalle de tarea añade `criterion_evidence` desde `project_criterion_evidence`. El recibo original se conserva. Si cambia el candidato, se retiran los resultados vigentes de plataforma. Una consolidación documental puede dejar pruebas y escenarios asociados a huellas diferentes. Sin vínculo comprobable no se atribuye una revisión.

Un contrato vacío y un recibo histórico sin criterios se distinguen. Los vehículos rechazados aparecen si el diagnóstico guardado identifica el criterio descartado. Otros avisos se conservan sin atribuirles un rechazo. No se reconstruyen criterios a partir de prosa. Para reproducir la interacción, ejecutar `npm --prefix web run test:e2e -- evidence.spec.ts -g "criterion details"` con ambos proyectos. El caso usa una respuesta simulada. La API se verifica aparte con SQLite y un repositorio temporal.
