# Especificación (Spec): `05-remote-delivery-and-telegram-bot`

- **ID de Feature**: `05-remote-delivery-and-telegram-bot`
- **Estado**: Aprobado para implementación TDD (Fase 2 — Entrega Remota GitHub PR y Control Bidireccional por Telegram)
- **Objetivo**: Conectar el núcleo Queue-First de `compass-factory` con GitHub (`git push` seguro sin `--force` + `gh pr create`/`gh pr ready`/`gh pr merge`) y con Telegram Bot API mediante un cliente HTTP ligero de biblioteca estándar (`urllib` + Long Polling tras `TelegramClientPort`, cero dependencias externas nuevas), operando en dos procesos desacoplados sobre el mismo `factory.db` SQLite WAL: `factory worker --telegram-notify` (alertas push con botones inline y enlace al PR) y `factory telegram` (gobernanza remota bidireccional segura con whitelist `allowed_chat_ids` fail-closed).

---

## 1. Alcance Funcional (Qué vamos a construir)

1. **Configuración, Modelos de Dominio y Persistencia de `pr_url` (`core/models.py`, `adapters/config_loader.py`, `ports/task_store.py`, `adapters/sqlite_store.py`)**:
   - **`DeliveryConfig(frozen=True, slots=True)`** en `core/models.py`:
     - `enabled: bool = False` (desactivado por defecto para no romper repos locales sin remote ni tests offline).
     - `remote: str = "origin"`
     - `base_branch: str | None = None`
     - `draft_on_high_risk: bool = True`
     - `merge_method: str = "squash"` (valores válidos: `"squash"`, `"merge"`, `"rebase"`; validado en `config_loader.py` lanzando `ConfigLoadError` si es inválido).
     - `delete_branch_on_merge: bool = True`
   - **`TelegramConfig(frozen=True, slots=True)`** en `core/models.py`:
     - `enabled: bool = False`
     - `bot_token_env: str = "COMPASS_TELEGRAM_BOT_TOKEN"` (nunca secretos hardcodeados en código; el token se lee de variable de entorno).
     - `allowed_chat_ids: tuple[int, ...] = ()` (whitelist estricta; política *fail-closed*).
     - `poll_timeout_sec: int = 20`
     - `api_base_url: str = "https://api.telegram.org"`
     - `default_repo: Path | None = None`
     - `repos: dict[str, Path] = field(default_factory=dict)` (alias -> ruta de repositorio para `/run <alias> <titulo>`).
   - **`FactoryConfig`** incorpora `delivery: DeliveryConfig = field(default_factory=DeliveryConfig)` y `telegram: TelegramConfig = field(default_factory=TelegramConfig)`, cargados en cascada en `adapters/config_loader.py` (las secciones `delivery` y `telegram` admiten capas global + por repositorio).
   - **Modelos de entrega y Telegram** en `core/models.py`:
     - `PrDeliveryResult(frozen=True, slots=True)`: `branch_name: str`, `pr_url: str | None`, `draft: bool = False`, `merged: bool = False`, `action: str = "noop"`.
     - `TelegramInlineButton(frozen=True, slots=True)`: `text: str`, `callback_data: str`.
     - `TelegramUpdate(frozen=True, slots=True)`: `update_id: int`, `chat_id: int`, `text: str | None = None`, `callback_query_id: str | None = None`, `callback_data: str | None = None`, `message_id: int | None = None`.
     - `TelegramPollSummary(frozen=True, slots=True)`: `cycles: int = 0`, `updates_processed: int = 0`, `commands_executed: int = 0`, `callbacks_executed: int = 0`, `unauthorized_ignored: int = 0`, `errors: int = 0`, `stopped_by_signal: bool = False`, `last_update_id: int | None = None`.
   - **Persistencia compatible hacia atrás de `pr_url`**:
     - `TaskRecord` añade `pr_url: str | None = None` al final (manteniendo compatibilidad posicional).
     - `NotificationEvent` añade `pr_url: str | None = None` al final.
     - `SqliteTaskStore.initialize()` crea `pr_url TEXT` en `tasks` y, si abre una base de datos previa de Specs 01–04 sin esa columna, aplica `ALTER TABLE tasks ADD COLUMN pr_url TEXT;` de forma idempotente.
     - `TaskStorePort.transition_task(...)` y `update_task_progress(...)` aceptan `pr_url: str | None = None` y lo persisten cuando se informa.

