# Tareas · Spec 59

- [x] T1 · La web en los cuatro agentes (CA-1, CA-2, CA-3, CA-4)
  - **Prueba Observada**: `pytest tests/test_chat_agents.py tests/test_chat_installed.py tests/test_chat_general.py` → pasan. opencode real en la jaula buscó, abrió dos páginas de GitHub, las citó con enlace y no pudo crear un archivo. Los programas reales, sin cuenta: Claude anuncia `WebFetch` y `WebSearch`; Codex acepta `web_search = live` y rechaza un valor inventado.
- [x] T2 · Chats sin proyecto (CA-5, CA-6)
  - **Prueba Observada**: `pytest tests/test_chat_general.py` → 6 pasan, con el servicio y kband reales y un agente simulado.
- [x] T3 · Pantalla (CA-7, CA-8)
  - **Prueba Observada**: `vitest run` → 275 pasan. `playwright test` → 197 pasan y una se salta; de ellas, 4 nuevas a 375 y 1280 px, en claro y oscuro, sin errores de consola ni de accesibilidad.
- [x] T4 · Regresión
  - **Prueba Observada**: suite de Python → 1.791 pasan. `ruff`, `tsc`, `eslint` y `check:tokens` limpios.
- [x] T5 · Correcciones de la primera auditoría (`REQUEST_CHANGES`: 2 altos, 1 medio, 2 menores) (CA-4, CA-10, CA-11)
  - **Prueba Observada**: opencode real, al pedirle `http://127.0.0.1:4096/session`, recibe `401`; sin la contraseña devuelve sus conversaciones. `pytest tests/test_chat_general.py tests/test_chat_agents.py tests/test_chat_installed.py` → pasan, con casos nuevos de la carpeta aparte, su cuenta, el borrado en las dos y el aviso en cada arranque.
- [x] T6 · Segunda auditoría
  - **Prueba Observada**: `VERDICT: APPROVED` en `bd57081`, con 3 menores. Corregidos después, sin otra auditoría: la cuenta renovada en un chat general vuelve antes de preguntar al agente qué modelos tiene, y el error al desconectar nombra todas las carpetas. Queda aceptado que en los hilos que cambian código el aviso se repite en cada mensaje. Con `--max-live` mayor que 1, dos hilos vivos del mismo agente pueden renovar la cuenta a la vez.
- [ ] T7 · Entrega: `chat.sh install` y `master`, pedida por el operador el 27-12-2026
- [ ] T8 · Codex, Claude y Antigravity con la cuenta de la persona, y qué abre `read_url` (CA-9, `manual-only`)
