# Spec 14: Backend API, Streaming Híbrido SSE y Discovery Multi-Hilo (`14-control-center-api-and-streaming`)

**Estado**: Implementado y Auditado (APPROVED)  
**Fase**: Fase 4 — Compass Control Center (PWA) y Validación Visual Multimedia (segundo bloque vertical de Fase 4; 100 % Backend / API / Streaming, sin interfaz visual todavía).  
**Base de Diseño**: `docs/PRODUCT_INTENT.md` (Decisiones 10 y 11), `docs/brain/architecture.md` (Reglas 1–7) y `docs/brain/decisions/0003-control-center-pwa-and-multimedia-evidence.md`.

---

## 1. Problema y Alcance Funcional

Tras completar la Spec 13, `compass-factory` persiste tareas, pasos, evidencias de verificación, artefactos multimedia (PNG/WebP/JPG/MP4/WebM) y snapshots de *unified diff* (`diff.patch`) en SQLite WAL (`factory.db`), `events.jsonl` y `<artifacts_root>/<task_id>/`. Sin embargo, hoy solo existen adaptadores de entrada por CLI (`factory`) y Telegram (`factory telegram`):

1. No existe un servidor HTTP/SSE agnóstico que exponga el núcleo hexagonal para una PWA moderna sin duplicar lógica de negocio.
2. `events.jsonl` solo emite hitos gruesos (`task_completed`, `task_awaiting_approval`, etc.) sin eventos de progreso por etapa (`stage_started`, `stage_completed`), y `execute_subprocess` bloquea hasta el final del turno sin permitir un canal opcional de actividad en vivo.
3. `DiscoveryService` y `DiscoveryStorePort` solo exponen el flujo de sesión única por `chat_id` (orientado a Telegram), sin listar sesiones ni responder directamente por `session_id` desde múltiples hilos en la PWA.
4. No existe una capa de servicio HTTP para artefactos multimedia con soporte **`Range` (`206 Partial Content`)**, imprescindible para reproducir vídeos MP4/WebM en Safari iOS PWA, ni autenticación *fail-closed* diseñada para desplegar detrás de reverse proxy Caddy + Cloudflare Access (o Cloudflare Tunnel / Tailscale Serve).

Esta **Spec 14** introduce el **adaptador de entrada Web API + Streaming SSE (`factory serve`)** como extra opcional `.[web]` en `pyproject.toml`, manteniendo el núcleo CLI/worker ligero y 100 % hexagonal:

1. **Dependencia Opcional `.[web]` y Configuración `WebConfig` (`factory.yaml` + cascada)**:
   - Extra opcional `web = ["fastapi>=0.115.0", "uvicorn>=0.30.0"]` en `pyproject.toml` (y `httpx` en `dev` para tests ASGI). Importación perezosa en `cli.py`: si se invoca `factory serve` sin `.[web]`, muestra un error claro con el comando de instalación sin afectar al resto del CLI ni al worker.
   - Nuevo bloque declarativo opcional `web:` en `FactoryConfig` (`WebConfig`):
     - `host: str = "127.0.0.1"`
     - `port: int = 8787`
     - `token_env: str = "COMPASS_WEB_TOKEN"`
     - `cookie_name: str = "compass_session"`
     - `cookie_secure: bool = True`
     - `static_dir: Path | None = None` (preparado para servir `web/dist` en Spec 15)
     - `events_path: Path | None = None` (defecto `<db_path.parent>/events.jsonl`)
     - `live_logs_dir: Path | None = None` (defecto `<db_path.parent>/live_logs`)
     - `repos: dict[str, Path] = {}` (si está vacío, hereda los alias autorizados de `telegram.repos` para evitar duplicación)
     - `cors_origins: tuple[str, ...] = ()` (strict same-origin por defecto; configurable explícitamente para desarrollo local con Vite).
