# Encargo 71

Lee spec.md de specs/71-pruebas-por-criterio. TDD: cada comportamiento con su prueba en rojo antes. Código mínimo y legible, sin patrones nuevos. Sin commits ni docs. No cambies aserciones ni fixtures existentes.

Archivos permitidos: src/compass_factory/core/criterion_tests.py (nuevo), core/criterion_evidence.py, core/models.py, core/verification.py, core/base_failure.py (solo para renombrar `_pytest_at` a `pytest_at` y usarla), core/orchestrator.py (solo `_run_command_stage` y, si hace falta, un método auxiliar) y tests/test_criterion_tests.py (nuevo).

- [x] CA-3 · En core/criterion_tests.py, funciones puras:
  - **Prueba Observada**: `test_with_report_only_changes_a_clear_pytest_without_a_junit_report` y `test_non_pytest_test_cmd_is_left_unchanged`.
  - `cited_tests(contract) -> tuple[str, ...]`: identificadores `ruta.py::prueba` (admite `Clase::prueba` y `[caso]`) que citan los `target` de los criterios EXISTING_TEST y NEW_SEAM_TEST. Quita `./` inicial y comillas invertidas. Sin repetidos.
  - `with_report(command) -> str | None`: si `base_failure.pytest_at(command)` reconoce un pytest claro y no lleva ya `--junitxml` ni `--junit-xml`, devuelve la orden con ` --junitxml="$COMPASS_ARTIFACTS_DIR/criterion-tests.xml" -o junit_family=xunit1` al final. Si no, None. La variable la expande el shell, también dentro del contenedor.
  - En `_run_command_stage`: calcula el contrato de criterios antes de ejecutar (mueve arriba el bloque que obtiene `command_criteria`, sin cambiar su lógica). Si hay pruebas citadas, `staging_dir` existe y `with_report(config.commands.test_cmd)` no es None, ejecuta con una copia de config cuyo test_cmd es el nuevo. Después, antes de cualquier otro uso de `report`, restaura en `report.results` la orden original. Si la orden aparece en `report.failure_summary`, restáurala también. Lee el informe antes de que se limpie `staging_dir`.
- [x] CA-1 y CA-2 · `read_report(text, cited) -> tuple[CriterionTest, ...] | None`: None si el XML no se puede leer. Usa los atributos file, classname y name de cada testcase. `CriterionTest(id, status)` en models.py, con status pass, fail, error, skipped o absent. Un caso parametrizado cuenta para su función. Entre varios casos gana el peor: fail, error, skipped, pass. xfail llega como skipped. Un fallo en teardown puede llegar como segunda entrada de la misma prueba.
  - **Prueba Observada**: `test_read_report_understands_what_pytest_really_writes`, `test_test_criterion_takes_worst_cited_result_and_names_the_test`, `test_test_criterion_pending_reasons_are_short_and_distinct` y `test_test_criterion_applies_same_validity_rules`.
  - `VerificationEvidence.criterion_tests: tuple[CriterionTest, ...] | None = None`. None significa que no hubo informe. Serializa y lee en verification.py con tolerancia a recibos antiguos y a datos corruptos (None).
  - En criterion_evidence.py: un criterio de prueba con identificadores citados toma el peor resultado de los suyos (absent va entre error y skipped). Sin informe, solo archivo o sin cita: pendiente, con motivo breve distinto en cada caso. Aplica las mismas reglas de vigencia que ya hay para obsoleto, intento y huella del candidato, sin duplicarlas. Reutiliza `_STATE_LABELS`: añade `skipped` como OMITIDO. La fila nombra la prueba.
  - El desglose por criterio se muestra si hay invariantes o si `criterion_tests` no es None. En otro caso se conserva el texto de la 68. En el resumen compacto, si no hay invariantes, el agente también lo recibe: son comprobaciones normales.
- [x] CA-4 · Pruebas con el orquestador real, SubprocessChecker y pytest de verdad sobre un repositorio temporal: prueba citada que pasa, prueba citada con skip y suite verde, y un test_cmd que no es pytest y no cambia. Comprueba que el recibo guarda la orden original, que pytest se ejecuta una sola vez y que el árbol del candidato no cambia. Toma como modelo `test_sdd_pipeline_refines_propagates_and_checks_auto_merge` en tests/test_criteria_integration.py (líneas 270-425), pasando `artifact_store=LocalArtifactStore(...)` al orquestador; en tests/test_base_failure.py hay ejemplos con pytest real y artefactos.
  - **Prueba Observada**: `test_real_pytest_cited_test_passes_and_report_is_read_once` y `test_real_pytest_cited_test_skipped_reports_omitted_with_green_suite`.

Ejecuta: .venv/bin/python -m pytest -q tests/test_criterion_tests.py tests/test_criterion_evidence.py tests/test_criteria_integration.py tests/test_evidence_coverage_gap.py tests/test_base_failure.py tests/test_orchestrator_verification_evidence.py, y .venv/bin/ruff check src tests. Informa de cada rojo y verde.

Ahorra contexto: no leas el orquestador entero. `_run_command_stage` empieza en la línea 4796 y acaba en la 4965. Si algo no encaja, para y explica.

## Tras la auditoría de Codex

- [x] Cinco hallazgos corregidos en la rama de la 73: casos filtrados, citas cortadas, órdenes y configuraciones que desactivan o ya eligen el informe, raíz distinta y lectura segura del archivo.
  - **Prueba Observada**: `test_a_filtered_suite_does_not_prove_every_case`, `test_citations_are_read_whole_and_in_any_order`, `test_the_report_is_only_asked_for_when_names_start_at_the_project` y `test_a_candidate_report_is_never_followed_nor_waited_for`.

- [x] CA-3 y CA-4 · Respetar el fin de opciones de pytest sin volver a ejecutar la verificación.
  - **Prueba Observada**: `test_with_report_only_changes_a_clear_pytest_without_a_junit_report` y `test_pytest_end_of_options_runs_original_command_once` fallaron en 0104912. El segundo acababa en pausa tras dos construcciones rechazadas. Corregido, pasa una vez con la orden original y sin informe. La prueba de una orden Python ajena a pytest usa `-B` para no escribir bytecode en el candidato temporal. 31 pruebas del módulo y 2.269 de la suite Python pasan.
