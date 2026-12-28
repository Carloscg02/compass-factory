# Tareas

- [x] CA-1 a CA-5 · Auditoría con filas sobrantes.
  - **Prueba Observada**: `tests/test_audit_tolerance.py`. Antes del cambio fallaban 36 de 38. El informe sintético con un MAJOR y seis filas ajenas llega al constructor en SDD y ODD con una sola auditoría.
- [x] CA-6 a CA-8 · Pruebas ausentes.
  - **Prueba Observada**: `tests/test_absent_evidence.py`. Antes, un flujo sin comandos se fusionaba solo. `test_low_risk_delivery_respects_auto_merge_policy` lo daba por bueno sin verificación y ahora ejecuta una comprobación real.
- [x] Primera auditoría de Codex, sobre 6807bdd: siete hallazgos en las specs 65 y 66, comprobados y corregidos con prueba en rojo previa. En esta: reintento de entrega con la auditoría desactivada, hallazgo anterior perdido al refutar, causa mal clasificada por palabras citadas y veredicto escrito en una fila sobrante.
  - **Prueba Observada**: casos `unaudited` y `foreign` de `tests/test_absent_evidence.py` y los de citas y veredictos de `tests/test_audit_tolerance.py`. Suite de Python: 2.094 en verde sobre c171563.
- [x] Revisión por dos ejes, sobre c171563. Corregido: una prueba pedida que cita código parecido a un veredicto vuelve a cerrar su hallazgo.
  - **Prueba Observada**: `tests/test_audit_tolerance.py`. Suite de Python: 2.105 en verde sobre bf31a54.
- [x] Segunda auditoría de Codex, sobre bf31a54. Corregido con prueba en rojo previa: un recibo ya caducado en la puerta que revivía al sincronizar, credenciales cortadas antes de taparlas, un informe con sangría que perdía sus bloqueos y criterios de explore mostrados como históricos.
  - **Prueba Observada**: `test_others_changes_do_not_revive_a_receipt_that_was_already_stale` y `EvidenceTab.test.tsx`. Sobre ab86a97, 2.121 de Python y 329 de Vitest en verde.
- [x] Tercera auditoría de Codex, sobre 9cbe609. Corregido: consolidar documentación tras la auditoría quitaba la fusión automática si alguien fusionaba algo ajeno. El recibo conserva en `checked_digest` lo que se comprobó.
  - **Prueba Observada**: `test_documenting_after_the_audit_keeps_what_the_audit_covered` fallaba antes. El control que cambia código al consolidar sigue sin fusionarse solo.
- [x] Cuarta auditoría de Codex, sobre c7d25be. Corregido: un veredicto entre corchetes en una fila sobrante también deja el informe inconcluso.
  - **Prueba Observada**: el caso `bracketed` de `tests/test_audit_tolerance.py` fallaba antes. El archivo completo, 54 en verde.
- [x] Quinta auditoría de Codex, sobre e8cc289. Corregido: al reintentar solo la entrega, un recibo caducado antes de sincronizar podía fusionarse solo. `stale_by_sync` guarda que caducó únicamente por traer lo ajeno. También se reconoce un veredicto entre comillas en una fila sobrante.
  - **Prueba Observada**: `test_others_changes_do_not_revive_a_receipt_that_was_already_stale` sin repetir la puerta y el caso `quoted` fallaban antes. `test_the_retry_does_not_count_what_others_merged`, ya existente, sigue en verde.
- [x] Sexta auditoría de Codex, sobre b514f7c. Corregido: el rechazo de la puerta por pruebas caducadas se respeta aunque la entrega falle otra vez, y un bloqueo crítico escrito como JSON en una fila sobrante deja el informe inconcluso.
  - **Prueba Observada**: `test_a_veto_of_the_gate_survives_another_failed_delivery` y el caso `quoted-blocker` fallaban antes. Sin el veto guardado, la primera vuelve a fallar.
- [x] Séptima auditoría de Codex, sobre 6e117a2. Corregido: un informe con filas descartadas ya no cambia la gravedad ni la ubicación de un bloqueo abierto, que antes podía cerrarse arreglando otro archivo.
  - **Prueba Observada**: `test_a_report_with_discarded_rows_does_not_move_an_open_blocker` fallaba antes. Suite de Python: 2.114 en verde sobre 6e117a2.
- [x] Novena auditoría de Codex, sobre 4ab9fd3. Corregido con una regla general: tras un informe con filas descartadas, la siguiente auditoría es completa, así que nada de lo descartado se pierde. Una etiqueta de gravedad en mayúsculas en una fila sobrante deja el informe inconcluso.
  - **Prueba Observada**: el caso `label` y `test_the_incident_reaches_the_builder_without_another_audit`, en SDD y ODD, fallaban antes. Suite de Python: 2.120 en verde sobre 4ab9fd3.

## Decisión conservada

Lo que otros fusionan mientras tanto no invalida la fusión automática si la auditoría cubre el candidato comprobado. La combinación se comprobará en 3.7.
