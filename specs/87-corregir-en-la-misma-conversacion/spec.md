# 87 · Corregir en la misma conversación

## Por qué

El 31 de diciembre de 2026, una tarea pequeña gastó 109 minutos y se paró por una sola prueba. El constructor no podía ejecutar la suite porque su contenedor no tenía las dependencias de Verify, y cada fallo de Verify abría una conversación nueva que solo recibía el error. En las últimas 12 tareas habían fallado 16 de 41 verificaciones.

Además, el freno sumaba los fallos de las pruebas con los rechazos del Auditor, y daba por repetida la causa si fallaba el mismo comando, aunque fallara otra prueba.

## Qué cambia, en ODD y en SDD

1. **Una corrección continúa la conversación de la última construcción**, la pida Verify, el Auditor o el operador. Recibe el mismo mensaje de siempre, con el fallo y la indicación de no volver a explorar.
2. **Empieza una nueva** si cambia el agente o el modelo, si hay un plan nuevo, si la construcción anterior no terminó bien o si la conversación ya no existe. En este último caso lo hace en el mismo turno y sin gastar otra llamada.
3. **El Auditor nunca continúa una conversación.** Verify sigue siendo determinista, en su contenedor limpio y sin red.
4. **Los fallos de Verify tienen su propio límite**: los reintentos de la etapa, seguidos. Son dos en ODD y en SDD. Al pasar las pruebas, la cuenta vuelve a cero. La pausa nombra las pruebas que fallan. Los rechazos del Auditor siguen limitados a dos. Si el operador continúa tras una pausa, las correcciones que elige cuentan todas las construcciones, las rechace Verify o el Auditor.
5. **El constructor ejecuta las pruebas relacionadas** y deja la suite completa a la etapa siguiente.
6. **El constructor usa la misma imagen que Verify.** Es configuración: `docker.image` y la ruta de Ruff en `early_feedback`.

## Fuera

- Cada corrección sigue contando como una llamada de la tarea. El límite se rediseña en su propia ficha.
- Ejecutar las pruebas en paralelo.
- Claude y Codex empiezan siempre una conversación nueva.

## Vuelta atrás

La versión anterior lee la base sin cambios. Pero no entiende una pausa con los motivos nuevos (`checks`, `cap`): esas tareas no se podrían continuar hasta volver a esta versión.

## Comprobación

`tests/test_build_session.py` y `tests/test_review_breaker.py`. Con los agentes reales se comprobó que OpenCode 1.19.6 y Antigravity recuerdan la conversación desde otro contenedor.
