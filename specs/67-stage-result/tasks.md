# Tareas

- [x] CA-1 · Caracterización, en un commit solo de pruebas (7d9b869).
  - **Prueba Observada**: `tests/test_stage_results.py`, 36 en verde con el motor sin tocar. Los 33 escenarios recorren todos los `return` y `raise` de las tres etapas.
- [x] CA-2 · `StageResult` en `core/models.py`: `outcome`, `feedback`, `stopped`, `auto_merge` y `decision`. Un commit por tipo de etapa.
  - **Prueba Observada**: trazas completas de los 33 escenarios comparadas con las del motor de 7d9b869 en cada commit, sin diferencias tras normalizar identificadores, fechas y duraciones. Un revisor independiente lo repitió sobre 1ea846c.
- [x] CA-3 · Ninguna prueba existente ha cambiado.
  - **Prueba Observada**: respecto a 9cbe609, en `tests/` solo hay tres archivos nuevos. Suite completa: 2.159 en verde sobre 1ea846c.
- [x] Retirado el antiguo `_run_agent_stage`, que nadie llamaba. Su nombre pasa a `_run_agent_stage_with_decision`.
  - **Prueba Observada**: ninguna referencia al método en `src` ni en `tests` antes de retirarlo. La auditoría de Codex sobre e6d7e32 lo confirmó.
- [x] Revisión por dos ejes, sobre 1ea846c. Sin cambios de comportamiento. Corregido: la tabla no guardaba los textos ni la parada por un fallo de la base. Se volvió a obtener con el motor de 7d9b869.
  - **Prueba Observada**: `tests/stage_exits.txt` y suite de Python, 2.159 en verde sobre e6d7e32.
- [x] Auditoría de Codex sobre e6d7e32: aprobada sin hallazgos.
  - **Prueba Observada**: 2.355 comparaciones entre los dos motores, iguales en resultados, errores y orden de llamadas.
- [x] Recolocado sobre la versión corregida de las specs 65 y 66. Las líneas de `src` que cambian son las mismas que auditó Codex. Los SHA anteriores están en la etiqueta local `respaldo-67-e6d7e32`.
  - **Prueba Observada**: trazas completas de los 33 escenarios idénticas entre el motor de la base y este. En la tabla solo cambia `failure-on-the-base`, porque el fallo compartido ya no detiene la tarea. Se obtuvo con el motor de la base.