2. **Autenticación *Fail-Closed* y Seguridad de Red**:
   - `factory serve` / `create_web_app` exige un secreto válido en `os.environ[config.web.token_env]` (mínimo 16 caracteres) y **se niega a arrancar** (*fail-closed*) si falta o está vacío, salvo flag explícito `--insecure-dev` que además **solo se permite en interfaces loopback** (`127.0.0.1`, `localhost`, `::1`).
   - Rutas de autenticación:
     - `GET /api/health` → público mínimo (`{"status": "ok"}`, cero fuga de datos).
     - `POST /api/auth/login` → valida token en tiempo constante (`hmac.compare_digest`), emite cookie firmada (HMAC-SHA256 con expiración) `HttpOnly; SameSite=Strict` (y `Secure` según `cookie_secure`).
     - `POST /api/auth/logout` → invalida/limpia la cookie de sesión.
     - `GET /api/auth/me` → devuelve estado autenticado (`200`) o `401`.
   - Toda ruta `/api/*` restante exige cookie de sesión válida o cabecera `Authorization: Bearer <token>` (comparación en tiempo constante), devolviendo `401 Unauthorized` si falla.
3. **Streaming Híbrido SSE (Eventos de Etapa + Consola Opcional en Vivo)**:
   - **Eventos granulares en `SddPipelineOrchestrator` y `DiscoveryService`**: emitir `stage_started`, `stage_completed`, `discovery_turn_started` y `discovery_turn_completed` hacia `NotifierPort` (`events.jsonl`), y actualizar `TelegramNotifier` para **filtrar** esos eventos de progreso fino (evitando spam en Telegram mientras mantiene todas las alertas existentes).
   - **Captura incremental opcional por líneas (`runner_common.py` + `live_logs`)**: extender `execute_subprocess` con callback opcional `on_output_line: Callable[[str, str], None] | None = None` (preservando timeout estricto `os.killpg` y `SubprocessOutcome` idéntico) y un sink ligero JSONL por tarea (`<live_logs_dir>/<task_id>.jsonl`) para que la PWA pueda abrir el desplegable opcional *"Ver actividad / consola"* sin bloquear runners que solo emiten JSON al cierre.
   - **Endpoints SSE (`text/event-stream`, `Cache-Control: no-cache`, `X-Accel-Buffering: no`)**:
     - `GET /api/events` (soporte `Last-Event-ID` y `?since=`, replay acotado inicial + *tail* reactivo de `events.jsonl` + *keepalive* periódico compatible con Caddy y Cloudflare).
     - `GET /api/tasks/{task_id}/stream` (stream SSE combinado de eventos de la tarea y líneas en vivo de `<live_logs_dir>/<task_id>.jsonl`).
4. **REST API de Tareas, Gobernanza, Diffs, Modelos y Métricas**:
   - `GET /api/meta` → repos autorizados (por alias), workflows disponibles (`WorkflowLoaderPort`), presets, `model_catalog`, runners registrados y runtime settings efectivos.
   - `PATCH /api/settings/models` → actualización remota de preset o override de rol vía `TaskStorePort.set_runtime_setting` (misma validación que CLI/Telegram).
   - `GET /api/metrics` → métricas comparables por workflow (`TaskStorePort.get_workflow_metrics`).
   - `GET /api/tasks` (filtros `?status=`, `?repo=`, `?limit=`) y `POST /api/tasks` (encolar nueva tarea por `repo_alias` autorizado anti-*path-traversal*, `title`, `workflow_name`, `model_preset`, `role_overrides`, `pause_after_spec`, `depends_on_task_id`, `context_brief`).
   - `GET /api/tasks/{task_id}` → detalle completo (`task`, `step_runs`, `verification_evidence`, `pending_decision` estructurado y lista de `artifacts` con URLs relativas).
   - `GET /api/tasks/{task_id}/diff` → devuelve el *unified diff* desde `ArtifactStorePort` (`diff.patch`), con fallback read-only a `WorktreeManagerPort.capture_unified_diff` si el worktree sigue activo y aún no pasó por `risk_gate`.
   - Acciones de tarjetas interactivas (delegando 100 % en `SddPipelineOrchestrator`):
     - `POST /api/tasks/{task_id}/approve` (`{"note": "..."}`)
     - `POST /api/tasks/{task_id}/decide` (`{"option": 1..3}`)
     - `POST /api/tasks/{task_id}/feedback` (`{"message": "...", "target_stage": null}`)
     - `POST /api/tasks/{task_id}/cancel` (`{"reason": "..."}`)