2. **Puerto y Adaptador de Entrega Remota Git/GitHub (`ports/pr_delivery.py`, `adapters/gh_pr_delivery.py`)**:
   - **`PrDeliveryPort(Protocol)`** en `ports/pr_delivery.py`:
     - `deliver_pr(*, worktree_path: Path, branch_name: str, title: str, body: str, delivery_config: DeliveryConfig, draft: bool, auto_merge: bool, existing_pr_url: str | None = None) -> PrDeliveryResult`.
   - **`GhPrDelivery`** en `adapters/gh_pr_delivery.py` (con excepción `PrDeliveryError(RuntimeError)`):
     - **Guardarrailes de seguridad inviolables**:
       - Rechaza cualquier `branch_name` que no empiece por `"factory/"` (nunca empuja `main`/`master` ni ramas ajenas).
       - Ejecuta `git -C <worktree_path> push -u <remote> <branch_name>` **sin `--force` ni `-f` bajo ninguna circunstancia**.
       - Usa `stdin=subprocess.DEVNULL` y `timeout` configurable.
     - **Flujo de PR con `gh`**:
       1. Ejecuta `git push -u <remote> <branch_name>`.
       2. Si `existing_pr_url` es `None`, consulta si ya existe un PR para la rama (`gh pr view <branch_name> --json url,isDraft`).
       3. Si no existe PR: crea uno con `gh pr create --head <branch_name> --title <title> --body <body>` (añadiendo `--base <base_branch>` si se configura y `--draft` si `draft=True`). Devuelve `action="draft_created"` o `"pr_created"`.
       4. Si ya existe PR: si estaba en draft (o `existing_pr_url` ya existía) y ahora `draft=False`, ejecuta `gh pr ready <pr_url>` (`action="pr_ready"`); en caso contrario devuelve `action="pr_updated"`.
       5. **Auto-merge estricto**: únicamente cuando `auto_merge=True` y `draft=False`, ejecuta `gh pr merge <pr_url> --<merge_method>` (con `--delete-branch` si `delete_branch_on_merge=True`) y devuelve `merged=True`, `action="pr_merged"`.
   - **Integración en `SddPipelineOrchestrator`**:
     - Constructor acepta `pr_delivery: PrDeliveryPort | None = None`.
     - **Pausa `HIGH_RISK` en `risk_gate`**: tras `commit_changes`, si `pr_delivery` está presente y `config.delivery.enabled and config.delivery.draft_on_high_risk` y `task.branch_name`:
       - Invoca `deliver_pr(..., draft=True, auto_merge=False, existing_pr_url=task.pr_url)`.
       - Si tiene éxito: registra `step_run(runner="pr_delivery", status="success", summary=...)`, guarda `pr_url` al transicionar a `AWAITING_APPROVAL` e incluye `pr_url` en `NotificationEvent("task_awaiting_approval")`.
       - Si lanza `PrDeliveryError`: registra `step_run(runner="pr_delivery", status="failure", error=str(exc))` y **mantiene la pausa en `AWAITING_APPROVAL`** (preservando el commit local y avisando del error en la notificación para poder reintentar al aprobar).
     - **Completado `LOW_RISK` (`_finalize_completed`)**: tras `commit_changes`, si `pr_delivery` está presente y `config.delivery.enabled`:
       - Invoca `deliver_pr(..., draft=False, auto_merge=auto_merge_allowed, existing_pr_url=task.pr_url)` donde `auto_merge_allowed` solo es `True` si `evaluation.auto_merge_allowed` es `True` (`LOW_RISK` + `risk_policy.auto_merge_low_risk=True`).
       - Si tiene éxito: registra `step_run(runner="pr_delivery", status="success", ...)`, persiste `pr_url` al transicionar a `COMPLETED` y emite `NotificationEvent("task_completed", pr_url=result.pr_url)`.
       - Si lanza `PrDeliveryError`: registra `step_run(runner="pr_delivery", status="failure", error=str(exc))` y transiciona la tarea a `FAILED` (nunca reporta `COMPLETED` si la entrega PR solicitada falló).
     - **Aprobación final humana (`approve_task`)**: cuando no existe etapa siguiente (aprobación final tras `risk_gate`) y `pr_delivery` está presente y `config is not None and config.delivery.enabled`:
       - Invoca `deliver_pr(..., draft=False, auto_merge=False, existing_pr_url=task.pr_url)` **antes** de transicionar a `COMPLETED` (nunca auto-mergea automáticamente un `HIGH_RISK` aprobado; lo marca `ready` o crea PR listo).
       - Si falla con `PrDeliveryError`: registra `step_run(runner="pr_delivery", status="failure", error=str(exc))` y relanza `PrDeliveryError` manteniendo la tarea en `AWAITING_APPROVAL` para permitir reintento.

