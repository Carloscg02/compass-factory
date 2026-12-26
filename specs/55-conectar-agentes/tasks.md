# Tareas · Spec 55

- [x] T1 · Claude con su programa oficial y Antigravity, en la jaula (CA-5, CA-6, CA-7)
  - **Prueba Observada**: `pytest tests/test_chat_installed.py` → 23 pasan. Con los programas reales y un repositorio hostil: Antigravity contesta en 2-5 s, sigue la conversación tras cerrarlo, lee capturas y no escribe ni ejecuta nada del repositorio; Claude, contra una API simulada, solo pide `Read`, `Grep` y `Glob`, reanuda, se detiene y borra sin restos.
- [x] T2 · Conectar y desconectar cuentas desde el servicio (CA-1, CA-2, CA-3, CA-4)
  - **Prueba Observada**: mismo archivo y `pytest tests/test_chat_proxy.py -k accounts` → pasan. Con los tres programas reales: el enlace de cada proveedor sale en 0,5-1,2 s, un código falso se rechaza y no queda cuenta. 43 cambios a propósito en el código: 42 detectados y uno equivalente (al parar el servicio, el intento ya se cancela solo).
- [x] T3 · «Tus agentes» en Hilo nuevo (CA-1, CA-8)
  - **Prueba Observada**: `vitest run chatAccounts` → 6 pasan. `playwright test chat-accounts` → 4 pasan a 375 y 1280 px, en claro y oscuro, sin errores de consola ni de accesibilidad. Capturas revisadas.
- [x] T4 · Instalación (CA-7)
  - **Prueba Observada**: `pytest tests/test_chat_deploy.py` → 12 pasan. El CI permite ahora espacios aislados anidados: sin eso fallaban allí las 12.
- [x] T5 · Suite completa, auditoría independiente y cerebro
  - **Prueba Observada**: suite Python completa sin fallos, 241 pruebas de web y `playwright test` → 167 pasan, 1 saltada ajena. Auditoría independiente: `APPROVED` en la segunda pasada, tras corregir uno alto y cinco medios con prueba. Tres de sus menores se corrigieron después.
- [ ] T6 · Cuentas reales en el VPS (CA-9, `manual-only`: las conecta la persona)
