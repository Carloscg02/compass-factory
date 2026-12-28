# Encargo 72

Lee spec.md de specs/72-web-por-criterio y el código de la 71: core/criterion_tests.py (entero) y core/criterion_evidence.py. TDD: cada comportamiento con su prueba en rojo antes. Código mínimo y legible, sin patrones nuevos. Sin commits ni docs.

Archivos permitidos: src/compass_factory/core/criterion_tests.py, core/criterion_evidence.py, core/models.py (solo CriterionTest), core/verification.py (solo serializar y leer CriterionTest), core/criteria.py y core/contract.py (solo el texto de `objetivo`), core/orchestrator.py (solo donde `_run_command_stage` lee el informe), web/vite.config.ts, web/playwright.config.ts y tests/test_criterion_tests.py. Las aserciones anteriores se conservan, salvo la de una prueba citada que falta en el recibo: antes contaba como ausente y ahora como pendiente.

- [x] CA-1 · `cited_tests` reconoce además rutas `.ts .tsx .js .jsx .mts .cts .mjs .cjs`. Los títulos llevan espacios, comas y paréntesis. Si `target` trae citas entre comillas invertidas, cada una es una cita. Si no, el título llega hasta el final, o hasta otra cita separada por coma o punto y coma. Quita `./` inicial. El reconocimiento de `.py` no cambia. Comprueba también que un criterio escrito en Markdown y otro en el bloque `contrato` llegan enteros a `cited_tests` con un título como `Filtro > oculta (todo), y vuelve`.
  - **Prueba Observada**: `test_cited_tests_collects_web_citations_with_full_titles` y `test_markdown_and_contract_keep_web_target_title_intact`.
- [x] CA-1, CA-2 y CA-3 · `read_web_report(text, cited) -> tuple[CriterionTest, ...] | None`, función pura. None si no es un JSON de Vitest ni de Playwright. Formatos reales:
  - **Prueba Observada**: `test_read_web_report_maps_vitest_results_and_file_errors`, `test_read_web_report_rejects_ambiguous_leaf_titles`, `test_read_web_report_maps_playwright_projects_titles_and_statuses` y `test_several_web_reports_keep_the_worst_result_and_ignore_the_unreadable`.
  - Vitest: `{"testResults":[{"name":"/ruta/absoluta/web/tests/unit/A.test.tsx","assertionResults":[{"ancestorTitles":["Grupo"],"title":"hace algo","status":"passed"}]}]}`. Estados: passed es pass, failed es fail, y skipped, pending, todo o disabled son skipped. Un archivo que no carga llega con `status` failed y sin assertionResults: sus citas son error.
  - Playwright: `{"config":{"rootDir":"/ruta/absoluta/web/tests/e2e"},"suites":[{"title":"a.spec.ts","file":"a.spec.ts","specs":[],"suites":[{"title":"Grupo","file":"a.spec.ts","specs":[{"title":"hace algo","tests":[{"projectName":"mobile","status":"expected","expectedStatus":"passed","results":[{"status":"passed"}]}]}]}]}]}`. El título de la suite de primer nivel es el archivo y no forma parte de la cita. Estados: expected con expectedStatus passed y flaky son pass, unexpected es fail, y skipped o expected con otro expectedStatus son skipped.
  - El archivo coincide si la ruta absoluta termina en `/` más la ruta citada. El título coincide exacto con la cadena completa unida por ` > `, o con el título final si en ese archivo solo lo tiene una cadena. Si el título final es ambiguo, absent. Prueba primero el título literal, y solo si no existe interpreta un `[proyecto]` final.
  - `CriterionTest` gana `project: str = ""`. Un resultado por cita y proyecto. Vitest no tiene proyecto. Dentro del mismo proyecto cuenta el peor.
- [x] CA-4 · En `_run_command_stage`, antes de limpiar `staging_dir`, si hay citas web se leen los archivos regulares `criterion-tests-*.json` de esa carpeta (sin seguir enlaces y de hasta 20 MB). Se unen los de pytest y los web. Cada lector recibe solo sus citas: `.py` para pytest y el resto para la web. Con varios informes web, una cita ausente en uno y presente en otro toma el presente, y absent solo queda si falta en todos. Si no hubo ningún informe, `criterion_tests` sigue siendo None. Si no hubo informe web, esas citas no se guardan.
  - **Prueba Observada**: `test_real_web_report_shows_both_playwright_projects`, `test_real_web_target_without_report_stays_pending` y `test_playwright_projects_count_worst_and_show_in_pr_row`.
  - En criterion_evidence.py, una cita que no está en el recibo es pending con motivo «sin informe de pruebas». Orden: fail, error, absent, pending, skipped, pass. La fila añade los proyectos cuando los hay, por ejemplo `mobile: PASS, desktop: FAIL`.
  - Serializa `project` solo si no está vacío. Los recibos de la 71 se leen igual.
  - Prueba con el orquestador real reutilizando `_run_real_flow`: un test_cmd que no es pytest escribe un JSON de Playwright en `$COMPASS_ARTIFACTS_DIR/criterion-tests-playwright.json`. La PR muestra los dos proyectos.
- [x] CA-5 · En web/vite.config.ts y web/playwright.config.ts: con COMPASS_ARTIFACTS_DIR, reporters por defecto más json hacia `criterion-tests-vitest.json` y `criterion-tests-playwright.json` en esa carpeta. Sin la variable, igual que ahora.
  - **Prueba Observada**: `npm run test` y `npm run test:e2e` con la variable dejan los dos informes, y `read_web_reports` encuentra en ellos una prueba de cada herramienta, en móvil y escritorio.
- [x] CA-1 · En la guía de `criteria.py` y la plantilla de `contract.py`, añade en pocas palabras que en Vitest y Playwright se cita `ruta.test.ts::título completo`.
  - **Prueba Observada**: texto de la guía y de la plantilla, sin prueba propia.

Ejecuta: .venv/bin/python -m pytest -q tests/test_criterion_tests.py tests/test_criterion_evidence.py tests/test_criteria_integration.py tests/test_evidence_coverage_gap.py tests/test_orchestrator_verification_evidence.py; .venv/bin/ruff check src tests; y npm --prefix web run typecheck. Informa de cada rojo y verde.

No leas el orquestador entero: `_run_command_stage` empieza hacia la línea 4797. Si algo no encaja, para y explica.

## Tras la auditoría de Codex

- [x] Seis hallazgos corregidos en la rama de la 73: archivo de otra aplicación, reintentos sin éxito, título repetido fuera de un grupo, informes que se pisaban, herramienta no ejecutada y orden de las citas.
  - **Prueba Observada**: `test_web_results_never_come_from_another_test_file_or_a_retry_that_failed`, `test_citations_are_read_whole_and_in_any_order` y dos ejecuciones seguidas de Playwright, una por proyecto, con los dos resultados conservados.
- [x] Segunda revisión, sobre esas correcciones · Cuatro hallazgos: ruta relativa de otro proyecto de Playwright, cita descartada en silencio, repetición de la verificación (retirada) y archivo sin pruebas.
  - **Prueba Observada**: las dos pruebas anteriores, ampliadas con cada caso.
