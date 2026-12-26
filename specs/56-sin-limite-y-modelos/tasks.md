# Tareas · Spec 56

- [x] T1 · Sin tope por defecto (CA-1, CA-2)
  - **Prueba Observada**: `pytest tests/test_chat_budget.py` → pasan. Cuatro mensajes a un agente con cuenta sin `chat_calls` no dejan ninguna fila en `budget_calls`; con tope, todo como antes.
- [x] T2 · Elegir modelo y razonamiento al empezar y a mitad de hilo (CA-3, CA-4, CA-5, CA-6)
  - **Prueba Observada**: `pytest tests/test_chat_choices.py` → 14 pasan. Con los programas reales: Antigravity y opencode anuncian sus modelos en unos 2,5 s y cambian dentro de la misma conversación; Claude, contra una API simulada, pide Opus y después Haiku. Codex no los dice sin cuenta. 25 cambios a propósito en el código: 24 detectados y uno sin efecto (el modo queda excluido por dos sitios). Tras la auditoría, los niveles de razonamiento son los del modelo elegido: opencode real cambia de lista con cada modelo.
- [x] T3 · Pantalla (CA-7)
  - **Prueba Observada**: `vitest run` → 248 pasan. `playwright test` → 167 pasan y 1 saltada ajena; `chat-choices` → 4 pasan a 375 y 1280 px, en claro y oscuro, sin errores de consola ni de accesibilidad. Capturas revisadas.
- [x] T4 · Auditoría independiente
  - **Prueba Observada**: tres pasadas; la última, sobre `7eda27a`, sin hallazgos: `VERDICT: APPROVED`. Playwright completo → 171 pasan y 1 saltada ajena; tras los últimos arreglos, `chat-choices`, `chat-accounts`, `chat-budget` y `chat-manage` → 20 pasan.
- [ ] T5 · Cuentas reales en el VPS (CA-8, `manual-only`: las conecta la persona)
