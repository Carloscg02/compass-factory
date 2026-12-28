# Encargo 70

Lee spec.md y plan.md de specs/70-evidencia-aceptacion. TDD vertical, rojo ejecutado antes de cada comportamiento, mínimo verde. Sin commits ni docs. Archivos permitidos: src/compass_factory/core/verification.py, opcionalmente core/criterion_evidence.py, tests/test_criterion_evidence.py nuevo y solo añadir aserciones al final de test_sdd_pipeline_refines_propagates_and_checks_auto_merge en tests/test_criteria_integration.py. No cambiar aserciones ni fixtures previos.

- [x] CA-1 · Presentación por criterio con estado breve y sin mensaje contradictorio. Mantener prefijos y vetos de la 68. Para contratos sin invariantes conservar la salida.
  - **Prueba Observada**: `test_mixed_contract_links_invariant_result_and_marks_pending_by_id` y `test_contract_without_invariants_keeps_spec_68_reading`.
- [x] CA-2 · Identidad exacta, duplicados, fallos, errores, ausencia, mezcla de tipos y modos. Usar criterios estructurados, nunca prosa. Nada de reejecutar ni inferir aserciones.
  - **Prueba Observada**: `test_only_coherent_invariant_criterion_links_structured_scenario_id`, `test_duplicate_and_contradictory_receipts_do_not_demonstrate_success` y `test_fail_error_absence_and_global_error_stay_distinguished`.
- [x] CA-3 · Control de vigencia y huellas, intento y lectura tras JSON. Recibos incoherentes no demuestran éxito.
  - **Prueba Observada**: `test_stale_candidate_fingerprint_and_attempt_expire_receipt` y `test_checked_digest_from_docs_only_consolidation_keeps_receipt_valid`, que fallaba antes.
- [x] CA-4 · Añadir comprobación sobre la PR capturada en la integración existente (escenario queue-dependencies). Si el doble no permite observar la PR, usa el recibo persistido y el formateador público. Ejecutar pytest de tests/test_criterion_evidence.py tests/test_criteria_integration.py tests/test_evidence_coverage_gap.py y ruff check src tests. Informa de los rojos y verdes.
  - **Prueba Observada**: `test_sdd_pipeline_refines_propagates_and_checks_auto_merge`, que fallaba sobre la 69.

Ahorra contexto. Usa lecturas parciales de verification.py líneas 778-1001, models.py solo dataclasses pertinentes, tests/test_criteria_integration.py líneas 50-85 y 270-385. No leer orquestador entero ni historial. La idea del borrador antiguo ya está recogida en la spec. No usar red ni servicios reales. Si un problema obliga a salir del alcance, para y explica.

## Prueba observada

- Codex diseñó la spec, dirigió la implementación y una corrección. Se quedó sin cuota y Claude continuó. DeepSeek implementó las tres rondas.
- Hallazgo del relevo: tras consolidar documentos el motor mueve `candidate_digest`, y el criterio salía CADUCADO en una entrega normal. La integración no lo veía porque su etapa final no escribía nada. Ahora escribe `docs/brain/handoff.md`: rojo antes, verde después, igual que el caso unitario con `checked_digest`.
- Primera auditoría de Claude, sobre 5c36635: un MAJOR. El resultado en `shadow` llegaba al agente que consolida. Corregido por Claude, agotadas las dos rondas de DeepSeek: solo lo recibe en `enforce`. `test_agents_only_read_the_result_when_the_mode_is_enforce` fallaba antes.
- Segunda auditoría, sobre bcbdc57: APPROVED con dos MINOR sobre el turno de preguntas. Se retiró ese cambio, que no cerraba la vía existente, y se corrigió el texto.
- MENOR aceptado: si un recibo corrupto repite un escenario, todos los criterios `invariant` salen como duplicados. Nunca atribuye un éxito y la configuración ya rechaza IDs repetidos.
- Suite de Python: 2.232 en verde. Ruff y `compass check` correctos.
- Escenario real de la cola, en una copia temporal: `parent independent idle child` da PASS vinculado a CA-1, el orden incorrecto da FAIL y el recibo obsoleto da caducidad.
