# Pruebas de la 74

- [x] CA-1 · Conservar solo filas completas.
  - **Prueba Observada**: tests/test_cut_audit.py y test_audit_tolerance.py en rojo sobre la base. En el caso de la 65 cortado por la mitad se conserva el único bloqueo completo. Al cortar después del segundo objeto aparecen ambos.
- [x] CA-2 · Descartar ambigüedades.
  - **Prueba Observada**: tests/test_cut_audit.py prueba comillas, texto previo, claves repetidas y segundo encabezado. Barrido local adicional de 448 posiciones de corte con comillas, salto de línea escapado y caracteres Unicode. Se observan exactamente las filas terminadas.
- [x] CA-3 · Conservar revisión, motivo y bloqueos anteriores sin autorizar acciones.
  - **Prueba Observada**: test_a_cut_report_preserves_context_and_retry_without_touching_previous_findings y test_a_cut_fragment_is_not_reused_in_the_next_review_with_a_new_revision pasan.
- [x] CA-4 · Sin nuevos efectos.
  - **Prueba Observada**: 148 pruebas de auditoría en verde, incluidas las de recuperación sin repetir el constructor. Solo cambia la lectura de diagnóstico en core/audit_findings.py.
- [x] CA-3 · Regresión detectada por Claude al recibir un comentario previo o dos informes completos.
  - **Prueba Observada**: los dos casos de `test_complete_reports_in_an_invalid_envelope_keep_their_diagnostics` fallaban en 4355396. Ahora mantienen todas las filas válidas como no confirmadas. La restricción del prefijo solo se aplica a la recuperación parcial.
