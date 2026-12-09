# Plan Técnico: Spec 14 (`14-control-center-api-and-streaming`)

> **Spec de referencia**: [`specs/14-control-center-api-and-streaming/spec.md`](spec.md)

---

## 1. Architecture Alignment

Alineación estricta con [`docs/brain/architecture.md`](../../docs/brain/architecture.md):

- **Arquitectura Hexagonal (Reglas 1, 2, 4, 6)**:
  - Toda lógica de negocio (FSM, RiskGate, Discovery, Q&A read-only sobre tareas, validación de presets/modelos) permanece en `src/compass_factory/core/`.
  - `src/compass_factory/adapters/web_api.py` es un **adaptador de entrada delgado** (equivalente HTTP/SSE a `cli.py` y `telegram_bot.py`): parsea/valida payloads HTTP, aplica autenticación *fail-closed* y delegación a servicios de `core/` + puertos (`TaskStorePort`, `DiscoveryStorePort`, `ArtifactStorePort`, `LiveLogSinkPort`, `WorkflowLoaderPort`, `WorktreeManagerPort`).
  - `Zero Personal Hardcoding`: sin IPs, dominios ni repos personales en código, tests ni `docs/Caddyfile.example`.
  - Dependencias web en extra opcional `web` (`fastapi`, `uvicorn`) en `pyproject.toml`, con import perezoso en `cli.py`.
- **TDD en Seams reales (Regla 3)**:
  - Tests contra SQLite WAL real, `LocalArtifactStore` real, `JsonlFileNotifier` + `JsonlLiveLogSink` reales, `execute_subprocess` con subprocesos reales, repos Git reales y app ASGI real mediante `httpx.AsyncClient` / `starlette.testclient.TestClient` (sin red externa).

---

## 2. ADR Gate

Consulta obligatoria a [`docs/brain/decisions/index.md`](../../docs/brain/decisions/index.md):

- **ADR-0001 (Arquitectura Hexagonal)**: Cumplido. Nuevo puerto `LiveLogSinkPort` en `ports/live_log.py` y adaptadores `JsonlLiveLogSink` + `web_api.py` en `adapters/`.
- **ADR-0002 (Pipeline FSM y Persistencia Dual)**: Cumplido. No se alteran los 7 estados de Nivel 1 ni se requieren migraciones de esquema SQLite (`discovery_sessions` ya admite múltiples filas `ACTIVE`).
- **ADR-0003 (Control Center PWA, Streaming Híbrido SSE y Seguridad *Fail-Closed*)**: Implementa directamente las Decisiones 2, 3 y 5 del ADR 0003 (`factory serve` en `.[web]`, SSE híbrido sin WebSockets, HTTP `Range 206` y autenticación *fail-closed* en `127.0.0.1:8787`).

## 3. UI / Frontend Gate

- Esta Spec 14 **no** crea ni modifica interfaz visual (HTML/CSS/React/Vue/Svelte). Únicamente expone el adaptador API/SSE y el montaje opcional de `static_dir` cuando exista `index.html`. El **UI Design Gate** (`ui-design` → `docs/brain/design.md` + `e2e_cmd` Playwright) se abrirá con calma al inicio de la **Spec 15 (`15-control-center-pwa-ui`)**.

---

## 4. Arquitectura de Concurrencia, Hilos y Seguridad (Crítico para FastAPI + VPS ARM64)

1. **Separación estricta Event Loop vs. Threadpool (AnyIO)**:
   - Todos los endpoints REST que tocan SQLite, Git, `LocalArtifactStore`, `DiscoveryService` o `SddPipelineOrchestrator` se definen como handlers síncronos `def` (FastAPI los despacha automáticamente en el threadpool de AnyIO sin bloquear el event loop de SSE ni `/api/health`).
   - Los endpoints SSE (`GET /api/events`, `GET /api/tasks/{task_id}/stream`) son estrictamente `async def` usando `await asyncio.sleep(...)` (nunca `time.sleep`), verifican `await request.is_disconnected()` en cada ciclo y responden a cancelación/apagado del servidor limpiamente (`try ... finally` cerrando cualquier recurso).
2. **Concurrencia en SQLite WAL (`adapters/sqlite_store.py`)**:
   - `SqliteTaskStore._connect()` ya crea y cierra una conexión por operación (thread-safe entre hilos del pool).
   - Se endurece `_connect()` con `sqlite3.connect(self._db_path, timeout=30.0, isolation_level=None)` y `PRAGMA busy_timeout=5000;` para evitar `OperationalError: database is locked` cuando concurren hilos de FastAPI y `FactoryWorker`.
