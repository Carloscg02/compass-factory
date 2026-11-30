# Especificación (Spec): `06-prespec-discovery-session`

- **ID de Feature**: `06-prespec-discovery-session`
- **Estado**: Aprobado para implementación TDD (Fase 2 — Cierre: Sesión Conversacional Pre-Spec / Discovery en Telegram)
- **Objetivo**: Añadir una **Fase 0 conversacional de Discovery Pre-Spec** en Telegram sobre `compass-factory` antes de encolar tareas en `factory.db`: el operador inicia una sesión sobre un alias de repositorio (`/new <alias> <idea>`), conversa en múltiples turnos desde el móvil con el rol configurable `discovery` (con fallback automático a `spec_writer`) ejecutado siempre en modo `read_only=True` sobre el repositorio objetivo y su `docs/brain/`, y cuando el brief está maduro lanza la tarea a `factory.db` con `context_brief` estructurado (y opción por tarea de `pause_after_spec`) mediante botones inline (`🚀 Lanzar`, `⏸️ Lanzar + pausa Spec`, `🗑️ Descartar`) o comandos (`/confirm`, `/discard`), sobreviviendo reinicios de `compass-telegram` gracias a persistencia en SQLite WAL.

---

## 1. Alcance Funcional (Qué vamos a construir)

1. **Modelos de Dominio y Persistencia Retrocompatible (`core/models.py`, `ports/task_store.py`, `ports/discovery_store.py`, `adapters/sqlite_store.py`)**:
   - **Nuevos modelos en `core/models.py`**:
     - `DiscoveryStatus(StrEnum)`: `ACTIVE = "ACTIVE"`, `CONFIRMED = "CONFIRMED"`, `DISCARDED = "DISCARDED"`.
     - `DiscoveryTurn(frozen=True, slots=True)`: `role: str` (`"user"` | `"assistant"`), `content: str`, `created_at: str`.
     - `DiscoverySessionRecord(frozen=True, slots=True)`: `session_id: str`, `chat_id: int`, `repo_alias: str`, `repo_path: str`, `initial_idea: str`, `status: DiscoveryStatus`, `turns: tuple[DiscoveryTurn, ...]`, `latest_brief: str | None`, `created_task_id: str | None`, `total_input_tokens: int`, `total_output_tokens: int`, `total_cached_tokens: int`, `total_cost_usd: float`, `created_at: str`, `updated_at: str`.
   - **Extensión de `TaskRecord` (retrocompatible)**:
     - Añadir `context_brief: str | None = None` y `pause_after_spec: bool = False` al final de `TaskRecord` (preservando la compatibilidad posicional de los callers existentes).
   - **Puerto `DiscoveryStorePort(Protocol)` en `ports/discovery_store.py`**:
     - `create_discovery_session(session_id: str, chat_id: int, repo_alias: str, repo_path: str, initial_idea: str) -> DiscoverySessionRecord`
     - `get_discovery_session(session_id: str) -> DiscoverySessionRecord | None`
     - `get_active_discovery_session(chat_id: int) -> DiscoverySessionRecord | None`
     - `append_discovery_turn(session_id: str, role: str, content: str, *, latest_brief: str | None = None, input_tokens: int = 0, output_tokens: int = 0, cached_tokens: int = 0, cost_usd: float = 0.0) -> DiscoverySessionRecord`
     - `complete_discovery_session(session_id: str, status: DiscoveryStatus, *, created_task_id: str | None = None) -> DiscoverySessionRecord`
     - `prune_discovery_sessions(*, older_than_days: int = 30, now_iso: str | None = None) -> int`: elimina sesiones cerradas (`CONFIRMED` y `DISCARDED`) cuyo `updated_at` sea anterior a `older_than_days` días (nunca borra sesiones `ACTIVE`), devolviendo el número de filas eliminadas.
   - **Extensión de `TaskStorePort` y `SqliteTaskStore` (`ports/task_store.py`, `adapters/sqlite_store.py`)**:
     - `TaskStorePort.create_task` acepta argumentos keyword opcionales `context_brief: str | None = None` y `pause_after_spec: bool = False`.
     - `SqliteTaskStore.initialize()` añade `context_brief TEXT` y `pause_after_spec INTEGER NOT NULL DEFAULT 0` en `_SCHEMA_SQL` y realiza migración idempotente vía `PRAGMA table_info(tasks)` para bases de datos previas de las Specs 01–05.
     - `SqliteTaskStore.initialize()` crea la tabla `discovery_sessions` (con `turns_json TEXT NOT NULL DEFAULT '[]'` y métricas acumuladas de tokens/coste) y el índice `idx_discovery_sessions_chat_status (chat_id, status, updated_at)`.
     - `SqliteTaskStore` implementa `DiscoveryStorePort` bajo transacciones `BEGIN IMMEDIATE`:
       - `append_discovery_turn` y `complete_discovery_session` solo operan sobre sesiones en `DiscoveryStatus.ACTIVE`; si la sesión ya es `CONFIRMED` o `DISCARDED`, lanzan `InvalidStateTransitionError` (y `LookupError` / `TaskNotFoundError` si no existe).
       - `complete_discovery_session` valida que el `status` destino sea `DiscoveryStatus.CONFIRMED` o `DiscoveryStatus.DISCARDED`.
       - `prune_discovery_sessions` ejecuta la limpieza atómica bajo `BEGIN IMMEDIATE` sobre sesiones `CONFIRMED`/`DISCARDED` con `updated_at < cutoff_iso`.