3. **Puerto y Adaptador HTTP Ligero de Telegram + Notificadores (`ports/telegram.py`, `adapters/telegram_client.py`, `adapters/notifiers.py`)**:
   - **`TelegramClientPort(Protocol)`** en `ports/telegram.py`:
     - `get_updates(*, offset: int | None = None, timeout_sec: int = 20) -> list[TelegramUpdate]`
     - `send_message(chat_id: int, text: str, *, inline_keyboard: tuple[tuple[TelegramInlineButton, ...], ...] = ()) -> int`
     - `answer_callback_query(callback_query_id: str, text: str | None = None) -> None`
   - **`UrllibTelegramClient`** en `adapters/telegram_client.py` (con `TelegramApiError(RuntimeError)`):
     - Implementado exclusivamente con biblioteca estándar de Python (`urllib.request`, `urllib.error`, `json`), sin nuevas dependencias externas.
     - Llama a `<api_base_url>/bot<token>/{getUpdates,sendMessage,answerCallbackQuery}` enviando JSON UTF-8.
     - Valida `ok == True` y parsea `message` y `callback_query` en `TelegramUpdate`.
     - **Sanitización de secretos**: nunca expone el `bot_token` en mensajes de error ni excepciones (`<redacted>`).
   - **Notificadores en `adapters/notifiers.py`**:
     - `CompositeNotifier(notifiers: Sequence[NotifierPort])`: despacha `notify(event)` a todos los notificadores configurados aislando excepciones individuales para que el fallo de un destino no impida los demás.
     - `TelegramNotifier(client: TelegramClientPort, chat_ids: Sequence[int])`:
       - Formatea el `NotificationEvent` para lectura en móvil (estado, `task_id`, título, etapa, coste USD, mensaje y enlace `PR:` cuando `event.pr_url` existe).
       - Cuando `event.event_type == "task_awaiting_approval"`, adjunta teclado inline con 3 botones (`✅ Aprobar` -> `approve:<task_id>`, `💬 Feedback` -> `feedback:<task_id>`, `❌ Cancelar` -> `cancel:<task_id>`).

4. **Servicio Bidireccional de Gobernanza en Telegram (`core/telegram_bot.py`)**:
   - **`TelegramBotService`** en dominio puro (`core/telegram_bot.py`), desacoplado de `urllib` y CLI:
     - **Seguridad *Fail-Closed***:
       - Exige `allowed_chat_ids` no vacío en el constructor (`ValueError` si está vacío).
       - Ignora silenciosamente cualquier `TelegramUpdate` cuyo `chat_id` no esté en `allowed_chat_ids` (`unauthorized_ignored += 1`), sin responder ni alterar estado.
     - **Comandos de texto soportados**:
       - `/start` y `/help`: lista comandos disponibles y alias de repos configurados.
       - `/status [limit]`: lista las tareas recientes (`task_id`, estado, etapa, título, coste y `pr_url` si existe).
       - `/logs <task_id>`: detalle de la tarea y sus últimos `step_runs`.
       - `/run <repo_alias> <title>` (o `/run <title>` cuando `default_repo` está configurado y el primer token no es un alias): resuelve **únicamente** repos registrados en `repo_aliases` o `default_repo` (prohibido aceptar rutas arbitrarias del filesystem desde Telegram), carga `FactoryConfig` con `config_resolver` y encola la tarea con `orchestrator.enqueue_task`.
       - `/approve <task_id> [note]`: ejecuta `orchestrator.approve_task` resolviendo la config del repo de la tarea y responde con el nuevo estado y `pr_url`.
       - `/feedback <task_id> <message>`: ejecuta `orchestrator.feedback_task` y confirma la etapa reencolada.
       - `/cancel <task_id> [reason]`: ejecuta `orchestrator.cancel_task` y confirma la cancelación.
       - `/abort`: cancela una captura de feedback pendiente si el operador pulsó el botón `💬 Feedback` y cambió de idea.
     - **Botones inline (`callback_query`)**:
       - `approve:<task_id>`: aprueba la tarea, responde `answer_callback_query` y envía resumen al chat.
       - `cancel:<task_id>`: cancela la tarea, responde `answer_callback_query` y envía resumen al chat.
       - `feedback:<task_id>`: registra estado pendiente `_pending_feedback[chat_id] = task_id`, responde `answer_callback_query` y pide al usuario escribir el feedback en su siguiente mensaje de texto (el siguiente mensaje sin `/` en ese `chat_id` invoca `orchestrator.feedback_task` y limpia el estado pendiente).
     - **Bucle de Long Polling (`poll_once` y `run_loop`)**:
       - Avanza el `offset` (`max(update_id) + 1`) tras cada lote.
       - Captura errores de dominio y de red por ciclo sin tumbar el proceso, incrementando `summary.errors` y esperando `error_backoff_sec` ante fallos de transporte.
       - Respeta `max_cycles` y `stop_requested` para parada elegante.

