# Plan técnico

Base a75c727 con Specs 35, 36 y 37. ADR 0001, 0002 y 0004 sin cambios. Sin tablas, columnas ni dependencias nuevas.

- `core/review_breaker.py` (nuevo, puro): distingue rechazo de infraestructura, cuenta construcciones rechazadas a partir de los pasos y decide si se pausa. La regla de infraestructura es la del evaluador de aceptación (códigos negativos, 125, 126 y 127).
- `core/call_budget.py`: lectura del saldo disponible. La reserva transaccional sigue siendo la única que autoriza.
- `core/orchestrator.py`: tras un rechazo consulta el freno antes de elegir la siguiente etapa. Un fallo de infraestructura repite la etapa. La pausa anota un paso `review_breaker` y deja la tarea en `FAILED` sin cascada.
- `core/retry.py`: la pausa vigente y sus opciones forman parte del diagnóstico. El límite ampliado vive en `retry_state_json` y se arrastra entre reintentos.
- CLI, API, Telegram y kband pasan el número de pausa y el tope a la misma operación de reintento.

Costuras: `SddPipelineOrchestrator` con SQLite, worktree Git real y agentes simulados, CLI con CliRunner, API con TestClient, bot con cliente simulado, componentes con Vitest y recorrido con Playwright. UI según `docs/brain/design.md`, sin componentes nuevos.
