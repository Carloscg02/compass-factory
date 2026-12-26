# Tareas · Spec 59

- [x] T1 · La web en los cuatro agentes (CA-1, CA-2, CA-3, CA-4)
  - **Prueba Observada**: `pytest tests/test_chat_agents.py tests/test_chat_installed.py tests/test_chat_general.py` → pasan. opencode real en la jaula buscó, abrió dos páginas de GitHub, las citó con enlace y no pudo crear un archivo. Los programas reales, sin cuenta: Claude anuncia `WebFetch` y `WebSearch`; Codex acepta `web_search = live` y rechaza un valor inventado.
- [x] T2 · Chats sin proyecto (CA-5, CA-6)
  - **Prueba Observada**: `pytest tests/test_chat_general.py` → 6 pasan, con el servicio y kband reales y un agente simulado.
- [x] T3 · Pantalla (CA-7, CA-8)
  - **Prueba Observada**: `vitest run` → 275 pasan. `playwright test` → 197 pasan y una se salta; de ellas, 4 nuevas a 375 y 1280 px, en claro y oscuro, sin errores de consola ni de accesibilidad.
- [x] T4 · Regresión
  - **Prueba Observada**: suite de Python → 1.791 pasan. `ruff`, `tsc`, `eslint` y `check:tokens` limpios.
- [ ] T5 · Auditoría independiente
- [ ] T6 · Entrega: `chat.sh install` y `master`. Espera a que el operador lo pida
- [ ] T7 · Codex, Claude y Antigravity con la cuenta de la persona (CA-9, `manual-only`)
