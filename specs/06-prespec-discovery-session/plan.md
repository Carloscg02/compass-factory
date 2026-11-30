# Plan Técnico: `06-prespec-discovery-session`

- **Spec de Referencia**: [`specs/06-prespec-discovery-session/spec.md`](spec.md)
- **Alineación Arquitectónica**: [`docs/brain/architecture.md`](../../docs/brain/architecture.md)
- **ADR Gate**: Verificado contra [`docs/brain/decisions/index.md`](../../docs/brain/decisions/index.md) (`ADR-0001` Arquitectura Hexagonal y `ADR-0002` Contrato `compass-harness`, FSM, `AgentRunner` agnóstico por rol y persistencia en `factory.db`). No requiere un ADR nuevo: extiende el almacén WAL de `factory.db` con `DiscoveryStorePort` y añade el servicio de dominio puro `DiscoveryService` sobre `RunnerRegistry`.
- **UI / Frontend Gate**: `N/A` (sin interfaz web; interfaz conversacional vía Telegram Bot API y salida CLI).

---

## 1. Arquitectura de Módulos y Fronteras

```text
src/compass_factory/
├── core/
│   ├── models.py               # + DiscoveryStatus, DiscoveryTurn, DiscoverySessionRecord,
│   │                           #   context_brief y pause_after_spec en TaskRecord
│   ├── discovery.py            # NUEVO: DiscoveryService, build_discovery_prompt,
│   │                           #   parse_discovery_response (rol discovery -> spec_writer, read_only=True)
│   ├── orchestrator.py         # + context_brief y pause_after_spec en enqueue_task,
│   │                           #   inyección en build_stage_prompt, pausa por tarea en _execute_stage_loop
│   └── telegram_bot.py         # + /new, /discover, /confirm, /discard, teclado inline Discovery,
│                               #   callbacks disc_launch / disc_launch_pause / disc_discard y enrutado texto
├── ports/
│   ├── discovery_store.py      # NUEVO: DiscoveryStorePort (Protocol)
│   └── task_store.py           # + kwargs opcionales context_brief y pause_after_spec en create_task
├── adapters/
│   └── sqlite_store.py         # + migración PRAGMA table_info(tasks), tabla discovery_sessions,
│                               #   implementación completa de DiscoveryStorePort bajo BEGIN IMMEDIATE
└── cli.py                      # + DiscoveryService en `factory telegram`, pause_after_spec y context_brief
                                #   en `_render_task_detail` (`factory status`)
```

---

## 2. Decisiones Técnicas Detalladas

### 2.1. Migración Retrocompatible y Esquema `discovery_sessions` (`adapters/sqlite_store.py`)
- En `_SCHEMA_SQL`:
  - `tasks` incluye `context_brief TEXT` y `pause_after_spec INTEGER NOT NULL DEFAULT 0`.
  - Nueva tabla `discovery_sessions`:
    ```sql
    CREATE TABLE IF NOT EXISTS discovery_sessions (
        session_id TEXT PRIMARY KEY,
        chat_id INTEGER NOT NULL,
        repo_alias TEXT NOT NULL,
        repo_path TEXT NOT NULL,
        initial_idea TEXT NOT NULL,
        status TEXT NOT NULL,
        turns_json TEXT NOT NULL DEFAULT '[]',
        latest_brief TEXT,
        created_task_id TEXT,
        total_input_tokens INTEGER NOT NULL DEFAULT 0,
        total_output_tokens INTEGER NOT NULL DEFAULT 0,
        total_cached_tokens INTEGER NOT NULL DEFAULT 0,
        total_cost_usd REAL NOT NULL DEFAULT 0.0,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_discovery_sessions_chat_status
    ON discovery_sessions (chat_id, status, updated_at);
    ```
- En `SqliteTaskStore.initialize()`, tras ejecutar `_SCHEMA_SQL`, se inspecciona `PRAGMA table_info(tasks)`:
  - Si falta `"context_brief"`, ejecuta `ALTER TABLE tasks ADD COLUMN context_brief TEXT;`.
  - Si falta `"pause_after_spec"`, ejecuta `ALTER TABLE tasks ADD COLUMN pause_after_spec INTEGER NOT NULL DEFAULT 0;`.
- **Serialización de turnos**: `turns` se persiste como JSON UTF-8 en `turns_json` dentro de la misma transacción `BEGIN IMMEDIATE` que actualiza `latest_brief` y los contadores acumulados (`total_input_tokens`, `total_output_tokens`, `total_cached_tokens`, `total_cost_usd`), evitando inconsistencias entre tabla padre/hija en caso de reinicio abrupto.
- **Guardia de transición**: `append_discovery_turn` y `complete_discovery_session` exigen `status == DiscoveryStatus.ACTIVE`; si la sesión está en `CONFIRMED` o `DISCARDED`, lanzan `InvalidStateTransitionError`. `complete_discovery_session` rechaza cualquier destino distinto de `CONFIRMED` o `DISCARDED` (`InvalidStateTransitionError`).
- **Poda automática de histórico (`prune_discovery_sessions`)**: `prune_discovery_sessions(*, older_than_days: int = 30, now_iso: str | None = None) -> int` calcula `cutoff_iso = (now - timedelta(days=older_than_days)).isoformat()` en UTC y ejecuta `DELETE FROM discovery_sessions WHERE status IN ('CONFIRMED', 'DISCARDED') AND updated_at < ?;` dentro de `BEGIN IMMEDIATE` (si `older_than_days <= 0` no elimina nada o lanza `ValueError` si es negativo), protegiendo siempre cualquier sesión `ACTIVE`.

