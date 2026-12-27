# Tareas

- [x] CA-1 a CA-5 · Contraste con la base.
  - **Prueba Observada**: `tests/test_base_failure.py`, con pytest y Git reales, sin red ni proveedores. Una herramienta ausente en la base detiene la tarea con una sola construcción. Al instalarla y repetir la comprobación, la misma construcción se entrega.
  - **Corrección durante la prueba**: la primera versión detenía cualquier fallo compartido. `test_budget_breaker_overshoot_preserves_check_error_and_retry_feedback` mostró que una prueba en rojo en la base puede ser el propio encargo.
- [x] Primera auditoría de Codex, sobre 6807bdd. Corregido con prueba en rojo previa: el mensaje real de bwrap, el resumen de pytest sin motivo, dos fallos de una misma prueba y la repetición que recogía la suite entera.
- [x] Revisión por dos ejes, sobre c171563. Corregido: una causa demasiado amplia, asignaciones con espacios y, lo más grave, detenerse cuando el candidato tenía además un fallo que el resumen no mostraba.
- [x] Segunda auditoría de Codex, sobre bf31a54. Corregido con prueba en rojo previa. El contraste se recorta: solo repite pytest y solo reconoce excepciones concretas. La causa se lee en la sección de su prueba, el nombre de una prueba no cambia la recomendación y se cuenta el tiempo de repetir.
- [x] Revisión por dos ejes, sobre ab86a97. Corregido: una orden que solo entiende la shell hacía saltar una excepción en la verificación, y la misma causa en el cuerpo y el cierre de una prueba se leía como ambigua.
- [ ] Auditoría de Codex sobre estas últimas correcciones: sin solicitudes disponibles.
