# Tareas · 60

- [x] T1 · CA-2 y CA-5. Errores separados de huecos.
  - **Prueba Observada**: `tests/test_order_contract.py` y `web/tests/unit/LaunchSheet.test.tsx`. Una ruta inválida detiene el lanzamiento y una pregunta sin responder no.
- [x] T2 · CA-1. Un solo botón.
  - **Prueba Observada**: una idea sin criterios ni rutas se lanza sin confirmar, también a 375 y 1280 px.
- [x] T3 · CA-3 y CA-4. Encargo a la fase de spec.
  - **Prueba Observada**: la spec recibe lo que falta, el Builder no, y un criterio escrito sigue siendo obligatorio.
- [x] T4 · Auditoría independiente. La primera ronda encontró tres fallos mayores: un aviso que dejaba de ser cierto al editar, criterios vacíos y criterios sin prueba que perdían su texto. Aprobada en la segunda.
  - **Prueba Observada**: 1796 pruebas de Python y 272 de la web en verde sobre `c6859f9`.
