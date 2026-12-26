# Tareas

- [x] T1 · CA-1 a CA-5, CA-9. Freno por encargo en el orquestador.
  - **Prueba Observada**: antes del cambio, `tests/test_review_breaker.py` reproducía las cinco construcciones de la 3.2 en los seis órdenes posibles. Después se detiene tras la segunda en todos. La tarea que converge a la primera corrección termina sin pausa.
- [x] T2 · CA-6 a CA-8. Pausa, decisión única y veto de fusión.
  - **Prueba Observada**: `tests/test_review_breaker.py` comprueba que la tarea dependiente sigue en cola, que un número de pausa usado se rechaza, que no se puede aprobar ni saltar la revisión y que una disputa aprobada no se fusiona sola. Al adaptar una prueba anterior se detectó que el aviso perdía el detalle del fallo y se corrigió.
- [x] T3 · CA-6 y CA-7. CLI, API y Telegram.
  - **Prueba Observada**: `tests/test_review_pause_channels.py` crea una pausa real y la resuelve por cada canal. Un botón antiguo de Telegram no reanuda. La API responde 409 al aprobar o repetir.
- [x] T4 · CA-6 y CA-10. kband.
  - **Prueba Observada**: `web/tests/e2e/review-pause.spec.ts` pasa a 375 y 1280 px sin desbordamiento ni errores de consola. Se revisó además la captura móvil.
- [x] T5 · Correcciones de la primera auditoría.
  - **Prueba Observada**: la auditoría pidió cambios. El diagnóstico fallaba si el workflow de la pausa dejaba de existir, saltar una revisión sin respuesta permitía la fusión automática y la prueba de ese veto no podía fallar. Hay pruebas nuevas para cada caso y las tres mutaciones que sobrevivían ahora se detectan.
- [x] T6 · Correcciones de la segunda auditoría.
  - **Prueba Observada**: la instrucción de foco llegaba también a una primera construcción interrumpida por cuota. Ahora solo aparece mientras hay un rechazo sin resolver, y no tras un plan nuevo. Una construcción perdida al caer el worker también impide la fusión automática. La prueba del bucle sin Builder ahora llega al bucle.
- [x] T7 · Tercera auditoría y consolidación.
  - **Prueba Observada**: auditoría independiente APPROVED sobre `7634a7c`, sin hallazgos críticos ni mayores. 1119 pruebas de Python en verde y ocho mutaciones detectadas. Queda un hallazgo menor en el registro de cobertura.