2. **Inyección de `context_brief` y `pause_after_spec` por Tarea en `SddPipelineOrchestrator` (`core/orchestrator.py`)**:
   - `enqueue_task(repo_path, title, config, task_id=None, *, context_brief: str | None = None, pause_after_spec: bool = False) -> TaskRecord`: persiste ambos campos en `store.create_task`.
   - `build_stage_prompt(stage, task, feedback=None)`: cuando `task.context_brief` no es nulo ni vacío y `stage.id in {"spec", "build"}`, inyecta la sección `Agreed Pre-Spec Discovery Brief:` con el contenido del brief (sin alterar otros stages cuando sea `None`).
   - `_execute_stage_loop`: al completar exitosamente una etapa no-`GATE` con `next_stage is not None`, evalúa:
     - `should_pause = current_stage.require_approval or (task.pause_after_spec and current_stage.id == "spec")`
     - Si `should_pause` es `True`, commitea cambios (si `auto_commit`), transiciona la tarea a `TaskStatus.AWAITING_APPROVAL` manteniendo `current_stage=current_stage.id` y emite `NotificationEvent("task_awaiting_approval")` — incluso cuando `factory.yaml` define `spec.require_approval: false`. Al aprobar posteriormente con `approve_task`, continúa desde `build`.

3. **Motor de Dominio `DiscoveryService` (`core/discovery.py`)**:
   - **Resolución de rol (`_resolve_discovery_runner`)**: intenta resolver el rol `"discovery"` en `config.roles`; si no está configurado (`UnknownRoleError`), realiza fallback automático al rol `"spec_writer"` (si tampoco existe, propaga `UnknownRoleError`).
   - **Ejecución estricta `read_only=True` sobre el repositorio objetivo**:
     - Invoca el runner sobre `workspace_dir=repo_path` con `RunRequest(..., read_only=True, timeout_sec=config.timeouts.agent_timeout_sec)`.
     - Si se inyecta `worktree_manager: WorktreeManagerPort | None`, captura un snapshot antes de ejecutar (`capture_snapshot(repo_path)`) y lo restaura inmediatamente después (`restore_snapshot(repo_path, snapshot)`); si hubo violaciones de escritura, revierte los ficheros y lanza `RuntimeError` sin guardar la respuesta corrupta ni cerrar la sesión.
   - **Construcción del prompt y extracción estructurada del Brief**:
     - `build_discovery_prompt(repo_path, initial_idea, turns, user_message)` incluye instrucciones orientadas a móvil: consultar `docs/brain/decisions/index.md` y `docs/brain/architecture.md` en solo lectura para detectar y avisar en lenguaje humano si la idea toca o entra en conflicto con algún ADR, frontera arquitectónica o dirección del producto (recomendando `⏸️ Lanzar + pausa Spec` en ese caso), formular 2–4 aclaraciones concretas si falta alcance o confirmar que ya está listo para lanzar, incluir el historial de conversación previo y cerrar con un bloque delimitado:
       ```text
       ---DISCOVERY_BRIEF---
       <título o resumen técnico estructurado, archivos probables y criterios clave>
       ---END_DISCOVERY_BRIEF---
       ```
     - `parse_discovery_response(raw_output) -> tuple[str, str | None]`: separa el mensaje conversacional visible para el usuario del `brief` contenido entre los marcadores (con fallback determinista cuando el agente no incluya marcadores, preservando la sesión operativa).
   - **Operaciones públicas y retención (`retention_days: int = 30`)**:
     - `DiscoveryService` acepta `retention_days: int = 30` (configurable).
     - `get_active_session(chat_id: int) -> DiscoverySessionRecord | None`
     - `start_session(*, chat_id: int, repo_alias: str, repo_path: Path, initial_idea: str, config: FactoryConfig) -> tuple[DiscoverySessionRecord, str]`:
       - Valida `initial_idea.strip()` (`ValueError` si está vacío) y que no exista ya una sesión `ACTIVE` en `chat_id` (`ValueError` indicando que continúe la activa o use `/discard`).
       - Si `retention_days > 0`, ejecuta de forma *best-effort* `store.prune_discovery_sessions(older_than_days=self._retention_days)` antes de crear la sesión, manteniendo limpia la tabla automáticamente sin requerir cron externo.
       - Crea la sesión con ID compacto `disc-<8 hex>` (13 caracteres, seguro para el límite de 64 bytes de `callback_data` en Telegram), ejecuta el primer turno de descubrimiento y registra la respuesta en SQLite.
     - `reply_session(*, chat_id: int, message: str, config: FactoryConfig) -> tuple[DiscoverySessionRecord, str]`:
       - Recupera la sesión `ACTIVE` de `chat_id` (`LookupError` si no existe), añade el turno del usuario, ejecuta el agente `read_only=True`, actualiza `turns`, `latest_brief` y métricas acumuladas, y devuelve `(session, reply_text)`.
     - `confirm_session(*, session_id: str, config: FactoryConfig, pause_after_spec: bool = False) -> tuple[DiscoverySessionRecord, TaskRecord]`:
       - Valida que la sesión exista y esté en `DiscoveryStatus.ACTIVE`.
       - Sintetiza `context_brief` combinando `initial_idea`, `latest_brief` (si existe) y los turnos Q&A relevantes; genera un `title` limpio y acotado para la tarea/PR; encola mediante `orchestrator.enqueue_task(repo_path=Path(session.repo_path), title=..., config=config, context_brief=..., pause_after_spec=pause_after_spec)` y marca la sesión como `CONFIRMED` con `created_task_id=task.task_id`.
     - `discard_session(session_id: str) -> DiscoverySessionRecord`: transiciona la sesión `ACTIVE` a `DISCARDED`.
   - **Resiliencia ante `COOLDOWN` / `ERROR` / `TIMEOUT`**: si el agente devuelve un estado distinto de `RunStatus.SUCCESS`, la sesión permanece `ACTIVE` con el turno de usuario/estado intacto (o sin respuesta corrupta) y lanza `RuntimeError` descriptivo para que el operador pueda reintentar, confirmar o descartar.