5. **Servicio de Artefactos Multimedia con HTTP `Range` (`206 Partial Content`)**:
   - `GET /api/tasks/{task_id}/artifacts` → catálogo estructurado de artefactos persistidos.
   - `GET /api/tasks/{task_id}/artifacts/{artifact_path:path}` → resolución estricta vía `ArtifactStorePort.resolve_artifact_path` (rechaza *path traversal* con `400`/`403`, inexistentes con `404`), cabeceras `Accept-Ranges: bytes`, `Content-Type`, `Content-Length`, respuesta completa `200` y soporte completo de `Range: bytes=start-end` → **`206 Partial Content`** + `Content-Range` (y `416` ante rangos fuera de límite) para reproducción de MP4/WebM en Safari iOS.
6. **Discovery Multi-Hilo, Chat Read-Only sobre Tareas (`/ask`), Concurrencia Segura y CLI `factory serve`**:
   - Extender `DiscoveryStorePort` / `SqliteTaskStore` con `list_discovery_sessions(status=None, limit=50)` y `DiscoveryService` con `allow_multiple_active: bool = False`, `reply_session_by_id(session_id, message, config)`, emisión opcional de eventos `discovery_turn_started`/`discovery_turn_completed`, y parámetros opcionales (`workflow_name`, `model_preset`, `role_overrides`) en `confirm_session`, preservando al 100 % la regla de sesión única por `chat_id` en Telegram.
   - **Chat Read-Only sobre una tarea (`POST /api/tasks/{task_id}/ask`, body `{"question": "..."}`)**: permite preguntar dudas en lenguaje natural sobre el diff, decisiones o evidencia de una tarea en revisión (`AWAITING_APPROVAL`, `COMPLETED`, `FAILED`, `PAUSED_COOLDOWN`) **sin mutar su estado ni relanzar el Builder**. Usa un turno `read_only=True` con contexto de `diff.patch`, `step_runs` y `verification_evidence` (protegido por snapshot/restore cuando inspecciona worktree inactivo, y devolviendo `409 Conflict` si `task.status == RUNNING` para garantizar cero carreras con `FactoryWorker`).
   - **Endurecimiento de concurrencia FastAPI + SQLite + hilos**:
     - Todas las rutas síncronas/bloqueantes corren fuera del event loop (`def` en threadpool de AnyIO); los generadores SSE son estrictamente `async def` no bloqueantes con detección `request.is_disconnected()` y cancelación limpia al apagar el servidor.
     - Guardas por sesión/ruta (`threading.Lock` / rechazo `409 Conflict` ante dos turnos concurrentes sobre la misma sesión Discovery) evitando corrupción de snapshots y turnos duplicados.
     - `SqliteTaskStore._connect()` con `timeout` y `PRAGMA busy_timeout=5000` por conexión para coexistencia limpia entre hilos FastAPI y `FactoryWorker`.
     - Lectura por chunks (`64 KiB`) al servir artefactos binarios/MP4 con `Range 206` (sin cargar vídeos enteros en RAM).
   - Endpoints Discovery: `GET /api/discovery/sessions`, `POST /api/discovery/sessions`, `GET /api/discovery/sessions/{session_id}`, `POST /api/discovery/sessions/{session_id}/messages`, `POST /api/discovery/sessions/{session_id}/confirm`, `POST /api/discovery/sessions/{session_id}/discard`.
   - Servicio opcional de ficheros estáticos cuando `static_dir` contiene `index.html` (con fallback SPA excluyendo `/api/*`) y subcomando *thin client* `factory serve [--host] [--port] [--config] [--db] [--static-dir] [--insecure-dev]` + plantilla comentada `docs/Caddyfile.example` (con `flush_interval -1` para SSE) sin hardcoding personal.

