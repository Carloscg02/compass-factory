# Handoff — `compass-factory`

## Estado actual (Spec 31 completa)
- **Bloque 2 + Endurecimiento Pre-Bloque 3 + Spec 31 cerrados en `master`**:
  - **Spec 30**: convergencia limpia en re-auditorías `attempt >= 2`, autoridad determinista `[PASS]`, `Operator Retry Amendment`, `BudgetConfig.max_task_tokens`, preflight `Spec ↔ Comandos`, fail-fast antes de `e2e_cmd`, filtro `Base-Red` y rescate humano `FAILED -> COMPLETED`.
  - **Spec 31 (`specs/31-cuota-fail-fast-y-recuperacion-cancelled/spec.md`)**: detección de cuota dura (`core/quota.py`), corta-circuito en streaming en `execute_subprocess`/`DockerAgentRunner` (sin falsos positivos JSON), `BudgetConfig.max_cooldown_retries` (`3`) y paso inmediato a `FAILED` recuperable ante cuota agotada, más recuperación completa de tareas `CANCELLED` (`retry_task`, `park_task`, `resolve_task_manually`) en backend, CLI, REST y `kband`.

## Decisiones para los bloques 3 y 4 · 22 de diciembre de 2026
- El [backlog](backlog.md) recoge trabajo pendiente. Tras Discovery se busca llegar hasta despliegue dentro de lo autorizado, con avisos ante decisiones nuevas. El operador debe aprobar expresamente la fusión de cada automejora de Factory o Harness.
- Seguir la [guía de ejecución desde kband, Codex o Antigravity](ejecucion-bloques-3-4.md). Recomiendo empezar por **3.2** (`aprobacion-humana-automejoras`) para proteger las fusiones. **3.1** (coste) y **4.1** (regresiones sin inferencia) son independientes. Revisar requisitos integrados antes de lanzar cada hija. Las secuencias de **3.5c** siguen pendientes.
- El corte de 400 líneas sigue vigente. **3.6** diseñará el reemplazo por impacto, **3.7** lo comparará en sombra y **3.9b** controlará su activación. En 3.7 contrastar el encargo de `task-a1859b4dfb` (`bl-2635d0f264`) con los criterios revisados antes de reintentar.
- Cerrar con los ensayos reproducibles de **3.10** y **4.3–4.4**. Verificar integración y resultados, incluso si SQLite muestra `DONE`. Sin proyecto externo ni proveedor de pago para estos ensayos.

## Monetización · Próxima sesión de investigación
- La prioridad sigue siendo mejorar kband. En paralelo, investigar cómo generar ingresos conectando webs de comercios locales con asistentes de IA. Partir de una demo privada basada en su catálogo público. Quedan por decidir el sector, la acción, la tecnología y el precio.
- Retomar por `docs/brain/comercio-ia.private.md` (local) y `investigar-comercio-asistentes` en el [backlog](backlog.md). En Navidad se contempla ampliar cuota temporalmente y después mantener el servicio con menos suscripciones. Sin compra, contactos ni proyecto aprobados.