4. **Integración en `TelegramBotService` y CLI (`core/telegram_bot.py`, `cli.py`)**:
   - `TelegramBotService` acepta parámetro opcional `discovery_service: DiscoveryService | None = None`.
   - **Nuevos comandos**:
     - `/new <repo_alias> <idea>` (y alias `/discover <repo_alias> <idea>`): resuelve el repositorio con el mismo algoritmo *fail-closed* que `/run` (solo `repo_aliases` o `default_repo`, prohibiendo rutas arbitrarias `/`, `./`, `../`, `~`), inicia la sesión en `DiscoveryService` y responde con teclado inline de 2 filas:
       - Fila 1: `🚀 Lanzar` (`disc_launch:<session_id>`), `⏸️ Lanzar + pausa Spec` (`disc_launch_pause:<session_id>`)
       - Fila 2: `🗑️ Descartar` (`disc_discard:<session_id>`)
     - `/confirm [--pause-after-spec]`: confirma la sesión `ACTIVE` del `chat_id` actual y encola la tarea.
     - `/discard`: descarta la sesión `ACTIVE` del `chat_id` actual.
     - `/help` y `/start`: documentan `/new`, `/confirm` y `/discard` cuando `discovery_service` está activo.
   - **Enrutamiento de texto libre sin `/` en `poll_once`**:
     1. Prioridad 1: si `chat_id in self._pending_feedback` (flujo interactivo de feedback sobre una tarea en `AWAITING_APPROVAL`), procesa el feedback de Spec 05.
     2. Prioridad 2: si `discovery_service` está configurado y `chat_id` tiene una sesión `ACTIVE`, envía el texto a `discovery_service.reply_session(...)` y responde con el mismo teclado inline de Discovery.
   - **Callbacks inline de Discovery (`disc_launch:<id>`, `disc_launch_pause:<id>`, `disc_discard:<id>`)**:
     - Valida que `session` exista y que `session.chat_id == update.chat_id` (propiedad de sesión *fail-closed*).
     - `disc_launch` / `disc_launch_pause`: confirma la sesión (`pause_after_spec=False` / `True`), responde `answer_callback_query` y envía confirmación con el `task_id` encolado y un resumen del `context_brief`.
     - `disc_discard`: descarta la sesión, responde `answer_callback_query` y confirma al chat.
   - **Integración CLI (`cli.py`)**:
     - `factory telegram` instancia `DiscoveryService(store=store, runner_registry=..., worktree_manager=...)` y lo inyecta en `TelegramBotService`.
     - `_render_task_detail` en `factory status <task_id>` muestra `pause_after_spec` (cuando es `True`) y `context_brief` (truncado de forma legible si es largo) cuando existen en `TaskRecord`.