5. **Integración CLI (`cli.py` — Thin Client)**:
   - `factory run` añade flag `--pr` (booleano opcional que fuerza `delivery.enabled=True` en esa ejecución) y conecta `GhPrDelivery`.
   - `factory approve` conecta `GhPrDelivery` para promover Draft PR / crear PR listo cuando `delivery.enabled=True`.
   - `factory worker` añade flag `--telegram-notify` (combina `TelegramNotifier` con `JsonlFileNotifier` mediante `CompositeNotifier` si además se pasa `--events-file`) y conecta `GhPrDelivery`. Valida fail-closed que exista el token en `os.environ[cfg.telegram.bot_token_env]` y que `allowed_chat_ids` no esté vacío (código de salida `1` con mensaje claro si falta).
   - Nuevo subcomando `factory telegram [--repo <path>] [--global-config <path>] [--db <path>] [--poll-timeout <int>] [--once] [--max-cycles <int>] [--events-file <path>] [--json]`:
     - Valida fail-closed el token de entorno y `allowed_chat_ids` (exit code `1` si faltan).
     - Construye `UrllibTelegramClient` + `TelegramBotService` compartiendo `factory.db` WAL y `GhPrDelivery`, captura `SIGINT`/`SIGTERM` para parada elegante y muestra `TelegramPollSummary` (o JSON con `--json`).

---

## 2. Fuera de Alcance (Qué NO entra en esta Spec)

- Sesión Conversacional Pre-Spec (Fase 0 de Discovery multi-turno con agente `spec_writer` en Telegram) — reservada para **`Spec 06`**.
- Webhooks HTTP públicos de GitHub o Telegram (se opera exclusivamente con Long Polling outbound sin abrir puertos).
- Contenedores Docker efímeros por tarea (`DockerAgentRunner`, `Fase 3`).

---

## 3. Criterios de Aceptación (Requisitos para TDD)

- **CA-1 (Configuración en Cascada y Persistencia Retrocompatible de `pr_url`)**: `CascadeConfigLoader` parsea `delivery` y `telegram` en cascada, valida `delivery.merge_method` (`ConfigLoadError` si es inválido) y mantiene `delivery.enabled=False` por defecto. `SqliteTaskStore.initialize()` soporta tanto DBs nuevas como migración automática de DBs previas añadiendo `pr_url`, y `transition_task` / `update_task_progress` persisten y devuelven `TaskRecord.pr_url`.
- **CA-2 (Adaptador `GhPrDelivery` Seguro y Sin `--force`)**: `GhPrDelivery.deliver_pr` rechaza ramas fuera de `factory/*`, ejecuta `git push -u <remote> <branch>` sin ningún flag `--force`/`-f`, crea Draft PR (`--draft`), crea PR normal, promociona Draft PR existente con `gh pr ready`, y ejecuta `gh pr merge --<method> [--delete-branch]` **únicamente** cuando `auto_merge=True` y `draft=False`.
- **CA-3 (Entrega Remota Integrada en `SddPipelineOrchestrator`)**:
  - Con `delivery.enabled=False` (default), nunca invoca `PrDeliveryPort`.
  - En `HIGH_RISK` con `delivery.enabled=True` y `draft_on_high_risk=True`, crea Draft PR, persiste `task.pr_url`, la adjunta a `NotificationEvent("task_awaiting_approval")` y pausa en `AWAITING_APPROVAL` (si `PrDeliveryError` ocurre en esta fase, registra `step_run` fallido y mantiene `AWAITING_APPROVAL`).
  - Al llamar a `approve_task` final sobre esa tarea con `delivery.enabled=True`, promociona la PR (`draft=False`, `auto_merge=False`) antes de transicionar a `COMPLETED`; si `deliver_pr` falla, relanza `PrDeliveryError` dejando la tarea en `AWAITING_APPROVAL`.
  - En `LOW_RISK` con `delivery.enabled=True`, crea PR listo y solo activa `auto_merge=True` cuando `risk_policy.auto_merge_low_risk=True`; si `deliver_pr` falla en completado, transiciona a `FAILED`.
