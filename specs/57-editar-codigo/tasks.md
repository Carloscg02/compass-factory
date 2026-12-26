# Tareas · Spec 57

- [x] T1 · Red de la jaula (CA-6)
  - **Prueba Observada**: `pytest tests/test_chat_net.py` → 37 pasan. Desde dentro de la jaula, este servidor y la salida directa están cerrados. Con los programas reales, los tres inicios de sesión y las respuestas pasan por el proxy.
- [x] T2 · Permiso, copia y cambios (CA-1, CA-2, CA-3, CA-5, CA-7, CA-10)
  - **Prueba Observada**: `pytest tests/test_chat_work.py tests/test_chat_account.py` → 41 pasan, con copias que traen filtros, ganchos, `fsmonitor`, repositorios dentro, enlaces, carpetas cerradas, atributos que esconden código y 3.000 niveles de carpetas. opencode y Antigravity reales crean un archivo, ejecutan una orden y no alcanzan el puerto del chat.
- [x] T3 · Del cambio al PR (CA-4)
  - **Prueba Observada**: `pytest tests/test_chat_deliver.py` → 11 pasan, con un remoto local y un GitHub simulado. Con commits ajenos y la rama principal unida al PR, actualizarlo los conserva, también entre bloques iguales. La unión, probada con el git 2.34 del servidor. El repositorio de la fábrica queda igual: archivos, ramas y copias de trabajo.
- [x] T4 · Pantalla (CA-8)
  - **Prueba Observada**: `vitest run` → 262 pasan. `playwright test` → `chat-work`, 6 pasan a 375 y 1280 px, en claro y oscuro, sin errores de consola ni de accesibilidad. Capturas revisadas.
- [x] T5 · Regresión
  - **Prueba Observada**: suite de Python → 1.342 pasan. 110 cambios a propósito en el código: 107 detectados y tres sin efecto. Unida en una copia a `master` (`cb2428f`): 1.699 de Python y 193 de navegador pasan.
- [x] T6 · Auditoría independiente
  - **Prueba Observada**: tres pasadas de un auditor de solo lectura. `VERDICT: APPROVED` sobre `219093c`, sin fallos altos ni medios. Los cuatro menores que dejó están corregidos con su prueba. Nueva auditoría independiente `APPROVED` en `986e3af`, incluida la integración con `e77e77d` y la compatibilidad con los nombres de cuenta de Antigravity.
- [x] T8 · Integración autorizada y preparación de la entrega conjunta de chat y fábrica
  - **Prueba Observada**: 141 pruebas locales de cuentas, agentes, edición, red, servicio y entrega a PR con GitHub simulado. Playwright sobre `986e3af` pasó 193 pruebas a 375 y 1280 px, incluidas las seis de edición, con una omisión prevista. La comprobación de producción se registra en la guía local con los SHA del servicio y la PWA.
- [x] T7 · PR real desde el servidor (CA-9, `manual-only`)
  - **Prueba Observada**: 26 de diciembre de 2026. Con un solo mensaje, Antigravity creó un archivo en una copia de `compass-sandbox` y la PWA de producción publicó el [PR 12](https://github.com/Carloscg02/compass-sandbox/pull/12), idéntico al parche revisado. Fusionado después en `a30894a`.