---

## 2. Fuera de Alcance (Qué NO entra en esta Spec)

- Transcripción de notas de voz o adjuntos binarios desde Telegram.
- Contenedores Docker efímeros por tarea (`DockerAgentRunner`, `Fase 3`).
- `Factory Brain` global en Obsidian ni módulo personal / App de Vida (`Fase 4`).

---

## 3. Criterios de Aceptación (Requisitos para TDD)

- **CA-1 (Persistencia SQLite de `discovery_sessions`, Poda y Migración Retrocompatible de `tasks`)**:
  - `SqliteTaskStore.initialize()` migra bases de datos existentes sin errores añadiendo `context_brief` y `pause_after_spec` en `tasks` y crea `discovery_sessions`.
  - `DiscoveryStorePort` persiste sesiones, turnos, `latest_brief`, tokens y coste acumulado en transacciones `BEGIN IMMEDIATE`, permitiendo recuperar sesiones activas tras reabrir `SqliteTaskStore` y rechazando mutaciones sobre sesiones `CONFIRMED`/`DISCARDED` con `InvalidStateTransitionError`.
  - `prune_discovery_sessions(older_than_days=30)` elimina sesiones cerradas (`CONFIRMED`/`DISCARDED`) con antigüedad superior al umbral preservando siempre sesiones cerradas recientes y todas las sesiones `ACTIVE` sin importar su edad.
