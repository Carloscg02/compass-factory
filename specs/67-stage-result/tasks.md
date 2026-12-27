# Tareas

- [x] CA-1 · Caracterización, en un commit solo de pruebas (7d9b869).
  - **Prueba Observada**: `tests/test_stage_results.py`, 36 en verde con el motor sin tocar. Los 33 escenarios recorren todos los `return` y `raise` de las tres etapas.
- [x] CA-2 · `StageResult` en `core/models.py`: `outcome`, `feedback`, `stopped`, `auto_merge` y `decision`. Un commit por tipo de etapa.
  - **Prueba Observada**: trazas completas de los 33 escenarios comparadas con las del motor de 7d9b869 en cada commit, sin diferencias tras normalizar identificadores, fechas y duraciones. Un revisor independiente lo repitió sobre 1ea846c.
- [x] CA-3 · Ninguna prueba existente ha cambiado.
  - **Prueba Observada**: respecto a 9cbe609, en `tests/` solo hay tres archivos nuevos. Suite completa: 2.159 en verde sobre 1ea846c.
- [x] Retirado el antiguo `_run_agent_stage`, que nadie llamaba. Su nombre pasa a `_run_agent_stage_with_decision`.
- [x] Revisión por dos ejes, sobre 1ea846c. Sin cambios de comportamiento. Corregido: la tabla no guardaba los textos ni la parada por un fallo de la base. Se volvió a obtener con el motor de 7d9b869.
- [ ] Auditoría de Codex: sin solicitudes disponibles.