3. **Protección contra Carreras de Snapshot y Doble Envío (`web_api.py` + `core/discovery.py`)**:
   - **Guard de sesión Discovery**: un gestor thread-safe de sesiones en vuelo (`_InFlightGuard` con `threading.Lock` + `set[str]`) rechaza con **`409 Conflict`** cualquier segundo `POST /messages`, `/confirm` o `/discard` simultáneo sobre la misma `session_id` mientras un turno está en curso.
   - **Lock por ruta de repositorio/worktree (`_PathLockRegistry`)**: serializa el ciclo `capture_snapshot` → `runner.run(read_only=True)` → `restore_snapshot` sobre un mismo `repo_path` o `worktree_path`, evitando que dos chats/preguntas simultáneas sobre el mismo repo interfieran sus snapshots.
   - **Protección contra worker activo en `/api/tasks/{task_id}/ask`**: si `task.status == TaskStatus.RUNNING`, el endpoint rechaza con **`409 Conflict`** (`"Cannot run read-only Q&A while task is actively RUNNING"`), garantizando que `capture_snapshot`/`restore_snapshot` **jamás** compite con un Builder editando el worktree. Si el worktree fue podado, responde leyendo `repo_path` en modo lectura con el contexto de `diff.patch` + `step_runs` + `verification_evidence` persistidos.
4. **Streaming de Subprocesos Sin Deadlocks (`adapters/runner_common.py` + `adapters/local_live_log.py`)**:
   - Cuando `execute_subprocess(..., on_output_line=...)` recibe un callback, dos hilos `daemon=True` leen línea a línea `proc.stdout` y `proc.stderr` en paralelo (evitando deadlocks por llenado del buffer OS de pipes), acumulando también la salida completa.
   - El hilo principal ejecuta `proc.wait(timeout=timeout_sec)`; ante `TimeoutExpired`, ejecuta `os.killpg(proc.pid, signal.SIGKILL)` y hace `join(timeout=2.0)` sobre los hilos lectores para evitar bloqueos incluso ante descriptores heredados.
   - `JsonlLiveLogSink` protege escrituras con `threading.Lock` y aplica tope de tamaño por tarea (`max_bytes_per_task`, defecto `2_000_000` bytes) para proteger el disco NVMe de la VPS.
   - El lector SSE de `events.jsonl` y `live_logs/<task_id>.jsonl` tolera líneas incompletas (espera a `\n`) o JSON malformado (omite sin tumbar el stream).
5. **Streaming Binario de Artefactos sin Saturar RAM + HTTP `Range 206`**:
   - `GET /api/tasks/{task_id}/artifacts/{path}` lee y envía en bloques fijos de `64 KiB` (`StreamingResponse`), nunca `read_bytes()` entero en memoria.
   - Parser estricto de `Range` (RFC 9110 single byte-range: `bytes=start-end`, `bytes=start-`, `bytes=-suffix`) devolviendo `206 Partial Content` + `Content-Range: bytes start-end/total` + `Content-Length` exacto, o `416 Range Not Satisfiable` + `Content-Range: bytes */total` ante rangos inválidos/fuera de rango.
6. **Autenticación *Fail-Closed* y Cookie Firmada**:
   - Token maestro en `os.environ[config.web.token_env]` (mínimo 16 caracteres). Si falta o es corto y no hay `--insecure-dev` en loopback, lanza `WebAuthConfigError` al iniciar.
   - Cookie firmada HMAC-SHA256 (`v1.<exp_unix>.<nonce>.<sig_hex>`), validada con `hmac.compare_digest` y comprobación de expiración (`max_age=7*86400`), `HttpOnly`, `SameSite=Strict`, `Secure=config.web.cookie_secure`. Nunca se almacena el token maestro en claro en la cookie.

---

## 5. Diseño Detallado por Componente

### 5.1 Modelos, Configuración y Extra `.[web]` (`pyproject.toml`, `core/models.py`, `adapters/config_loader.py`)
- `pyproject.toml`: añadir `web = ["fastapi>=0.115.0", "uvicorn>=0.30.0"]` en `[project.optional-dependencies]` y `"httpx>=0.27.0"` en `dev`.
- `core/models.py`: `WebConfig(host="127.0.0.1", port=8787, token_env="COMPASS_WEB_TOKEN", cookie_name="compass_session", cookie_secure=True, static_dir=None, events_path=None, live_logs_dir=None, repos={}, cors_origins=())` + `FactoryConfig.web: WebConfig`.
- `adapters/config_loader.py`: `_parse_web` + validación estricta (`1 <= port <= 65535`, `host` no vacío, `token_env` no vacío, `cookie_name` válido, resolución relativa de `static_dir`/`events_path`/`live_logs_dir`/`repos`, herencia automática de `telegram.repos` cuando `web.repos` está vacío).

