# Plan Técnico: `05-remote-delivery-and-telegram-bot`

- **Spec de Referencia**: [`specs/05-remote-delivery-and-telegram-bot/spec.md`](spec.md)
- **Alineación Arquitectónica**: [`docs/brain/architecture.md`](../../docs/brain/architecture.md)
- **ADR Gate**: Verificado contra [`docs/brain/decisions/index.md`](../../docs/brain/decisions/index.md) (`ADR-0001` Arquitectura Hexagonal y `ADR-0002` Contrato `compass-harness`, FSM, `Risk Gate` con `auto_merge_low_risk` y canales Telegram/GitHub). No requiere ADR nuevo: materializa los puertos `PrDeliveryPort` y `TelegramClientPort` ya previstos en la arquitectura hexagonal.
- **UI / Frontend Gate**: `N/A` (sin interfaz web; adaptadores CLI y Telegram Bot API).

---

## 1. Arquitectura de Módulos y Fronteras

```text
src/compass_factory/
├── core/
│   ├── models.py               # + DeliveryConfig, TelegramConfig, PrDeliveryResult,
│   │                           #   TelegramInlineButton, TelegramUpdate, TelegramPollSummary,
│   │                           #   pr_url en TaskRecord y NotificationEvent
│   ├── orchestrator.py         # + pr_delivery: PrDeliveryPort | None, flujo Draft/Ready/Auto-merge
│   └── telegram_bot.py         # NUEVO: TelegramBotService (comandos, callbacks, whitelist fail-closed)
├── ports/
│   ├── pr_delivery.py          # NUEVO: PrDeliveryPort (Protocol)
│   ├── telegram.py             # NUEVO: TelegramClientPort (Protocol)
│   └── task_store.py           # + parámetro opcional pr_url en transition_task/update_task_progress
├── adapters/
│   ├── config_loader.py        # + parseo en cascada de delivery y telegram + validación merge_method
│   ├── sqlite_store.py         # + columna pr_url + migración idempotente PRAGMA table_info
│   ├── gh_pr_delivery.py       # NUEVO: GhPrDelivery + PrDeliveryError (sin --force, solo factory/*)
│   ├── telegram_client.py      # NUEVO: UrllibTelegramClient + TelegramApiError (stdlib, token redacted)
│   └── notifiers.py            # + TelegramNotifier + CompositeNotifier
└── cli.py                      # + --pr en run, GhPrDelivery en run/approve/worker,
                                #   --telegram-notify en worker, nuevo subcomando `factory telegram`
```

---

## 2. Decisiones Técnicas Detalladas

### 2.1. Seguridad y Guardarrailes Deterministas
1. **Zero `--force` y ramas `factory/*` únicamente (`GhPrDelivery`)**:
   - Antes de invocar `git push`, validar `branch_name.startswith("factory/")` y que no contenga espacios ni `..`.
   - Comando exacto: `["git", "-C", str(worktree_path), "push", "-u", delivery_config.remote, branch_name]`.
   - `auto_merge` únicamente puede ejecutarse si `auto_merge is True` y `draft is False`. En el orquestador, `auto_merge=True` solo procede cuando `evaluation.auto_merge_allowed` es `True` (`LOW_RISK` y `risk_policy.auto_merge_low_risk=True`).
2. **Fail-Closed en Telegram (`TelegramBotService` y CLI)**:
   - `allowed_chat_ids` vacío lanza `ValueError` en el servicio y provoca exit code `1` en `factory telegram` y `factory worker --telegram-notify`.
   - Cualquier update con `chat_id not in allowed_chat_ids` se descarta sin respuesta ni side-effects.
   - `/run` solo acepta alias declarados en `telegram.repos` o `telegram.default_repo`; nunca acepta rutas arbitrarias del sistema de archivos introducidas por chat.
3. **Sanitización de Credenciales (`UrllibTelegramClient`)**:
   - Todo mensaje de excepción reemplaza el token por `<redacted>` antes de construir `TelegramApiError`.
   - El token nunca se escribe en `factory.yaml` ni en `step_runs` ni en `NotificationEvent`; se lee en tiempo de ejecución desde `os.environ.get(cfg.telegram.bot_token_env)`.
4. **Cero Dependencias Externas Adicionales**:
   - `UrllibTelegramClient` utiliza únicamente `urllib.request`, `urllib.error` y `json` de Python 3.12 (`pyproject.toml` sin nuevas librerías).

