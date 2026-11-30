# Lista de Tareas TDD: `05-remote-delivery-and-telegram-bot`

> Todas las tareas siguen estrictamente el ciclo `RED -> GREEN -> REFACTOR` y requieren bloque `Prueba Observada:` con salida real de consola al marcarse `[x]`.

---

- [x] **Tarea 1 — Configuración `delivery`/`telegram`, persistencia retrocompatible de `pr_url` y adaptador `GhPrDelivery` (Seam 1)**
  - **Objetivo**: Añadir `DeliveryConfig`, `TelegramConfig`, `PrDeliveryResult`, `TelegramInlineButton`, `TelegramUpdate`, `TelegramPollSummary` y `pr_url` en `core/models.py`; extender `adapters/config_loader.py` con carga en cascada y validación de `merge_method`; añadir columna `pr_url` con migración idempotente en `ports/task_store.py` y `adapters/sqlite_store.py`; implementar `ports/pr_delivery.py` (`PrDeliveryPort`) y `adapters/gh_pr_delivery.py` (`GhPrDelivery`, `PrDeliveryError`) garantizando ramas `factory/*`, ausencia estricta de `--force` y soporte de Draft PR, `gh pr ready` y `gh pr merge`.
  - **Tests TDD (`RED -> GREEN`)**: Crear `tests/test_pr_delivery_and_config.py` cubriendo CA-1 y CA-2.
  - **Verificación**: `pytest tests/test_pr_delivery_and_config.py` + `pytest` + `ruff check`.
  - **Prueba Observada**:
    - `RED`: `.venv/bin/pytest tests/test_pr_delivery_and_config.py` -> exit code `2` (`ModuleNotFoundError: No module named 'compass_factory.adapters.gh_pr_delivery'`, `1 error in 0.24s`).
    - `GREEN`: `.venv/bin/pytest tests/test_pr_delivery_and_config.py && .venv/bin/pytest -q && .venv/bin/ruff check`:
      ```text
      tests/test_pr_delivery_and_config.py ...............                     [100%]
      15 passed in 0.07s
      127 passed in 14.89s
      All checks passed!
      ```

- [x] **Tarea 2 — Integración de `PrDeliveryPort` en `SddPipelineOrchestrator` (Seam 2)**
  - **Objetivo**: Conectar `pr_delivery: PrDeliveryPort | None = None` en `SddPipelineOrchestrator` para crear Draft PR en `HIGH_RISK` (preservando `AWAITING_APPROVAL` ante fallo con registro `step_run`), promocionar/crear PR listo al aprobar en `approve_task` (sin auto-merge en `HIGH_RISK` y manteniendo `AWAITING_APPROVAL` si falla) y crear/auto-mergear PR en `LOW_RISK` (`_finalize_completed`, fallando la tarea si falla la entrega), propagando `pr_url` a `TaskRecord` y `NotificationEvent`.
  - **Tests TDD (`RED -> GREEN`)**: Crear `tests/test_orchestrator_pr_delivery.py` cubriendo CA-3 con `SqliteTaskStore` y `GitWorktreeManager` reales en `tmp_path`.
  - **Verificación**: `pytest tests/test_orchestrator_pr_delivery.py` + `pytest` + `ruff check`.
  - **Prueba Observada**:
    - `RED`: `.venv/bin/pytest tests/test_orchestrator_pr_delivery.py` -> exit code `1` (`TypeError: SddPipelineOrchestrator.__init__() got an unexpected keyword argument 'pr_delivery'`, `6 failed in 0.18s`).
    - `GREEN`: `.venv/bin/pytest tests/test_orchestrator_pr_delivery.py && .venv/bin/pytest -q && .venv/bin/ruff check`:
      ```text
      tests/test_orchestrator_pr_delivery.py ......                            [100%]
      6 passed in 0.41s
      127 passed in 14.89s
      All checks passed!
      ```

- [x] **Tarea 3 — `TelegramClientPort`, `UrllibTelegramClient` (stdlib), `TelegramNotifier` y `CompositeNotifier` (Seam 3)**
  - **Objetivo**: Definir `ports/telegram.py` (`TelegramClientPort`), implementar `adapters/telegram_client.py` (`UrllibTelegramClient`, `TelegramApiError` con sanitización del `bot_token`, cero dependencias externas) y añadir `TelegramNotifier` (con botones inline en `task_awaiting_approval` y enlace `pr_url`) y `CompositeNotifier` en `adapters/notifiers.py`.
  - **Tests TDD (`RED -> GREEN`)**: Crear `tests/test_telegram_client_and_notifiers.py` cubriendo CA-4 contra servidor HTTP local real (`ThreadingHTTPServer`).
  - **Verificación**: `pytest tests/test_telegram_client_and_notifiers.py` + `pytest` + `ruff check`.
  - **Prueba Observada**:
    - `RED`: `.venv/bin/pytest tests/test_telegram_client_and_notifiers.py` -> exit code `2` (`ImportError: cannot import name 'CompositeNotifier' from 'compass_factory.adapters.notifiers'`, `1 error in 0.13s`).
    - `GREEN`: `.venv/bin/pytest tests/test_telegram_client_and_notifiers.py && .venv/bin/pytest -q && .venv/bin/ruff check`:
      ```text
      tests/test_telegram_client_and_notifiers.py ....                         [100%]
      4 passed in 1.58s
      127 passed in 14.89s
      All checks passed!
      ```

- [x] **Tarea 4 — Servicio bidireccional `TelegramBotService` e integración CLI (`factory telegram`, `factory worker --telegram-notify`, `factory run --pr`) (Seam 4)**
  - **Objetivo**: Implementar `core/telegram_bot.py` (`TelegramBotService` con whitelist `allowed_chat_ids` fail-closed, comandos `/start`, `/help`, `/status`, `/logs`, `/run`, `/approve`, `/feedback`, `/cancel`, `/abort`, callbacks `approve:`/`feedback:`/`cancel:`, flujo interactivo de feedback en dos pasos, `poll_once` y `run_loop`); actualizar `cli.py` para añadir `--pr` en `factory run`, conectar `GhPrDelivery` en `run`/`approve`/`worker`, añadir `--telegram-notify` en `factory worker` y crear el subcomando `factory telegram` con manejo elegante de `SIGINT`/`SIGTERM`.
  - **Tests TDD (`RED -> GREEN`)**: Crear `tests/test_telegram_bot_and_cli.py` cubriendo CA-5 y CA-6.
  - **Verificación**: `pytest` completo + `ruff check` + `compass check --path .` (si disponible en el entorno).
  - **Prueba Observada**:
    - `RED`: `.venv/bin/pytest tests/test_telegram_bot_and_cli.py` -> exit code `2` (`ModuleNotFoundError: No module named 'compass_factory.core.telegram_bot'`, `1 error in 0.32s`).
    - `GREEN`: `.venv/bin/pytest tests/test_telegram_bot_and_cli.py && .venv/bin/pytest -q && .venv/bin/ruff check && compass check --path .`:
      ```text
      tests/test_telegram_bot_and_cli.py .......                               [100%]
      7 passed in 1.41s
      127 passed in 14.89s
      All checks passed!
      === COMPASS_CHECK_PASSED ===
      ```
