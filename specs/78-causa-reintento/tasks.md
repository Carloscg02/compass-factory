# Verificación de la 78

- [x] CA-1 · Distinguir entorno, rechazo, protocolo y cuota.
  - **Prueba Observada**: test_checker_failure_cause_and_next_repeat reprodujo ocho fallos con dos verificadores. test_audit_receipt_and_next_repeat cubre el protocolo, fallo técnico, rechazo, cuota y límite de espera. Con 21 salidas sintéticas distribuidas como las observadas antes en producción, el informe pasó de 21 checks a 17 checks y 4 de infraestructura. No se consultó la VPS.
- [x] CA-2 · Comparar reanudación, gasto y revisión.
  - **Prueba Observada**: test_reopen_preserves_candidate_and_attempts_to_final_review en ODD y SDD muestra 127, repetición correcta, corrección y pausa al segundo rechazo. Tras reanudar solo se llama al auditor sobre la misma revisión. test_cut_audit_quotes_quota_but_repeats_only_the_auditor reproduce una reanudación explícita. test_mixed_check_failure_still_judges_the_candidate conserva el rechazo en ambos órdenes. test_unreviewable_correction_is_not_started conserva el límite de llamadas.
- [x] CA-3 · Preservar el comportamiento operativo.
  - **Prueba Observada**: 125 pruebas del área en verde. Comparación en memoria de rejects_candidate con 765418e en 14.700 combinaciones de etapa, estado, código, runner, error y rol, sin diferencias.
