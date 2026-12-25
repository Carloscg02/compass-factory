# Tareas · Spec 55

- [x] T1 · Claude con su programa oficial y Antigravity, en la jaula (CA-5, CA-6, CA-7)
  - **Prueba Observada**: `pytest tests/test_chat_installed.py` → 17 pasan. Con los programas reales y un repositorio hostil: Antigravity contesta en 2-5 s, sigue la conversación tras cerrarlo, lee capturas y no escribe ni ejecuta nada del repositorio; Claude, contra una API simulada, solo pide `Read`, `Grep` y `Glob`, reanuda, se detiene y borra sin restos.
- [x] T2 · Conectar y desconectar cuentas desde el servicio (CA-1, CA-2, CA-3, CA-4)
  - **Prueba Observada**: mismo archivo y `pytest tests/test_chat_proxy.py -k accounts` → pasan. Con los tres programas reales: el enlace de cada proveedor sale en 0,5-1,2 s, un código falso se rechaza y no queda cuenta. 29 cambios a propósito en el código: 28 detectados y uno equivalente (al parar el servicio, el intento ya se cancela solo).
- [x] T3 · «Tus agentes» en Hilo nuevo (CA-1, CA-8)
  - **Prueba Observada**: `vitest run chatAccounts` → 5 pasan. `playwright test chat-accounts` → 4 pasan a 375 y 1280 px, en claro y oscuro, sin errores de consola ni de accesibilidad. Capturas revisadas.
- [x] T4 · Instalación (CA-7)
  - **Prueba Observada**: `pytest tests/test_chat_deploy.py` → 12 pasan. El CI permite espacios aislados anidados para poder ejecutarlas también allí.
- [ ] T5 · Suite completa, auditoría independiente y cerebro
- [ ] T6 · Cuentas reales en el VPS (CA-9, `manual-only`: las conecta la persona)
