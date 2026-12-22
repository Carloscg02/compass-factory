# Handoff — `compass-factory`

## Estado actual (Spec 31 completa)
- **Bloque 2 + Endurecimiento Pre-Bloque 3 + Spec 31 cerrados en `master`**:
  - **Spec 30**: convergencia limpia en re-auditorías `attempt >= 2`, autoridad determinista `[PASS]`, `Operator Retry Amendment`, `BudgetConfig.max_task_tokens`, preflight `Spec ↔ Comandos`, fail-fast antes de `e2e_cmd`, filtro `Base-Red` y rescate humano `FAILED -> COMPLETED`.
  - **Spec 31 (`specs/31-cuota-fail-fast-y-recuperacion-cancelled/spec.md`)**: detección de cuota dura (`core/quota.py`), corta-circuito en streaming en `execute_subprocess`/`DockerAgentRunner` (sin falsos positivos JSON), `BudgetConfig.max_cooldown_retries` (`3`) y paso inmediato a `FAILED` recuperable ante cuota agotada, más recuperación completa de tareas `CANCELLED` (`retry_task`, `park_task`, `resolve_task_manually`) en backend, CLI, REST y `kband`.

## Siguiente objetivo operativo
1. Recuperar en `kband` la tarea `task-a1859b4dfb` (`bl-2635d0f264`, **Modo Sombra de Auto-Merge**) si sigue en `CANCELLED` (cambiando de modelo/proveedor si la cuota original no ha vuelto).
2. Completar después **`telemetria-fabrica-y-etiquetado-movil`** (P1), **`revision-legible-pwa-threadtab`** (P2) y **`factory-bench-tareas-reales`** (P2).
