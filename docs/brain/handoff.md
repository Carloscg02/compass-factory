# Handoff — `compass-factory`

## Estado actual (Spec 30 completa)
- **Bloque 2 + Endurecimiento Pre-Bloque 3 cerrados en `master`**:
  - **Spec 30 (`specs/30-convergencia-auditoria-preflight-y-rescate/spec.md`)**: re-auditoría convergente con aislamiento limpio (`attempt >= 2`), autoridad determinista `[PASS]`, `Operator Retry Amendment` para `retry.note`, `BudgetConfig.max_task_tokens` (circuit breaker a `AWAITING_APPROVAL` en mismo stage), preflight `Spec ↔ Comandos` (`audit_criteria_command_coverage`), fail-fast antes de `e2e_cmd`, saneado de progreso transitorio en Builder, filtro de `fixtures/`/`conftest.py`/helpers en `Base-Red`, y rescate humano `FAILED -> COMPLETED` en CLI (`factory resolve`), API (`POST /api/tasks/{id}/resolve`) y PWA `kband` (`ResolveTaskSheet.tsx`).

## Siguiente objetivo operativo
1. Lanzar desde PWA `kband` el **Bloque 3 (`phase-bloque-3-automerge-y-evals-prod`)** en orden:
   - `automerge-graduado-modo-sombra` (P1)
   - `telemetria-fabrica-y-etiquetado-movil` (P2)
2. Mantener auditoría con modelo estable distinto de `astra` hasta calibrar timeouts/edge-cases y vigilar topes `budget.max_task_tokens` si se habilitan en `factory.yaml`.
