# Handoff — `compass-factory`

## Recuperación de 3.2 · Spec 32
- [Spec 32](../../specs/32-aprobacion-humana-automejoras/spec.md) recuperada en `codex/recuperar-32` sobre `713ae6f`. Aprobación humana e integración pendientes al preparar la rama. El estado del backlog describe su contenido. Verificar el despliegue por separado.
- No relanzar `task-b78432e682` ni crear otra para 3.2. Quedó en `FAILED` tras cinco construcciones y tres rechazos. `disc-e4255c0e` conserva la relación y `bl-bc4c65e8f2` quedó en `IN_DISCOVERY` sin tarea enlazada. Conservar evidencia y registrar el rescate manual solo tras integrar y comprobar la revisión.
- Auditoría independiente `APPROVED`. Pasaron 736 pruebas Python, 111 de Vitest y 83 de Playwright con una omisión prevista en móvil. [Pruebas y límites](../../specs/32-aprobacion-humana-automejoras/tasks.md).
- Comprobar la [configuración de gobernanza](modules/remote-delivery-and-telegram-bot.md) y el estado real de la ficha tras el refresco. No inferir el cierre de la tarea por la importación.

## Base integrada al iniciar el rescate
- **Bloque 2 + Endurecimiento Pre-Bloque 3 + Spec 31 cerrados en `master`**:
  - **Spec 30**: convergencia limpia en re-auditorías `attempt >= 2`, autoridad determinista `[PASS]`, `Operator Retry Amendment`, `BudgetConfig.max_task_tokens`, preflight `Spec ↔ Comandos`, fail-fast antes de `e2e_cmd`, filtro `Base-Red` y rescate humano `FAILED -> COMPLETED`.
  - **Spec 31 (`specs/31-cuota-fail-fast-y-recuperacion-cancelled/spec.md`)**: detección de cuota dura (`core/quota.py`), corta-circuito en streaming en `execute_subprocess`/`DockerAgentRunner` (sin falsos positivos JSON), `BudgetConfig.max_cooldown_retries` (`3`) y paso inmediato a `FAILED` recuperable ante cuota agotada, más recuperación completa de tareas `CANCELLED` (`retry_task`, `park_task`, `resolve_task_manually`) en backend, CLI, REST y `kband`.

## Decisiones para los bloques 3 y 4 · 22 de diciembre de 2026
- El [backlog](backlog.md) recoge trabajo pendiente. Tras Discovery se busca llegar hasta despliegue dentro de lo autorizado, con avisos ante decisiones nuevas. El operador debe aprobar expresamente la fusión de cada automejora de Factory o Harness.
- [Orden de estabilización](ejecucion-bloques-3-4.md) antes de volver a lanzar desde kband. Seguir en local con **3.2a → 3.1 → 3.5b → 3.2b → 3.2c → 4.1 → 3.3 → 3.3b**. Primero recuperar el vínculo ficha–tarea, medir y limitar gasto, después acotar correcciones y mantener auditoría final independiente. Las secuencias de 3.5c siguen pendientes.
- El corte de 400 líneas sigue vigente. **3.6** diseñará el reemplazo por impacto, **3.7** lo comparará en sombra y **3.9b** controlará su activación. En 3.7 contrastar el encargo de `task-a1859b4dfb` (`bl-2635d0f264`) con los criterios revisados antes de reintentar.
- Cerrar con los ensayos reproducibles de **3.10** y **4.3–4.4**. Verificar integración y resultados, incluso si SQLite muestra `DONE`. Sin proyecto externo ni proveedor de pago para estos ensayos.

## Monetización · Próxima sesión de investigación
- La prioridad sigue siendo mejorar kband. En paralelo, investigar cómo generar ingresos conectando webs de comercios locales con asistentes de IA. Partir de una demo privada basada en su catálogo público. Quedan por decidir el sector, la acción, la tecnología y el precio.
- Retomar por `docs/brain/comercio-ia.private.md` (local) y `investigar-comercio-asistentes` en el [backlog](backlog.md). En Navidad se contempla ampliar cuota temporalmente y después mantener el servicio con menos suscripciones. Sin compra, contactos ni proyecto aprobados.