### 5.2 Streaming Incremental, Live Logs y Eventos de Etapa (`ports/live_log.py`, `adapters/local_live_log.py`, `adapters/runner_common.py`, `adapters/notifiers.py`, `core/orchestrator.py`)
- `ports/live_log.py`: `LiveLogEntry(seq, ts, task_id, stage_id, stream, text)` y `LiveLogSinkPort` (`append_line`, `read_lines(task_id, *, since_seq=0, limit=500)`, `clear_task_log`).
- `adapters/local_live_log.py`: `JsonlLiveLogSink(root_dir, max_bytes_per_task=2_000_000)` con validación anti-traversal de `task_id`, `threading.Lock`, numeración secuencial y tope de tamaño.
- `adapters/runner_common.py`: `execute_subprocess(..., on_output_line: Callable[[str, str], None] | None = None)` con hilos lectores paralelos y cleanup de timeout.
- `adapters/notifiers.py`: `_FINE_GRAINED_EVENTS = frozenset({"stage_started", "stage_completed", "discovery_turn_started", "discovery_turn_completed"})`; `TelegramNotifier.notify` ignora eventos en `_FINE_GRAINED_EVENTS` mientras `JsonlFileNotifier` los persiste todos.
- `core/orchestrator.py`: emitir `stage_started` y `stage_completed` alrededor de cada etapa; aceptar opcionalmente `live_log_sink: LiveLogSinkPort | None = None` y registrar en `live_log_sink` los cambios de etapa / salidas disponibles (y propagar `on_output_line` si el runner/contexto lo admite).

### 5.3 Discovery Multi-Hilo y Task Q&A Read-Only (`ports/discovery_store.py`, `adapters/sqlite_store.py`, `core/discovery.py`)
- `SqliteTaskStore`: endurecer `_connect()` (`timeout=30.0` + `PRAGMA busy_timeout=5000;`) e implementar `list_discovery_sessions(status: DiscoveryStatus | None = None, limit: int = 50) -> list[DiscoverySessionRecord]`.
- `DiscoveryService`:
  - `notifier: NotifierPort | None = None` opcional para emitir `discovery_turn_started` / `discovery_turn_completed` (usando `NotificationEvent` con `task_id=session_id` o `status=TaskStatus.RUNNING`/`COMPLETED`).
  - `list_sessions(status=None, limit=50)`.
  - `start_session(..., allow_multiple_active: bool = False)` (default `False` preserva 100 % Telegram).
  - `reply_session_by_id(session_id: str, message: str, config: FactoryConfig) -> tuple[DiscoverySessionRecord, str]`.
  - `confirm_session(..., workflow_name: str | None = None, model_preset: str | None = None, role_overrides: dict[str, str] | None = None)` propagando overrides opcionales a `enqueue_task`.
  - `ask_task_question(task: TaskRecord, question: str, *, config: FactoryConfig, step_runs: Sequence[StepRunRecord] = (), diff_text: str | None = None, evidence: VerificationEvidence | None = None) -> TaskQuestionAnswer`:
    - Si `task.status == TaskStatus.RUNNING`, lanza `InvalidStateTransitionError` (mapeado a `409 Conflict`).
    - Construye prompt estrictamente `read_only=True` con `diff_text`, `step_runs` recientes y `VerificationEvidence`.
    - Inspecciona `worktree_path` (si existe en disco) o `repo_path` en fallback bajo snapshot/restore y devuelve `TaskQuestionAnswer(answer, input_tokens, output_tokens, cached_tokens, cost_usd, runner, model)`.

