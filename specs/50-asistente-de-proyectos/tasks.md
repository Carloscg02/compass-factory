# Tareas · Spec 50

- [x] T1 · Texto del estado y de una tarea (CA-1, CA-3, CA-4, CA-5)
  - **Prueba Observada**: `pytest tests/test_chat_state.py` → 25 pasan. Con 150 tareas y 80 fichas de textos largos no pasa de 7.500 caracteres y ningún apartado con datos queda vacío. Un token al borde del recorte no se cuela.
- [x] T2 · Motor y almacén: cuándo se envía, nota y migración (CA-2, CA-7, CA-8)
  - **Prueba Observada**: mismo archivo, con agente simulado: una vez si no cambia; otra si cambia, si pierde la memoria, tras un turno roto, detenido o cortado por un reinicio. `chat.db` no contiene el texto. Una base sin la columna `kind` se abre dos veces y conserva el hilo.
- [x] T3 · Rutas de kband y convivencia con el servicio anterior (CA-1, CA-5, CA-6, CA-8)
  - **Prueba Observada**: mismo archivo, con los dos servidores reales. El mensaje sale aunque falle la lectura del estado. Un `state` o `about` enviado por el navegador no llega.
- [x] T4 · Pantallas (CA-9)
  - **Prueba Observada**: `vitest run` → 176 pasan; `playwright test` a 375 y 1280 px en claro y oscuro, sin desbordes ni errores de consola. Capturas revisadas.
- [x] T5 · Ensayo con opencode real (CA-10)
  - **Prueba Observada**: 24-12-2026, en local con `tests/support/chat_tasks.py`. Siete preguntas, entre 10 y 22 s. «¿Qué hago ahora?» ordena decisión, tarea detenida y ficha con requisitos hechos, con sus enlaces. «¿Por qué se detuvo?» explica la migración que falta. «¿Qué dice el README?» no menciona las tareas. «Lanza la ficha» responde que lo hace la persona y dónde.
- [x] T7 · Correcciones de la primera auditoría (REQUEST_CHANGES: 2 MAJOR, 9 MINOR)
  - **Prueba Observada**: las tres secuencias en que una sesión nueva se quedaba sin estado fallaban y ahora pasan (`test_a_new_session_that_was_not_told_is_told_later`). Quince roturas a propósito, entre ellas las que antes no se notaban: las quince se detectan.
- [x] T6 · Suite completa, auditoría independiente y cerebro
  - **Prueba Observada**: 24-12-2026. Suite de Python: 1.108 pasan. Web: 176 unitarias y 138 en navegador. Auditoría: `REQUEST_CHANGES` (2 graves), corregida, y `APPROVED` en la segunda pasada. Al corregir los fallos menores se abrió una fuga (una clave cifrada borrada en un diff) que detectó una tercera pasada; corregida con su prueba y `APPROVED` en la cuarta.
