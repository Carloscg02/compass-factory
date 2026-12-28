# Tareas y pruebas de la spec 68

El encargo original al constructor se conserva en 06de5f4. Las ocho pruebas de `tests/test_evidence_coverage_gap.py` fallan con el código de 063039b y pasan con el cambio. Los recorridos usan agentes simulados y comandos locales.

- [x] CA-1 · Contrastar cero criterios y tres notas en planificación y después de verificar.
  - **Prueba Observada**: `test_prose_order_with_pending_notes_warns_in_summary_and_pr` y `test_pending_notes_gap_survives_green_verify_in_sdd_and_odd` en ambos flujos. Tres fallos iniciales. En verde se conserva cada nota y el aviso aunque pasen los comandos.
- [x] CA-2 · Conservar la diferencia entre contrato vacío y dato histórico ausente.
  - **Prueba Observada**: `test_processed_empty_contract_differs_from_historical_receipt_without_criteria` y `test_new_verify_receipt_without_criteria_or_notes_shows_the_gap`. Dos fallos iniciales de integración. Tras la corrección ambos flujos guardan el contrato vacío sin crear pasos y la lectura histórica permanece intacta.
- [x] CA-3 · Distinguir declaraciones de resultados individuales.
  - **Prueba Observada**: `test_declared_criteria_warn_about_individual_coverage_in_summary_and_pr` y `test_confirmed_protected_criteria_are_not_reported_as_zero`. Dos fallos iniciales. Se conservan el veto manual y el criterio confirmado omitido por el plan.
- [x] CA-4 · Comprobar compatibilidad.
  - **Prueba Observada**: Ruff sin incidencias. 2.207 pruebas Python recogidas y 2.207 aprobadas en 48 lotes, incluidas las de criterios, riesgo y aprobación humana. Sin cambios web. No se probó en producción.
