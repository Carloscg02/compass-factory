# Tareas

- [x] CA-1 a CA-5 · Contraste con la base.
  - **Prueba Observada**: `tests/test_base_failure.py`, con pytest y Git reales, sin red ni proveedores. Una herramienta ausente en la base detiene la tarea con una sola construcción. Al instalarla y repetir la comprobación, la misma construcción se entrega.
  - **Corrección durante la prueba**: la primera versión detenía cualquier fallo compartido. `test_budget_breaker_overshoot_preserves_check_error_and_retry_feedback` mostró que una prueba en rojo en la base puede ser el propio encargo.
- [x] Primera auditoría de Codex, sobre 6807bdd. Corregido con prueba en rojo previa: el mensaje real de bwrap, el resumen de pytest sin motivo, dos fallos de una misma prueba y la repetición que recogía la suite entera.
- [x] Revisión por dos ejes, sobre c171563. Corregido: una causa demasiado amplia, asignaciones con espacios y, lo más grave, detenerse cuando el candidato tenía además un fallo que el resumen no mostraba.
- [ ] Auditoría de Codex sobre las correcciones.
