# Tareas · Spec 57

- [x] T1 · Red de la jaula (CA-6)
  - **Prueba Observada**: `pytest tests/test_chat_net.py` → 30 pasan. Desde dentro de la jaula, este servidor y la salida directa están cerrados. Con los programas reales, los tres inicios de sesión y las respuestas pasan por el proxy.
- [x] T2 · Permiso, copia y cambios (CA-1, CA-2, CA-3, CA-5, CA-7)
  - **Prueba Observada**: `pytest tests/test_chat_work.py` → 15 pasan, con copias que traen filtros, ganchos, `fsmonitor`, repositorios dentro, enlaces y carpetas cerradas. opencode y Antigravity reales crean un archivo, ejecutan una orden y no alcanzan el puerto del chat.
- [x] T3 · Del cambio al PR (CA-4)
  - **Prueba Observada**: `pytest tests/test_chat_deliver.py` → 7 pasan, con un remoto local y un GitHub simulado. El repositorio de la fábrica queda igual: archivos, ramas y copias de trabajo.
- [x] T4 · Pantalla (CA-8)
  - **Prueba Observada**: `vitest run` → 259 pasan. `playwright test` → `chat-work`, 6 pasan a 375 y 1280 px, en claro y oscuro, sin errores de consola ni de accesibilidad. Capturas revisadas.
- [x] T5 · Regresión
  - **Prueba Observada**: suite de Python → 1.297 pasan. 59 cambios a propósito en el código: 58 detectados y uno sin efecto.
- [ ] T6 · Auditoría independiente y despliegue
- [ ] T7 · PR real desde el servidor (CA-9, `manual-only`)