### 2.2. Inyección de Contexto y Pausa por Tarea en `SddPipelineOrchestrator`
- `enqueue_task(..., context_brief: str | None = None, pause_after_spec: bool = False)` pasa ambos valores a `self._store.create_task`.
- `build_stage_prompt(stage, task, feedback=None)`:
  - Cuando `task.context_brief` tiene texto (`task.context_brief.strip()`) y `stage.id in {"spec", "build"}`, añade:
    ```text
    Agreed Pre-Spec Discovery Brief:
    <context_brief>
    ```
  - No modifica el formato existente cuando `task.context_brief is None`, preservando la compatibilidad exacta con toda la suite previa.
- `_execute_stage_loop`:
  - La condición de checkpoint en etapas no-`GATE` pasa de `current_stage.require_approval` a:
    `current_stage.require_approval or (task.pause_after_spec and current_stage.id == "spec")`.
  - Mantiene el resto del flujo intacto: auto-commit opcional, `AWAITING_APPROVAL` en `current_stage="spec"`, emisión de `NotificationEvent("task_awaiting_approval")` (disparando los botones inline en Telegram) y reanudación en `"build"` al aprobar con `approve_task`.

### 2.3. Motor `DiscoveryService` (`core/discovery.py`)
- **Resolución de rol con fallback**:
  ```python
  try:
      return self._runner_registry.resolve_for_role("discovery", config.roles)
  except UnknownRoleError:
      return self._runner_registry.resolve_for_role("spec_writer", config.roles)
  ```
  Esto cumple `Zero Personal Hardcoding` y permite configurar en `factory.yaml` un modelo distinto para Discovery o heredar `spec_writer` sin tocar configuración existente.
- **Protección `read_only` + Snapshot**:
  - Todo turno invoca `runner.run(RunRequest(workspace_dir=repo_path, prompt=prompt, model=model, timeout_sec=config.timeouts.agent_timeout_sec, read_only=True))`.
  - Si `worktree_manager` está presente (como en `cli.py`), captura snapshot del `repo_path` antes del turno y llama a `restore_snapshot` después: si algún CLI ignoró `read_only=True` y modificó ficheros, los cambios se revierten automáticamente y se informa un error claro.
- **Prompt y extracción de Brief**:
  - `build_discovery_prompt` instruye al agente a inspeccionar `docs/brain/` (especialmente `docs/brain/decisions/index.md` y `docs/brain/architecture.md`) y el código relevante en solo lectura, avisar en lenguaje humano si la propuesta entra en conflicto o modifica algún ADR o frontera arquitectónica clave (sugiriendo usar `⏸️ Lanzar + pausa Spec`), responder concisamente para pantalla móvil (máximo 2–4 preguntas puntuales cuando falte definición, o indicar que ya está listo para lanzar) y cerrar siempre con el bloque `---DISCOVERY_BRIEF--- ... ---END_DISCOVERY_BRIEF---`.
  - `parse_discovery_response`: extrae el texto visible para Telegram (eliminando el bloque delimitado) y el `latest_brief`. Si el agente omitió los marcadores, devuelve el texto completo como respuesta visible y `latest_brief=None` (sin romper la sesión; al confirmar, `confirm_session` usa un fallback determinista con `initial_idea` + el resumen de turnos Q&A).
- **Retención y poda automática (`retention_days: int = 30`)**:
  - `DiscoveryService.__init__` acepta `retention_days: int = 30`. En `start_session`, tras validar entrada y antes de crear la nueva sesión, invoca `prune_discovery_sessions(older_than_days=self._retention_days)` de forma *best-effort* cuando `retention_days > 0`.
- **Resiliencia en fallos del agente (`COOLDOWN`, `ERROR`, `TIMEOUT`)**:
  - En `start_session`, si el primer turno falla antes de obtener respuesta válida, no deja una sesión huérfana bloqueando futuras pruebas (no crea la sesión o la descarta limpiamente) y lanza `RuntimeError`.
  - En `reply_session`, si el turno falla, **no** corrompe el estado ni cierra la sesión: conserva la sesión `ACTIVE` con los turnos previos válidos y lanza `RuntimeError` para que el operador pueda reintentar, `/confirm` o `/discard`.
- **Síntesis de `title` y `context_brief` en `confirm_session`**:
  - `title`: derivado limpiamente de `initial_idea` (primera línea acotada a 120 caracteres) para mantener títulos de PR legibles en GitHub.
  - `context_brief`: combina `Initial Idea`, `Latest Structured Brief` (si existe) y el diálogo Q&A de `turns` para entregar contexto completo a `spec` y `build`.