### 2.2. Migración Retrocompatible de SQLite (`pr_url`)
- `_SCHEMA_SQL` incluye `pr_url TEXT` en `CREATE TABLE IF NOT EXISTS tasks (...)`.
- En `SqliteTaskStore.initialize()`, tras `executescript(_SCHEMA_SQL)`, se consulta `PRAGMA table_info(tasks);` y si `"pr_url"` no está entre las columnas existentes, se ejecuta `ALTER TABLE tasks ADD COLUMN pr_url TEXT;`.
- `_row_to_task` lee `row["pr_url"]`.
- `transition_task` y `update_task_progress` preservan el `pr_url` existente si el parámetro `pr_url` recibido es `None`, y lo actualizan si se pasa un string.

### 2.3. Flujo de Entrega PR en `SddPipelineOrchestrator`
- **`_run_gate_stage` (`HIGH_RISK`)**:
  1. `commit_changes(...)` si `auto_commit`.
  2. Si `self._pr_delivery is not None and config.delivery.enabled and config.delivery.draft_on_high_risk and task.branch_name`:
     - Ejecuta `deliver_pr(worktree_path=worktree_path, branch_name=task.branch_name, title=task.title, body=..., delivery_config=config.delivery, draft=True, auto_merge=False, existing_pr_url=task.pr_url)`.
     - Si éxito: registra `step_run(stage_id=stage.id, runner="pr_delivery", status="success", summary=f"{res.action}: {res.pr_url}")` y guarda `pr_url = res.pr_url`.
     - Si `PrDeliveryError`: registra `step_run(stage_id=stage.id, runner="pr_delivery", status="failure", error=str(exc))` y añade aviso en el mensaje de notificación sin perder la pausa en `AWAITING_APPROVAL`.
  3. Transiciona a `AWAITING_APPROVAL` pasando `pr_url=pr_url` y emite `NotificationEvent("task_awaiting_approval", ..., pr_url=pr_url)`.
- **`_run_gate_stage` (`LOW_RISK`) -> `_finalize_completed`**:
  - Cuando el bucle de etapas alcanza el fin tras `risk_gate` `LOW_RISK`, propaga `auto_merge_allowed = evaluation.auto_merge_allowed` a `_finalize_completed(..., config=config, auto_merge=auto_merge_allowed)`.
  - `_finalize_completed`:
    1. `commit_changes(...)` si `auto_commit`.
    2. Si `self._pr_delivery is not None and config is not None and config.delivery.enabled`:
       - Ejecuta `deliver_pr(..., draft=False, auto_merge=auto_merge, existing_pr_url=current_task.pr_url)`.
       - Si éxito: registra `step_run(runner="pr_delivery", status="success", ...)` y guarda `pr_url`.
       - Si `PrDeliveryError`: registra `step_run(runner="pr_delivery", status="failure", error=str(exc))`, transiciona a `FAILED` con `error=f"PR delivery failed: {exc}"`, emite `NotificationEvent("task_failed", ...)` y retorna la tarea fallida.
    3. Transiciona a `COMPLETED` pasando `pr_url=pr_url` y emite `NotificationEvent("task_completed", ..., pr_url=pr_url)`.
- **`approve_task` (aprobación final)**:
  - Cuando `next_stage is None` (aprobación final tras `risk_gate`):
    - Si `self._pr_delivery is not None and config is not None and config.delivery.enabled`:
      - Verifica `task.worktree_path` y `task.branch_name` (si existen) y ejecuta `deliver_pr(..., draft=False, auto_merge=False, existing_pr_url=task.pr_url)` **antes** de transicionar a `COMPLETED`.
      - Si éxito: registra `step_run(runner="pr_delivery", status="success", ...)` y persiste `pr_url` al transicionar a `COMPLETED`.
      - Si `PrDeliveryError`: registra `step_run(runner="pr_delivery", status="failure", error=str(exc))` y relanza la excepción manteniendo la tarea en `AWAITING_APPROVAL`.

### 2.4. Interacción Telegram (`TelegramNotifier` + `TelegramBotService`)
- **Notificaciones salientes (`TelegramNotifier`)**:
  - Formato claro con icono por `event_type`, `task_id`, título, etapa, coste, mensaje y línea `PR: <url>` si `event.pr_url`.
  - Si `event.event_type == "task_awaiting_approval"`, adjunta fila de botones inline:
    - `✅ Aprobar` (`approve:<task_id>`)
    - `💬 Feedback` (`feedback:<task_id>`)
    - `❌ Cancelar` (`cancel:<task_id>`)
