# Tareas · Spec 52

- [x] T1 · Envío firmado, dispositivos y avisos por enseñar (CA-2, CA-3, CA-4)
  - **Prueba Observada**: `pytest tests/test_chat_notices.py` → 37 pasan. `openssl` acepta la firma recibida por un servicio de avisos falso.
- [x] T2 · Motor y rutas (CA-1, CA-5)
  - **Prueba Observada**: mismo archivo, con los dos servidores reales. Un servicio de avisos lento o caído no retrasa la respuesta.
- [x] T3 · Service worker, pantalla y canal en vivo (CA-5, CA-6, CA-7, CA-8)
  - **Prueba Observada**: `vitest run chatNotices` → 22 pasan, con el archivo real del service worker.
- [x] T4 · Recorrido completo en navegador (CA-1, CA-2, CA-9)
  - **Prueba Observada**: `playwright test chat-notices` → 6 pasan a 375 y 1280 px. Respuesta sin mirar, envío, despertar del service worker real y aviso visible con el nombre del hilo. Capturas revisadas.
- [x] T5 · Suite completa, auditoría independiente y cerebro
  - **Prueba Observada**: suite de Python completa, 210 pruebas de la web y 153 en navegador pasan (1 saltada, ajena). Auditoría independiente: primera pasada con dos fallos (un móvil sin red perdía el aviso; dos dispositivos firmaban dos veces), corregidos; segunda pasada `VERDICT: APPROVED`. Sus dos detalles menores también se han corregido.
- [ ] T6 · Aviso real en un iPhone (CA-10), por la persona