### 5.4 Adaptador ASGI `web_api.py`, CLI `factory serve` y `docs/Caddyfile.example`
- `adapters/web_api.py`:
  - `WebAuthConfigError(ValueError)` y `WebAppContext` inyectando dependencias (`config`, `config_loader`, `store`, `orchestrator`, `discovery_service`, `artifact_store`, `live_log_sink`, `workflow_loader`, `worktree_manager`, `events_path`, `auth_token`, `insecure_dev`).
  - `create_web_app(ctx: WebAppContext, *, sse_poll_interval_sec: float = 0.25, sse_heartbeat_sec: float = 15.0, sse_max_events: int | None = None) -> FastAPI` (parámetros de polling/max_events pensados para tests deterministas y rápidos sin sleeps largos!).
  - Todos los endpoints descritos en `spec.md` (`CA-2` a `CA-6`), mapeo limpio de excepciones de dominio (`LookupError` -> `404`, `InvalidStateTransitionError` -> `409`, `ValueError` -> `400`, `ArtifactSecurityError` -> `403`, `ArtifactNotFoundError` -> `404`).
  - Montaje opcional de `static_dir` (solo si existe `index.html`, sirviendo estáticos y fallback SPA para rutas que NO empiezan por `/api/`).
- `cli.py`: subcomando *thin client* `factory serve` (import perezoso de `uvicorn` y `create_web_app`, validación *fail-closed* de token y loopback).
- `docs/Caddyfile.example`: plantilla genérica comentada mostrando Virtual Hosting por dominio + `flush_interval -1` para SSE + Cloudflare Access, sin datos personales.

---

## 6. Seams bajo Prueba (`tests/`)

1. **`tests/test_web_config_and_live_log.py`** *(CA-1, CA-3, CA-7)*:
   - Defaults, cascada, herencia de `telegram.repos` y errores `ConfigLoadError` de `WebConfig`.
   - `JsonlLiveLogSink`: escritura concurrente multi-hilo, tope de bytes, `since_seq` y rechazo anti-traversal.
   - `execute_subprocess(..., on_output_line=...)`: streaming progresivo real de `stdout`/`stderr` y timeout real con `os.killpg` sin deadlock.
   - `TelegramNotifier` filtrando `stage_started`/`stage_completed`/`discovery_turn_*` mientras `JsonlFileNotifier` los persiste.
   - Contención multi-hilo sobre `SqliteTaskStore` con `PRAGMA busy_timeout`.
2. **`tests/test_discovery_multithread_and_task_ask.py`** *(CA-6, CA-7)*:
   - `SqliteTaskStore.list_discovery_sessions`, múltiples sesiones `ACTIVE` con `allow_multiple_active=True` vs rechazo con `allow_multiple_active=False` (regresión Telegram).
   - `DiscoveryService.reply_session_by_id`, `confirm_session` con overrides (`workflow_name`, `model_preset`), emisión de `discovery_turn_started`/`discovery_turn_completed`.
   - `DiscoveryService.ask_task_question`: respuesta read-only con diff/evidencia sin mutar tarea ni `step_runs`, reversión de escrituras ilegales en snapshot, y rechazo `InvalidStateTransitionError` cuando `task.status == RUNNING`.
3. **`tests/test_web_api_auth_and_rest.py`** *(CA-1, CA-2, CA-4, CA-5, CA-6, CA-7)*:
   - *Fail-closed* sin token y rechazo de `--insecure-dev` en `0.0.0.0`.
   - `/api/health` público, `401` sin auth, login cookie `HttpOnly; SameSite=Strict` + logout + `/api/auth/me`, `Authorization: Bearer`, rechazo de cookie manipulada/expirada.
   - REST completo: `/api/meta`, `PATCH /api/settings/models`, `/api/metrics`, `POST /api/tasks` (alias autorizado vs rechazado), `GET /api/tasks/{id}`, `/diff` (desde `ArtifactStore` y fallback worktree), `/approve`, `/decide`, `/feedback`, `/cancel` (`409` en transición inválida, `404` en inexistente).
   - Artefactos multimedia con HTTP `Range`: `200` completo, `206` en `bytes=0-15`, `bytes=10-`, `bytes=-8`, `416` en rango inválido y `400`/`403` ante *path traversal*.
   - Discovery REST multi-hilo + `/api/tasks/{id}/ask` (`200` y `409` en `RUNNING`) + **test real de concurrencia** enviando 2 `POST /messages` simultáneos sobre la misma sesión verificando `409 Conflict` en la segunda.
   - Fallback SPA estático (`/` -> `index.html`, `/api/missing` -> JSON `404`).
4. **`tests/test_web_api_sse_and_cli.py`** *(CA-1, CA-3, CA-7)*:
   - Streams SSE `/api/events` (con `Last-Event-ID` / `?since=`, tolerancia a línea parcial/corrupta, cabeceras `text/event-stream` / `X-Accel-Buffering: no`) y `/api/tasks/{task_id}/stream` (combinando eventos y `live_logs`).
   - CLI `factory serve` validación *fail-closed* y mensaje limpio ante configuración inválida.
