# Tareas
- [x] T1 · CA-1 y CA-2. Límites, reservas y conciliación persistentes.
  - **Prueba Observada**: 8 pruebas de test_sqlite_budget.py cubren concurrencia sobre una última llamada, reinicio, conciliación, mes, bolsas, ampliaciones, alias y migración. Se reprodujo el saldo mensual de más y se comprobó su corrección.
- [x] T2 · CA-3 y CA-4. Integración de los runners y decisión registrada.
  - **Prueba Observada**: 4 pruebas de test_call_budget_runners.py incluyen reintento con nuevo modelo, QA, fallo al inicio de Discovery, descarte y conflicto Git. test_worker.py verifica ausencia de invocaciones sin configuración, parada y reencolado.
- [x] T3 · CA-4 y CA-5. Estado CLI, REST y vista kband.
  - **Prueba Observada**: test_budget_policy.py verifica el mismo saldo en CLI y REST tras repetir una ampliación, HTTP 409 y límite global. Playwright call-budget.spec.ts superó 8 casos en 375 y 1280 px con carga, error y recuperación, vacío, saldo, bloqueo, ariaSnapshot y control de desbordamiento. 85 archivos sin infracciones de tokens de diseño.
- [x] T4 · Auditoría independiente y consolidación.
  - **Prueba Observada**: Astra 6.3 Medio APPROVED tras corregir cuatro hallazgos. 836 pruebas Python superadas con un aviso de Starlette, 115 Vitest y 99 Playwright superadas con una omisión prevista. Typecheck, lint, build, Ruff y compass check correctos.