- **CA-4 (`UrllibTelegramClient`, `TelegramNotifier` y `CompositeNotifier`)**:
  - `UrllibTelegramClient` realiza llamadas reales HTTP contra un servidor `http.server` local en tests (`getUpdates`, `sendMessage` con `reply_markup.inline_keyboard`, `answerCallbackQuery`), parsea `message` y `callback_query`, y nunca expone el `bot_token` en excepciones `TelegramApiError`.
  - `TelegramNotifier` envía botones inline (`approve:<id>`, `feedback:<id>`, `cancel:<id>`) en `task_awaiting_approval` e incluye `pr_url` cuando está presente. `CompositeNotifier` despacha a todos los notificadores aunque uno falle.
- **CA-5 (`TelegramBotService` Bidireccional con Whitelist *Fail-Closed*)**:
  - Rechaza inicialización con `allowed_chat_ids` vacío (`ValueError`).
  - Ignora silenciosamente mensajes y callbacks de `chat_id` no autorizados (`unauthorized_ignored` incrementado, sin enviar respuestas ni modificar `factory.db`).
  - Ejecuta `/status`, `/logs`, `/run` (solo sobre `repo_aliases` o `default_repo`), `/approve`, `/feedback`, `/cancel` y los callbacks inline `approve:<id>`, `cancel:<id>` y el flujo en dos pasos `feedback:<id>` -> mensaje de texto (y `/abort`) operando sobre `SqliteTaskStore` y `SddPipelineOrchestrator` reales.
- **CA-6 (Integración CLI Thin Client)**:
  - `factory run --pr`, `factory worker --telegram-notify` y `factory telegram --once --json` funcionan desde CLI; `--telegram-notify` y `factory telegram` fallan cerrados (exit code `1`) si falta la variable de entorno del token o si `allowed_chat_ids` está vacío.

---

## 4. Identificación Preliminar de Seams

1. **Seam 1 (Configuración + Persistencia `pr_url` + `GhPrDelivery`)**: `CascadeConfigLoader`, migración y persistencia en `SqliteTaskStore` real en `tmp_path`, y pruebas unitarias/integración de `GhPrDelivery` interceptando únicamente la frontera de subprocesos `git`/`gh`.
2. **Seam 2 (`SddPipelineOrchestrator` + `PrDeliveryPort`)**: pruebas de integración con `SqliteTaskStore` y `GitWorktreeManager` reales en `tmp_path` + `FakePrDelivery`, verificando `HIGH_RISK` Draft PR, `approve_task` ready/retry, `LOW_RISK` PR + `auto_merge_low_risk` y propagación de `pr_url` en `NotificationEvent`.
3. **Seam 3 (`UrllibTelegramClient` + `TelegramNotifier` + `CompositeNotifier`)**: pruebas de integración contra un servidor HTTP local real (`http.server.ThreadingHTTPServer`) verificando payloads JSON de Bot API, `inline_keyboard`, parsing de updates y sanitización del token en errores.
4. **Seam 4 (`TelegramBotService` + CLI `factory telegram` / `factory worker --telegram-notify` / `factory run --pr`)**: pruebas de integración con `SqliteTaskStore` + `GitWorktreeManager` reales en `tmp_path` + `FakeTelegramClient`, más pruebas CLI con `CliRunner` verificando fail-closed, `--pr`, `--telegram-notify` y `factory telegram --once --json`.
