# Tareas · Spec 51

- [x] T1 · Almacén: buscar, renombrar, borrar, contador y sesiones pendientes (CA-1, CA-3, CA-4, CA-8)
  - **Prueba Observada**: `pytest tests/test_chat_manage.py` → 16 pasan. 300 hilos con 10 MB se recorren en medio segundo. Tras borrar, el texto no está en `chat.db` ni en su WAL. Reiniciar después de borrar no hace perder mensajes a una pantalla dormida.
- [x] T2 · Motor, agente y rutas (CA-2, CA-5, CA-6, CA-9)
  - **Prueba Observada**: mismo archivo y `tests/test_chat_agents.py`, con jaula real. Veinte roturas a propósito: todas se detectan.
- [x] T3 · Pantallas (CA-7, CA-10)
  - **Prueba Observada**: `vitest run` y `playwright test chat-manage` a 375 y 1280 px, en claro y oscuro. Capturas revisadas.
- [x] T4 · Ensayo con opencode real (CA-5)
  - **Prueba Observada**: 24-12-2026, en local. Se borra un hilo en 0,05 s y su sesión desaparece de opencode en 3,6 s; las demás siguen y `chat.db` no conserva el texto.
- [x] T5 · Suite completa, auditoría independiente y cerebro
  - **Prueba Observada**: 24-12-2026. Suite de Python completa, 188 pruebas unitarias web y 147 en navegador. Auditoría: `REQUEST_CHANGES` (1 grave: restos del texto tras un segundo borrado), corregida, y `APPROVED` en la segunda pasada. Sus cuatro detalles menores se corrigieron con su prueba.
