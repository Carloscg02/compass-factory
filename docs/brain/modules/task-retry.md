# Recuperación de tareas FAILED y CANCELLED · Specs 28 y 31

El [orquestador](../../../src/compass_factory/core/orchestrator.py) recupera la misma tarea SDD u ODD mediante una acción explícita. `feedback` sigue reservado a la espera de aprobación. Desde la [Spec 31](../../../specs/31-cuota-fail-fast-y-recuperacion-cancelled/spec.md) también se puede diagnosticar, aparcar, reintentar o resolver manualmente una tarea `CANCELLED`. Una tarea `COMPLETED` queda cerrada.

## Elegir desde dónde continuar

1. Ejecuta `factory retry <id> --diagnose` para consultar sin cambios la causa, los intentos y consumos, los archivos modificados y sin seguimiento, las evidencias, los efectos de entrega y los bloqueos.
2. Revisa la recomendación de [core/retry.py](../../../src/compass_factory/core/retry.py). Tras un fallo de verificación o auditoría suele proponer volver al constructor. También puedes repetir la verificación, pedir una auditoría limpia sin informes de rechazo previos o revisar `spec`/`explore` según el workflow.
3. Ejecuta `factory retry <id>` para encolar la etapa recomendada o indica `--stage <etapa>` para elegir otra habilitada. Usa `--model rol=runner:modelo` para cambiar un rol conservando los demás. Para posponer la decisión, `factory retry <id> --park --note "motivo"` mantiene la tarea en `FAILED`.

En kband se accede desde el hilo de la tarea o el ítem vinculado del backlog. Telegram ofrece `/retry` y `/park`. La API autenticada expone `GET /api/tasks/{id}/retry-plan`, `POST /api/tasks/{id}/retry` y `POST /api/tasks/{id}/park`.

## Integridad del trabajo

El reintento reutiliza el worktree, incluidos los cambios locales y los archivos sin seguimiento. Una dependencia pendiente, un workflow inaccesible, una base irresoluble, un conflicto de merge o una discrepancia de rama o repositorio bloquean la recuperación ordinaria.

Si falta el worktree y hay indicios de trabajo previo, revisa el diagnóstico antes de elegir `--worktree-recovery reattach` para volver a montar la rama existente. Solo si la rama ya no existe se admite `recreate` desde la base registrada o, en su defecto, `HEAD`. Ninguna opción recupera por sí sola archivos locales perdidos al borrar el directorio.

## Historial, evidencias y entrega

- [SQLite](../../../src/compass_factory/adapters/sqlite_store.py) comprueba estado y dependencia en `BEGIN IMMEDIATE`. Guarda el paso `retry`, destino, ajustes y evidencia junto con el cambio de `FAILED` o `CANCELLED` a `QUEUED` y retira el aparcado. El nuevo ciclo renueva los intentos disponibles y conserva los pasos, tokens y coste acumulados. `retry_state_json` resume los últimos 20 reintentos.
- Si otro ejecutor ya resolvió el encargo, verificar el cambio antes de registrar `factory resolve <id> --commit <sha> --keep-worktree`. La opción conserva la rama y el worktree. El registro de un commit por sí solo no prueba que se haya integrado o desplegado.
- Al volver a una etapa ordinaria, el recibo anterior queda obsoleto. Para una auditoría limpia o entrega pendiente, se marca obsoleto si el digest disponible difiere del candidato actual.
- `--stage delivery` solo se admite tras fallos de entrega o sincronización Git. Reanuda la finalización sin repetir el pipeline previo. El adaptador de GitHub reconoce una PR ya fusionada.

Las pruebas de referencia están en [test_task_retry.py](../../../tests/test_task_retry.py), [test_web_api.py](../../../tests/test_web_api.py), [TaskRetry.test.tsx](../../../web/tests/unit/TaskRetry.test.tsx) y [smoke-real.spec.ts](../../../web/tests/e2e/smoke-real.spec.ts).

## Fallo anterior al cambio ([spec 66](../../../specs/66-fallo-anterior/spec.md))

Cuando falla pytest, `core/base_failure.py` repite los archivos de las pruebas fallidas sobre un checkout intacto de la base, sin copiar pruebas del candidato. Al constructor le llega qué pruebas fallan también allí, con la indicación de no tocarlas salvo que lo pida el encargo o su cambio las empeore.

**Solo informa.** No detiene la tarea ni cambia el recibo, los topes o el freno. No compara causas: que la prueba falle en ambos sitios es un hecho, por qué falla es una interpretación. No usa modelos y su tiempo se suma al de la etapa.

**Cuándo no avisa.** Si pytest no es toda la orden (`make`, `uv run`, órdenes encadenadas), si sus opciones no permiten separar los destinos, si la orden nombra el árbol del candidato o si una instalación editable o un paquete enlazado carga su código. El checkout comparte `.venv` y `node_modules`. Por eso solo se repiten opciones que no escriben y se anulan `PYTEST_ADDOPTS` y `addopts`. Una prueba que dependa de ellas puede fallar en la base sin ser un fallo anterior.
