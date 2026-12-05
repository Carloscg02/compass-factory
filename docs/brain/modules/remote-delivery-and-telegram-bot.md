# Módulo Vertical: `remote-delivery-and-telegram-bot` (`Spec 05`)

> **Spec de referencia**: [`specs/05-remote-delivery-and-telegram-bot/spec.md`](../../../specs/05-remote-delivery-and-telegram-bot/spec.md)  
> **Estado**: Implementado, verificado (`127 passed` totales) y auditado (`VERDICT: APPROVED`).

---

## 1. Capacidad Funcional
Entrega remota segura en GitHub (`git push` sin `--force` restringido a ramas `factory/*` + `gh pr create` / `gh pr ready` / `gh pr merge` bajo política `auto_merge_low_risk`) y control bidireccional por Telegram Bot API con cero dependencias externas nuevas (`urllib` + Long Polling), operando en dos procesos desacoplados sobre el mismo `factory.db` SQLite WAL: `factory worker --telegram-notify` (alertas push con botones inline y enlace `pr_url`) y `factory telegram` (gobernanza remota con whitelist `allowed_chat_ids` *fail-closed*).

---

## 2. Corte Vertical (Dominio → Puertos → Adaptadores → CLI)

1. **Dominio puro (`src/compass_factory/core/`)**:
   - [`models.py`](../../../src/compass_factory/core/models.py): añade `DeliveryConfig`, `TelegramConfig`, `PrDeliveryResult`, `TelegramInlineButton`, `TelegramUpdate`, `TelegramPollSummary`, los campos `delivery` y `telegram` en `FactoryConfig`, y `pr_url: str | None = None` en `TaskRecord` y `NotificationEvent`.
   - [`orchestrator.py`](../../../src/compass_factory/core/orchestrator.py): integra `pr_delivery: PrDeliveryPort | None` para crear Draft PR en `HIGH_RISK` (preservando `AWAITING_APPROVAL` ante fallo), promocionar/crear PR listo en `approve_task` final (sin auto-merge en `HIGH_RISK` y manteniendo `AWAITING_APPROVAL` si falla), y crear/auto-mergear PR en `LOW_RISK` (`_finalize_completed`, transicionando a `FAILED` ante fallo), propagando `pr_url` a `TaskRecord` y `NotificationEvent`.
   - [`telegram_bot.py`](../../../src/compass_factory/core/telegram_bot.py): `TelegramBotService` con política *fail-closed* sobre `allowed_chat_ids`, comandos `/start`, `/help`, `/status`, `/logs`, `/run` (restringido a `repo_aliases`/`default_repo`), `/approve`, `/feedback`, `/cancel`, `/abort`, callbacks inline (`approve:`, `cancel:`, flujo de dos pasos `feedback:`), `poll_once` y `run_loop`.
2. **Puertos (`src/compass_factory/ports/`)**:
   - [`pr_delivery.py`](../../../src/compass_factory/ports/pr_delivery.py): `PrDeliveryPort` (`Protocol`) y `PrDeliveryError`.
   - [`telegram.py`](../../../src/compass_factory/ports/telegram.py): `TelegramClientPort` (`Protocol`) y `TelegramApiError`.
   - [`task_store.py`](../../../src/compass_factory/ports/task_store.py): parámetro opcional `pr_url` en `transition_task` y `update_task_progress`.
3. **Adaptadores (`src/compass_factory/adapters/`)**:
   - [`config_loader.py`](../../../src/compass_factory/adapters/config_loader.py): carga en cascada de `delivery` y `telegram` con validación de `merge_method` y `allowed_chat_ids`.
   - [`sqlite_store.py`](../../../src/compass_factory/adapters/sqlite_store.py): columna `pr_url TEXT` con migración idempotente vía `PRAGMA table_info(tasks)`.
   - [`gh_pr_delivery.py`](../../../src/compass_factory/adapters/gh_pr_delivery.py): `GhPrDelivery` sobre `git`/`gh` con guardarraíl `factory/*`, prohibición de `--force`/`-f` y auto-merge únicamente con `auto_merge=True` y `draft=False`.
   - [`telegram_client.py`](../../../src/compass_factory/adapters/telegram_client.py): `UrllibTelegramClient` basado exclusivamente en `urllib`/`json` con sanitización `<redacted>` del token en excepciones.
   - [`notifiers.py`](../../../src/compass_factory/adapters/notifiers.py): `CompositeNotifier` (aislamiento de fallos por destino) y `TelegramNotifier` (botones inline en `task_awaiting_approval` y enlace `pr_url`).
4. **Adaptador de entrada CLI (`src/compass_factory/cli.py`)**:
   - [`cli.py`](../../../src/compass_factory/cli.py): añade `pr_url` al detalle de tarea, `--pr` en `factory run`, cableado de `GhPrDelivery` en `run`/`approve`/`worker`, `--telegram-notify` en `factory worker` y el nuevo subcomando `factory telegram` con validación *fail-closed* y parada elegante (`SIGINT`/`SIGTERM`).

---

## 3. Suite de Pruebas (`tests/`)
- `tests/test_pr_delivery_and_config.py` (cascada `delivery`/`telegram`, migración SQLite `pr_url` y guardarrailes de `GhPrDelivery`).
- `tests/test_orchestrator_pr_delivery.py` (Draft PR en `HIGH_RISK`, `approve_task` ready/retry, `LOW_RISK` con/sin `auto_merge_low_risk` y propagación de `pr_url`).
- `tests/test_telegram_client_and_notifiers.py` (`UrllibTelegramClient` contra `ThreadingHTTPServer` real, redacción de token, `TelegramNotifier` y `CompositeNotifier`).
- `tests/test_telegram_bot_and_cli.py` (`TelegramBotService` fail-closed, comandos, callbacks y feedback interactivo, más CLI `factory run --pr`, `factory worker --telegram-notify` y `factory telegram --once --json`).