---

## 2. Fuera de Alcance (Non-Goals)

Queda explícitamente fuera de esta Spec 14:

- **Toda decisión de diseño visual, paleta, tipografía, layout, componentes React/Vite/Tailwind y *UI Design Gate* (`docs/brain/design.md`)**: corresponden íntegramente a la **Spec 15 (`15-control-center-pwa-ui`)**, que se diseñará despacio con el usuario antes de escribir una sola línea de frontend.
- WebSockets bidireccionales y streaming token-a-token vía PTY (descartados en ADR 0003).
- Empaquetado Docker Compose completo de producción, concurrencia `> 1` y `Factory Brain` (bloque posterior).
- Modificación de configuraciones privadas de la VPS (`Caddyfile` real de producción); aquí solo se incluye una plantilla genérica de referencia sin datos personales.

---

## 3. Criterios de Aceptación (`CA-1` a `CA-7`)

### `CA-1` — Extra `.[web]`, `WebConfig` en Cascada y CLI `factory serve`
- **Dado** `pyproject.toml`, **entonces** define el extra opcional `web` (`fastapi`, `uvicorn`) sin añadirlos a `dependencies` base del núcleo CLI/worker.
- **Dado** `CascadeConfigLoader.load(...)` con y sin bloque `web:` en `factory.yaml`, **entonces** aplica los defaults seguros (`host="127.0.0.1"`, `port=8787`, `token_env="COMPASS_WEB_TOKEN"`, `cookie_secure=True`, herencia de `telegram.repos` si `web.repos` está vacío) y lanza `ConfigLoadError` ante puertos fuera de rango (`1..65535`), tipos inválidos o configuraciones corruptas.
- **Cuando** `factory serve` se invoca sin token configurado (y sin `--insecure-dev`) o con `--insecure-dev` sobre un host no-loopback (`0.0.0.0`), **entonces** falla de forma controlada (*fail-closed*) con código de salida distinto de `0`.

### `CA-2` — Autenticación *Fail-Closed* (Cookie `HttpOnly` + Bearer Token)
- **Dado** una app ASGI creada con `create_web_app(..., auth_token=...)`:
  - `GET /api/health` responde `200 {"status": "ok"}` sin credenciales.
  - Cualquier otro endpoint `/api/*` responde `401 Unauthorized` sin credenciales o con token/cookie inválida o manipulada.
  - `POST /api/auth/login` con el token correcto responde `200`, emite cookie firmada `HttpOnly; SameSite=Strict` (y `Secure` según config), habilita `GET /api/auth/me` (`200`) y el resto de rutas `/api/*`; `POST /api/auth/logout` limpia la cookie e invalida la sesión.
  - Las peticiones con `Authorization: Bearer <token>` válido también quedan autorizadas y con token incorrecto reciben `401`.

### `CA-3` — Streaming Híbrido SSE (Eventos de Etapa sin Spam en Telegram + Stream en Vivo)
- **Dado** una ejecución del orquestador con `JsonlFileNotifier` y `TelegramNotifier`:
  - `SddPipelineOrchestrator` emite eventos `stage_started` y `stage_completed` que se persisten en `events.jsonl`, mientras `TelegramNotifier` los filtra sin enviar mensajes extra a Telegram.
