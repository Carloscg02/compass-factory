# Comprobación de la 75
- [x] CA-1 · Contadores de entregas por intervención.
  - **Prueba Observada**: test_interventions_partition_only_useful_tasks_per_group distingue tres grupos y conserva autonomous. En 120 permutaciones de cinco tareas la suma fue siempre cuatro.
- [x] CA-2 · Aprobación, ayuda, rescate, recibos repetidos e historial incompleto.
  - **Prueba Observada**: la misma prueba combina un fallo, un reintento, dos recibos de fusión y aprobación final. test_open_pr_with_feedback_is_not_an_assisted_delivery registra feedback y PR abierta sin sumar entregas.
- [x] CA-3 · Texto y JSON.
  - **Prueba Observada**: test_text_report_prints_each_intervention_counter verifica dos grupos. 56 pruebas de informe y división en verde.
