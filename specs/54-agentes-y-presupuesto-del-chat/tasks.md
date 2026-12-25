# Tareas · Spec 54

- [x] T1 · Reservar, devolver y conciliar las llamadas del chat (CA-1, CA-2, CA-3, CA-5)
  - **Prueba Observada**: `pytest tests/test_chat_budget.py` → 21 pasan. Cubre hilos nuevos, de ficha y de tarea, mensajes y fichas pedidas.
- [x] T2 · El servicio exige la reserva (CA-4)
  - **Prueba Observada**: mismo archivo. Una reserva inventada por el navegador se ignora, y sin reserva el servicio no pregunta.
- [x] T3 · Codex y Claude en la jaula, cuenta e instalación (CA-6)
  - **Prueba Observada**: mismo archivo y `pytest tests/test_chat_deploy.py -k paid` → 1 pasa. Ensayo con los programas reales y claves falsas: arrancan con el modo y el modelo fijados, ni los ganchos ni los servidores MCP de un repositorio hostil se ejecutan, tampoco al reanudar, y dicen que la cuenta no es válida en 18 s (Codex) y 7 s (Claude). Borrar el hilo borra la sesión en los dos. opencode real con claves puestas en su configuración: cuenta como de pago.
- [x] T4 · Saldo en pantalla (CA-7)
  - **Prueba Observada**: `vitest run chatBudget` → 4 pasan. `playwright test chat-budget` → 4 pasan a 375 y 1280 px, en claro y oscuro. Capturas revisadas.
- [x] T5 · Suite completa, auditoría independiente y cerebro
  - **Prueba Observada**: suite Python completa sin fallos, 235 pruebas de web y `playwright test` → 163 pasan, 1 saltada ajena. Auditoría independiente: `APPROVED` en la segunda pasada, tras corregir dos fallos con prueba. Sus menores se corrigieron después.