- **Dado** `execute_subprocess(..., on_output_line=callback)` sobre un subproceso real que imprime varias líneas progresivamente, **entonces** `callback` recibe las líneas en orden mientras el subproceso corre y `SubprocessOutcome` sigue devolviendo `stdout`, `stderr`, `exit_code` y timeouts idénticos.
- **Dado** `GET /api/events` y `GET /api/tasks/{task_id}/stream` (autenticados):
  - Devuelven `Content-Type: text/event-stream`, cabeceras anti-buffering (`Cache-Control: no-cache`, `X-Accel-Buffering: no`), entregan eventos estructurados SSE (`id:`, `event:`, `data:`) desde `events.jsonl` y `<live_logs_dir>/<task_id>.jsonl`, y respetan `Last-Event-ID` / `?since=` para reanudación sin pérdida.

### `CA-4` — API REST Completa de Tareas, Gobernanza, Diff, Modelos y Métricas
- **Dado** repositorios autorizados por alias en `config.web.repos` (o `telegram.repos`):
  - `POST /api/tasks` encola tareas únicamente para alias autorizados (rechazando rutas arbitrarias / *path traversal* con `400`/`403`) y soporta `workflow_name`, `model_preset`, `role_overrides`, `pause_after_spec` y `depends_on_task_id`.
  - `GET /api/tasks` y `GET /api/tasks/{task_id}` devuelven estado, `step_runs`, `verification_evidence` deserializado, `pending_decision` (si aplica) y listado de `artifacts`.
  - `GET /api/tasks/{task_id}/diff` sirve el snapshot `diff.patch` persistido (o fallback read-only desde el worktree activo) y devuelve `404` si no hay diff disponible.
  - `POST /api/tasks/{task_id}/approve`, `/decide`, `/feedback` y `/cancel` ejecutan las transiciones reales en `SddPipelineOrchestrator`, devolviendo `409 Conflict` ante transiciones inválidas (`InvalidStateTransitionError`) y `404` ante `task_id` inexistente.
  - `GET /api/meta`, `PATCH /api/settings/models` y `GET /api/metrics` leen/actualizan presets/modelos y devuelven `WorkflowMetricsSummary` reales.

### `CA-5` — Servicio de Artefactos Multimedia con HTTP `Range` (`206 Partial Content`)
- **Dado** artefactos reales (`.png`, `.mp4`, `diff.patch`) almacenados en `LocalArtifactStore` para una tarea:
  - `GET /api/tasks/{task_id}/artifacts` devuelve la lista de artefactos con sus metadatos (`path`, `kind`, `mime_type`, `size_bytes`, `url`).
  - `GET /api/tasks/{task_id}/artifacts/{path}` sin cabecera `Range` responde `200`, `Accept-Ranges: bytes` y `Content-Type` exacto con el contenido binario íntegro.
  - Con `Range: bytes=0-15` (y rangos abiertos `bytes=10-` o sufijo `bytes=-8`), responde **`206 Partial Content`** con `Content-Range: bytes <start>-<end>/<total>` y los bytes exactos; ante rango inválido responde `416 Range Not Satisfiable`.
  - Cualquier intento de *path traversal* (`..`, rutas escapadas) responde `400`/`403` y nunca expone ficheros fuera del almacén.

### `CA-6` — Discovery Multi-Hilo, Chat Read-Only sobre Tareas (`/ask`) y Soporte SPA Estático
- **Dado** `DiscoveryStorePort` / `DiscoveryService`:
  - `POST /api/discovery/sessions` permite crear múltiples sesiones `ACTIVE` concurrentes desde la PWA (`allow_multiple_active=True`) sin romper la restricción de sesión única por `chat_id` en Telegram (`allow_multiple_active=False` por defecto).
  - `GET /api/discovery/sessions`, `GET /api/discovery/sessions/{id}`, `POST .../messages`, `POST .../confirm` (con `pause_after_spec` / `workflow_name` / `model_preset` opcionales) y `POST .../discard` operan de punta a punta persistiendo turnos en SQLite, emitiendo `discovery_turn_started`/`discovery_turn_completed` en `events.jsonl` (filtrados en `TelegramNotifier`) y encolando la tarea al confirmar.