- **CA-2 (Orquestador: Inyección de `context_brief` y `pause_after_spec` por Tarea)**:
  - `SddPipelineOrchestrator.enqueue_task` guarda `context_brief` y `pause_after_spec` en SQLite.
  - `build_stage_prompt` incluye `context_brief` en las etapas `spec` y `build`.
  - `_execute_stage_loop` pausa en `AWAITING_APPROVAL` al finalizar `spec` cuando `task.pause_after_spec=True` aunque `spec.require_approval=False`, y `approve_task` reanuda la tarea en `build` hasta completar.
- **CA-3 (`DiscoveryService` Read-Only, Fallback de Rol, Poda Automática y Síntesis de Brief)**:
  - Resuelve el rol `"discovery"` si está configurado o cae automáticamente a `"spec_writer"` si no lo está.
  - Invoca siempre al runner con `RunRequest(read_only=True)`, incluye instrucciones explícitas de inspección de `docs/brain/decisions/index.md` y `docs/brain/architecture.md` en `build_discovery_prompt`, y restaura snapshot si se detecta intento de escritura ilegal.
  - Ejecuta automáticamente la poda de sesiones cerradas (> `retention_days`, por defecto 30) al iniciar una nueva sesión (`start_session`), rechaza crear una segunda sesión `ACTIVE` en el mismo `chat_id`, parsea `---DISCOVERY_BRIEF--- ... ---END_DISCOVERY_BRIEF---` (con fallback sin marcadores), acumula tokens/coste y `confirm_session` encola una tarea `QUEUED` con `context_brief` completo y `pause_after_spec`.
- **CA-4 (`TelegramBotService` Multi-Turno, Prioridades y Botones Inline)**:
  - `/new` y `/discover` validan alias de repo con la misma barrera anti-*path-traversal* que `/run` y respetan la whitelist *fail-closed* `allowed_chat_ids`.
  - Mensajes de texto libre continúan la conversación de Discovery mientras la sesión esté `ACTIVE`, respetando la prioridad estricta `_pending_feedback` > `Discovery`.
  - Callbacks `disc_launch:<id>`, `disc_launch_pause:<id>` y `disc_discard:<id>` verifican `session.chat_id == update.chat_id`; `/confirm [--pause-after-spec]` y `/discard` funcionan sobre SQLite real.
- **CA-5 (Integración CLI `factory telegram` y `factory status`)**:
  - `factory telegram --once --json` cablea `DiscoveryService` sobre el `factory.db` configurado permitiendo completar un turno real de `/new` o lanzamiento desde CLI contra `ThreadingHTTPServer`.
  - `factory status <task_id>` muestra `pause_after_spec` y `context_brief` cuando están presentes.

---

## 4. Identificación Preliminar de Seams

1. **Seam 1 (Modelos + Migración SQLite + `DiscoveryStorePort`)**: `tests/test_discovery_store_and_migrations.py` sobre `SqliteTaskStore` real en `tmp_path`, incluyendo migración desde esquema legado sin `context_brief`/`pause_after_spec` y ciclo completo `ACTIVE -> CONFIRMED|DISCARDED`.
2. **Seam 2 (`SddPipelineOrchestrator`: `context_brief` + `pause_after_spec`)**: `tests/test_orchestrator_context_and_pause.py` con `SqliteTaskStore` y `GitWorktreeManager` reales en `tmp_path` verificando prompts en `spec`/`build` y pausa/reanudación tras `spec` sin `require_approval` en YAML.
3. **Seam 3 (`DiscoveryService`: roles, `read_only`, snapshot, tokens y `confirm_session`)**: `tests/test_discovery_service.py` con `SqliteTaskStore` y repo Git real en `tmp_path` + fake `AgentRunnerPort`.
4. **Seam 4 (`TelegramBotService` + CLI `factory telegram` / `factory status`)**: `tests/test_telegram_discovery_and_cli.py` con `SqliteTaskStore` real, `ThreadingHTTPServer` local para `UrllibTelegramClient` y `CliRunner`.
