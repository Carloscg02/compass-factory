# Encargo 70

Lee spec.md y plan.md de specs/70-evidencia-aceptacion. TDD vertical, rojo ejecutado antes de cada comportamiento, mínimo verde. Sin commits ni docs. Archivos permitidos: src/compass_factory/core/verification.py, opcionalmente core/criterion_evidence.py, tests/test_criterion_evidence.py nuevo y solo añadir aserciones al final de test_sdd_pipeline_refines_propagates_and_checks_auto_merge en tests/test_criteria_integration.py. No cambiar aserciones ni fixtures previos.

- [ ] CA-1 · Presentación por criterio con estado breve y sin mensaje contradictorio. Mantener prefijos y vetos de la 68. Para contratos sin invariantes conservar la salida.
- [ ] CA-2 · Identidad exacta, duplicados, fallos, errores, ausencia, mezcla de tipos y modos. Usar criterios estructurados, nunca prosa. Nada de reejecutar ni inferir aserciones.
- [ ] CA-3 · Control de vigencia y huellas, intento y lectura tras JSON. Recibos incoherentes no demuestran éxito.
- [ ] CA-4 · Añadir comprobación sobre la PR capturada en la integración existente (escenario queue-dependencies). Si el doble no permite observar la PR, usa el recibo persistido y el formateador público. Ejecutar pytest de tests/test_criterion_evidence.py tests/test_criteria_integration.py tests/test_evidence_coverage_gap.py y ruff check src tests. Informa de los rojos y verdes.

Ahorra contexto. Usa lecturas parciales de verification.py líneas 778-1001, models.py solo dataclasses pertinentes, tests/test_criteria_integration.py líneas 50-85 y 270-385. No leer orquestador entero ni historial. La idea del borrador antiguo ya está recogida en la spec. No usar red ni servicios reales. Si un problema obliga a salir del alcance, para y explica.