- **Dado** una tarea existente:
  - `POST /api/tasks/{task_id}/ask` con `{"question": "..."}` ejecuta un turno `read_only=True` con contexto de `diff.patch`, `step_runs` y `verification_evidence` **sin alterar** el estado ni `step_runs` de la tarea, devolviendo la respuesta + tokens/coste; si `task.status == TaskStatus.RUNNING`, devuelve `409 Conflict` para evitar carreras con el worker activo.
- **Dado** `static_dir` configurado con `index.html`, **entonces** `GET /` y rutas SPA no-API devuelven `index.html`, mientras rutas inexistentes bajo `/api/*` siguen devolviendo JSON `404`.

### `CA-7` — Concurrencia Segura (FastAPI / Hilos / SQLite WAL / Subprocesos) y Cero Regresiones
- **Dado** peticiones concurrentes sobre la misma sesión Discovery (`POST /api/discovery/sessions/{id}/messages` simultáneos), **entonces** el guard de concurrencia rechaza la segunda con `409 Conflict` (sin corromper turnos ni snapshots).
- **Dado** lecturas/escrituras concurrentes entre múltiples hilos sobre `SqliteTaskStore`, **entonces** `PRAGMA busy_timeout` evita `OperationalError: database is locked` bajo contención moderada.
- **Dado** `execute_subprocess` con `on_output_line` y un subproceso lento que excede `timeout_sec`, **entonces** `os.killpg` limpia el grupo de procesos y los hilos lectores terminan limpiamente sin deadlock ni bloqueo.
- **Dado** un cliente SSE que se desconecta o un archivo `events.jsonl` con una línea parcialmente escrita, **entonces** el generador SSE se cierra limpiamente sin filtrar tareas ni crashear el servidor.
- Toda la suite existente (`330+` tests), `ruff check src tests` y `compass check` pasan con `0` errores.

---

## 4. Seams Preliminares

1. **Dominio puro (`src/compass_factory/core/`)**:
   - `models.py`: `WebConfig`, campo `web: WebConfig` en `FactoryConfig`.
   - `discovery.py`: `list_sessions`, `allow_multiple_active` en `start_session`, `reply_session_by_id`, overrides opcionales en `confirm_session`.
   - `orchestrator.py`: emisión de `stage_started` / `stage_completed` y hook opcional `live_log_sink` para streaming incremental por tarea.
2. **Puertos (`src/compass_factory/ports/`)**:
   - `discovery_store.py`: `list_discovery_sessions(status=None, limit=50)`.
   - `live_log.py` *(nuevo)*: `LiveLogSinkPort` (`append_line`, `read_lines`, `clear_task_log`).
3. **Adaptadores (`src/compass_factory/adapters/`)**:
   - `config_loader.py`: `_parse_web` + validación en cascada.
   - `sqlite_store.py`: implementación de `list_discovery_sessions`.
   - `notifiers.py`: filtrado de `stage_started` / `stage_completed` en `TelegramNotifier` (preservando emisión completa en `JsonlFileNotifier`).
   - `runner_common.py`: callback opcional `on_output_line` en `execute_subprocess`.
   - `local_live_log.py` *(nuevo)*: `JsonlLiveLogSink` (append-only por tarea con rotación/límite seguro).
   - `web_api.py` *(nuevo)*: factoría ASGI `create_web_app(...)`, autenticación *fail-closed* (cookie firmada HMAC + Bearer), endpoints REST, streaming SSE (`events.jsonl` + `live_logs`), respuesta binaria con HTTP `Range 206` y servicio estático SPA opcional.
4. **CLI y Configuración de Referencia**:
   - `pyproject.toml`: extra opcional `web` (`fastapi`, `uvicorn`) + `httpx` en `dev`.
   - `cli.py`: subcomando *thin client* `factory serve` con import perezoso de `web_api` / `uvicorn`.
   - `docs/Caddyfile.example` *(o sección en `factory.example.yaml`)*: plantilla genérica sin hardcoding personal mostrando reverse proxy con `flush_interval -1` para SSE.
