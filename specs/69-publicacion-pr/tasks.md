# Comprobación de la 69

Encargo de construcción en 6fad1af. El puerto de prueba devuelve resultados controlados sin crear PR reales.

- [x] CA-1 · Caracterizar las tres rutas de publicación.
  - **Prueba Observada**: `tests/test_candidate_pr.py` pasa sus 12 casos antes y después de la extracción. Tres recorridos comprueban argumentos, permisos, URL anterior y recibida, acción y trazas de éxito.
- [x] CA-2 · Rechazar URL ajena o ilegible en los tres recorridos.
  - **Prueba Observada**: en copias temporales de 1927d72 y del candidato, omitir la comparación del repositorio rompe exactamente los seis casos de `test_bad_delivery_url_is_not_success_nor_adopted`. Los otros seis siguen pasando. Con la comparación activa, los doce pasan.
- [x] CA-3 · Conservar las políticas de error.
  - **Prueba Observada**: `test_approval_keeps_authorization_errors_distinct_from_publication_errors` distingue 403, 409 y fallo genérico. `tests/test_orchestrator_pr_delivery.py`, `tests/test_human_approval_merge.py` y `tests/test_order_contract.py` pasan en la suite.
- [x] CA-4 · Centralizar la publicación sin cambiar la preparación del candidato.
  - **Prueba Observada**: revisión del diff con una llamada al puerto y tres llamadas a `_deliver_pr`. Ruff sin incidencias. Python recoge 2.219 casos y los 49 lotes suman 2.219 aprobados. Sin cambios web ni de adaptadores.
