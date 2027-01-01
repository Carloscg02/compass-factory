# Tasks · Spec 89

- [x] T1 (RED): Tests de costura para CA-1..CA-5 en `tests/test_budget_policy.py`,
  `tests/test_call_budget_runners.py`, `tests/test_sqlite_budget.py`, `tests/test_review_breaker.py`
  y `tests/test_web_api.py`; guardia existente `tests/test_chat_budget.py`.
  - **Prueba Observada**: `pytest` focalizado de `test_call_budget_unified.py`, `test_chat_budget.py`,
    `test_sqlite_budget.py`, `test_budget_policy.py`, `test_call_budget_runners.py`,
    `test_review_breaker.py`, `test_review_pause_channels.py`, `test_order_contract.py` y
    `test_chat_state.py` → 351 passed, 1 skipped. `tests/test_call_budget_unified.py` cubre
    CA-1..CA-5 y el guardia del chat sigue verde.
- [x] T2 (GREEN): Implementar límite único, Discovery aislado, pausa unificada, continuar
  idempotente y ajuste desde settings en `core/`, `adapters/` y `cli.py`.
  - **Prueba Observada**: mismo `pytest` focalizado en verde; `ruff check src tests` →
    `All checks passed!`.
- [x] T3 (GREEN UI): `CallBudgetSection`, `TaskRecoverySection`, `RetryTaskSheet`, panel de
  ajustes en Fábrica, tipos/endpoints/hooks.
  - **Prueba Observada**: `npm --prefix web run test` → 35 files, 354 tests passed;
    `npm --prefix web run typecheck`, `lint` y `check:tokens` (125 ficheros, 0 violaciones) OK.
    `web/tests/unit/TaskRetry.test.tsx` cubre la pantalla unificada sin selector de número.
- [x] T4 (UI tests): `web/tests/unit/TaskRetry.test.tsx`, `web/tests/e2e/call-budget.spec.ts`,
  `web/tests/e2e/review-pause.spec.ts` (incluido 375 px y ausencia de mes/experimentos/número).
  - **Prueba Observada**: `npm --prefix web run test:e2e -- tests/e2e/call-budget.spec.ts
    tests/e2e/review-pause.spec.ts tests/e2e/factory.spec.ts` → 20 passed en móvil 375 px y
    escritorio 1280 px; capturas `call-budget`, `call-budget-pause` y `review-pause`.
- [x] T5: Actualizar documentación `docs/brain/modules/call-budget.md` y `review-breaker.md`;
  ejecutar pytest relacionado, ruff y web test/typecheck/lint/e2e.
  - **Prueba Observada**: `docs/brain/modules/call-budget.md` y
    `docs/brain/modules/review-breaker.md` actualizados; `ruff check src tests` →
    `All checks passed!`; web `typecheck`, `lint`, `check:tokens` y `test` (354) OK; Playwright
    `call-budget`, `review-pause` y `factory` → 20 passed.
