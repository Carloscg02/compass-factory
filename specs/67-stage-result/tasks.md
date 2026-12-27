# Tareas

- [x] CA-1 · Caracterización. `tests/test_stage_results.py` y `tests/stage_exits.txt`, escritos con el motor sin tocar: 33 escenarios que recorren todos los `return` y `raise` de las etapas.
- [x] CA-2 · `StageResult` en `core/models.py`: `outcome`, `feedback`, `stopped`, `auto_merge` y `decision`. Un commit por tipo de etapa. En cada uno, las trazas completas de los 33 escenarios fueron idénticas a las del motor original.
- [x] CA-3 · Ninguna prueba existente ha cambiado. Solo `named()` en `tests/stage_exits.py`, que lee la forma del resultado.
- [x] Retirado `_run_agent_stage`, que nadie llamaba, y su nombre pasa a `_run_agent_stage_with_decision`.
- [ ] Auditoría de Codex: sin solicitudes disponibles.
