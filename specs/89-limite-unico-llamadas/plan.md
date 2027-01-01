# Plan técnico · Spec 89

## Architecture Alignment

- Dominio puro en `core/call_budget.py` y `core/review_breaker.py`; sin dependencias de adaptadores.
- SQLite mantiene las tablas existentes (`budget_orders`, `budget_calls`, `budget_grants`,
  `budget_months`) por compatibilidad. El cálculo nuevo por tarea ignora mes y bolsas; el chat
  conserva la rama mensual cuando `chat_calls > 0`.
- Discovery deja de compartir cuenta con tareas/fichas: sus llamadas se registran bajo su sesión.
- La pausa por llamadas usa el mismo paso `paused` y el mismo diagnóstico `pause` que el freno
  de revisión (`FAILED` recuperable + `review_breaker`/`budget_breaker` paused).
- `retry_task` acepta la pausa vigente sin número, autoriza una corrección y amplía de forma
  idempotente (`budget_grants(root, decision)`), solo con actor humano/operador.
- La API web expone saldo único (`used`, `limit`, `remaining`, `order_remaining`, `uncertain`),
  endpoint `/api/tasks/{id}/continue`, y ajuste global `PATCH /api/settings/budget`.
- La UI reutiliza el Hilo: `CallBudgetSection`, `TaskRecoverySection` y `RetryTaskSheet`, con
  estados loading/empty/error/populated, tokens existentes y 375 px sin overflow.

## ADR Gate

Se reutilizan ADR existentes (estados de tarea y Hilo, contrato congelado, auditoría de actor
humano). No se introduce un patrón nuevo.

## Seams bajo prueba

- `core/call_budget.py` (`balance`, `calls_left`, `run_budgeted`) y `SqliteTaskStore`.
- `config_loader._parse_budget` / `CascadeConfigLoader.load`.
- `SddPipelineOrchestrator.run_task`, `retry_task`, `diagnose_retry`.
- API web (`/api/tasks/{id}`, `/api/tasks/{id}/continue`, `/api/meta`, `/api/settings/budget`).
- UI (`web/tests/unit/TaskRetry.test.tsx`, e2e `call-budget.spec.ts`, `review-pause.spec.ts`).