### 2.4. Enrutado, Seguridad y Límites en `TelegramBotService` y `cli.py`
- **Resolución unificada de alias (`_resolve_repo_target`)**: se extrae un helper reutilizable compartido entre `_cmd_run` y `_cmd_new`, garantizando exactamente la misma política anti-*path-traversal* (solo alias en `repo_aliases` o `default_repo`, prohibiendo `/`, `./`, `../`, `~`).
- **Límite de 64 bytes en `callback_data`**: los `session_id` se generan como `disc-<8 hex>` (13 caracteres); incluso `disc_launch_pause:disc-12345678` ocupa solo 31 bytes UTF-8 (< 64 bytes).
- **Propiedad estricta en callbacks**: cualquier `disc_launch:*`, `disc_launch_pause:*` o `disc_discard:*` valida `session.chat_id == update.chat_id` antes de mutar estado o lanzar tareas.
- **Precedencia de texto libre en `poll_once`**:
  1. Comandos `/` (`_dispatch_command`).
  2. `_pending_feedback` (`chat_id` respondiendo a un botón `💬 Feedback` de Spec 05).
  3. Sesión `ACTIVE` de Discovery (`discovery_service.reply_session`).
  4. En caso contrario, mensaje libre ignorado sin efecto.
- **Dependencias**: `pyproject.toml` permanece intacto (**0 nuevas dependencias externas**).

---

## 3. Seams Bajo Prueba (Estrategia TDD)

1. **`tests/test_discovery_store_and_migrations.py`** (Seam 1):
   - Migración automática de una DB SQLite con esquema legado de Spec 05 (sin `context_brief` ni `pause_after_spec`) verificando datos previos preservados y nuevas columnas activas.
   - CRUD completo de `DiscoveryStorePort` en `SqliteTaskStore` real (`tmp_path`): creación, recuperación tras reabrir instancia, acumulación de turnos/tokens/coste, `CONFIRMED`/`DISCARDED`, `InvalidStateTransitionError` al intentar mutar una sesión cerrada, y `prune_discovery_sessions(older_than_days=30)` verificando que elimina sesiones cerradas antiguas manteniendo sesiones recientes y sesiones `ACTIVE` antiguas.
2. **`tests/test_orchestrator_context_and_pause.py`** (Seam 2):
   - `SqliteTaskStore` + `GitWorktreeManager` reales en `tmp_path` con fake `AgentRunnerPort`:
     - `enqueue_task(..., context_brief=..., pause_after_spec=True)` persiste ambos atributos.
     - `build_stage_prompt` inyecta `context_brief` en `spec` y `build`.
     - Con `spec.require_approval=False` en `factory.yaml`, `task.pause_after_spec=True` detiene la tarea en `AWAITING_APPROVAL` al acabar `spec`, y `approve_task` la reanuda en `build` hasta `COMPLETED`.
3. **`tests/test_discovery_service.py`** (Seam 3):
   - `SqliteTaskStore` + repo Git real en `tmp_path` + `GitWorktreeManager`:
     - Usa rol `discovery` si existe o hace fallback a `spec_writer`.
     - Pasa `read_only=True` siempre al runner e instruye consultar `docs/brain/decisions/index.md` y `docs/brain/architecture.md`; si un fake runner escribe un archivo ilegalmente en el repo, `restore_snapshot` lo revierte y lanza error sin corromper el disco ni cerrar la sesión.
     - Ejecuta poda automática (> 30 días) al invocar `start_session`, bloquea doble sesión `ACTIVE` en el mismo `chat_id` y permite sesión independiente en otro `chat_id`.
     - Parsea `---DISCOVERY_BRIEF---`, soporta fallback sin marcadores, mantiene sesión `ACTIVE` ante `RunStatus.COOLDOWN`/`ERROR` y `confirm_session` encola tarea `QUEUED` con `context_brief` y `pause_after_spec`.
4. **`tests/test_telegram_discovery_and_cli.py`** (Seam 4):
   - `TelegramBotService` con `SqliteTaskStore` y repo Git reales en `tmp_path`:
     - `/new` y `/discover` respetan whitelist `allowed_chat_ids`, rechazan rutas arbitrarias (`/etc/...`, `../...`), envían teclado inline de Discovery y continúan la conversación con mensajes de texto libre.
     - Precedencia estricta `_pending_feedback` > `Discovery` cuando ambos aplican en un chat.
     - Callbacks `disc_launch:<id>`, `disc_launch_pause:<id>` (verificando `pause_after_spec=True`), `disc_discard:<id>`, rechazo de otro `chat_id`, `/confirm --pause-after-spec` y `/discard`.
   - CLI (`CliRunner`): `factory telegram --once --json` contra `ThreadingHTTPServer` ejecutando un flujo `/new` real sobre `factory.db`, y `factory status <task_id>` mostrando `pause_after_spec` y `context_brief`.