- **Procesamiento entrante (`TelegramBotService`)**:
  - Mantiene estado ligero en memoria `_pending_feedback: dict[int, str]` (`chat_id -> task_id`) para el flujo de dos pasos tras pulsar `💬 Feedback`.
  - Para `/approve`, `/feedback` y `/cancel`, resuelve la configuración del repo objetivo mirando `task = store.get_task(task_id)` y pasando `config_resolver(Path(task.repo_path))` (si la tarea existe).
  - `/run`: busca el primer argumento en `repo_aliases`; si no está y `default_repo is not None`, usa `default_repo` y toma toda la cadena como `title`; si no hay match ni `default_repo`, responde con un error enumerando los alias válidos (nunca acepta rutas arbitrarias del host).

---

## 3. Seams Bajo Prueba (Estrategia TDD)

1. **`tests/test_pr_delivery_and_config.py`** (Seam 1):
   - Carga en cascada de `delivery` y `telegram` en `CascadeConfigLoader` + validación de `merge_method` inválido.
   - Migración automática de tabla `tasks` sin columna `pr_url` en SQLite real (`tmp_path`) y persistencia de `pr_url` en `transition_task` / `update_task_progress`.
   - `GhPrDelivery` validando rechazo de ramas no-`factory/*`, ausencia estricta de `--force`/`-f` en `git push`, creación Draft PR, creación PR normal, `gh pr ready` sobre Draft existente, y `gh pr merge` solo cuando `auto_merge=True` y `draft=False` (mockeando únicamente `subprocess.run` en la frontera del adaptador).
2. **`tests/test_orchestrator_pr_delivery.py`** (Seam 2):
   - Pruebas de integración con `SqliteTaskStore` y `GitWorktreeManager` reales en `tmp_path` + `FakePrDelivery` + `FakeNotifier`:
     - `delivery.enabled=False` nunca invoca `deliver_pr`.
     - `HIGH_RISK` + `delivery.enabled=True` crea Draft PR, persiste `task.pr_url` y la emite en `NotificationEvent`.
     - `HIGH_RISK` con fallo en `deliver_pr` preserva `AWAITING_APPROVAL` y registra `step_run` fallido.
     - `approve_task` final promociona PR (`draft=False`, `auto_merge=False`) y si falla mantiene `AWAITING_APPROVAL`.
     - `LOW_RISK` con `auto_merge_low_risk=False` vs `True` controla `auto_merge` exactamente; fallo en entrega al completar marca `FAILED`.
3. **`tests/test_telegram_client_and_notifiers.py`** (Seam 3):
   - Servidor HTTP real (`ThreadingHTTPServer` en `127.0.0.1:0`) simulando Telegram Bot API para probar `UrllibTelegramClient` end-to-end sobre TCP/HTTP real (`getUpdates` con `message` y `callback_query`, `sendMessage` con `inline_keyboard`, `answerCallbackQuery`, error HTTP/API con sanitización del `bot_token`).
   - `TelegramNotifier` (formato con `pr_url` y botones inline en `task_awaiting_approval`, sin botones en `task_completed`) y `CompositeNotifier` (aislamiento de fallos entre notificadores).
4. **`tests/test_telegram_bot_and_cli.py`** (Seam 4):
   - `TelegramBotService` con `SqliteTaskStore` y `GitWorktreeManager` reales en `tmp_path` + `FakeTelegramClient` + `FakePrDelivery`:
     - Rechaza `allowed_chat_ids` vacío (`ValueError`).
     - Ignora `chat_id` no autorizado sin responder ni tocar SQLite.
     - Ejecuta `/help`, `/status`, `/logs`, `/run` (alias válido, `default_repo`, rechazo de repo no registrado), `/approve`, `/feedback`, `/cancel`.
     - Ejecuta callbacks `approve:<id>`, `cancel:<id>` y el flujo interactivo `feedback:<id>` -> texto libre (y `/abort`).
     - `run_loop` con avance de `offset`, recuperación ante error de transporte y parada por `stop_requested`.
   - CLI `CliRunner`: `factory run --pr`, `factory worker --telegram-notify` (fail-closed sin token o sin `allowed_chat_ids`, y envío real contra `ThreadingHTTPServer`), y `factory telegram --once --json` (fail-closed y ciclo real contra `ThreadingHTTPServer`).
