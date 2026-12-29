# Módulo Vertical: `control-center-api-and-streaming` (`Spec 14`)

> **Spec de referencia**: [`specs/14-control-center-api-and-streaming/spec.md`](../../../specs/14-control-center-api-and-streaming/spec.md)  
> **Estado**: Implementado, verificado (`357 passed` totales) y auditado en contexto limpio por Neon (`VERDICT: APPROVED`).

---

## 1. Capacidad Funcional
Adaptador de entrada Web API + Streaming Híbrido SSE (`factory serve`) sobre el núcleo hexagonal existente, empaquetado como extra opcional `.[web]` (`fastapi`, `uvicorn`) con endurecimiento de concurrencia y seguridad *fail-closed*:

1. **Extra Opcional `.[web]`, `WebConfig` y CLI `factory serve`**:
   - Dependencias web aisladas en `[project.optional-dependencies].web` en `pyproject.toml` con import perezoso en `cli.py` para mantener intacto el núcleo CLI/worker sin FastAPI/Uvicorn.
   - `WebConfig` en cascada (`host="127.0.0.1"`, `port=8787`, `token_env="COMPASS_WEB_TOKEN"`, `cookie_secure=True`, herencia de `telegram.repos`, `static_dir`, `events_path`, `live_logs_dir`, `cors_origins`).
   - Plantilla genérica de reverse proxy en [`docs/Caddyfile.example`](../../../docs/Caddyfile.example) con `flush_interval -1` para SSE y cero hardcoding personal.
2. **Autenticación *Fail-Closed* (HMAC Cookie + Bearer)**:
   - Rechazo obligatorio al arrancar si falta token (`< 16` chars) o si `--insecure-dev` se intenta fuera de loopback (`127.0.0.1`/`localhost`/`::1`).
   - Middleware *fail-closed* sobre `/api` y `/api/*` (salvo `/api/health`, `/api/auth/login`, `/api/auth/logout`) devolviendo `401` sin credenciales y preservando `405` / JSON `404`.
   - Cookies firmadas HMAC-SHA256 (`HttpOnly; SameSite=Strict`, sin guardar el token maestro en claro) con revocación verificada y poda automática de nonces expirados.
3. **Streaming Híbrido SSE y Logs Incrementales**:
   - Eventos finos (`stage_started`, `stage_completed`, `discovery_turn_started`, `discovery_turn_completed`) emitidos a `events.jsonl` y filtrados en `TelegramNotifier` para no generar spam.
   - `execute_subprocess(..., on_output_line=...)` con lectores paralelos `daemon=True`, `errors="replace"` y cleanup `os.killpg` sin deadlocks.
   - `LiveLogSinkPort` / `JsonlLiveLogSink` thread-safe con lectura incremental por `byte_offset` (evitando O(N²)) y tope de bytes por tarea.
   - Endpoints `GET /api/events` y `GET /api/tasks/{task_id}/stream` no bloqueantes (`asyncio.to_thread`, `X-Accel-Buffering: no`, `is_disconnected()`, cursor unificado `evt:<n>|log:<m>`).
4. **REST Completo, HTTP `Range 206`, Discovery Multi-Hilo y Chat Read-Only `/ask`**:
   - `/api/meta`, `PATCH /api/settings/models` (validación atómica), `/api/metrics`, `/api/tasks`, `/diff` (`ArtifactStore` + fallback worktree), `/approve`, `/decide`, `/feedback`, `/cancel`.
   - `GET /api/tasks/{id}` proyecta `failure_cause` (`infrastructure` o `checks`) en cada `step_runs[]` fallido de `check` o `verify` con ejecutor verificado y código de salida, reutilizando el clasificador de `core/review_breaker.py`. Audits, ejecutores desconocidos y registros sin información suficiente mantienen `failure_cause: null`; no se infiere del texto ni de la posición.
   - Artefactos multimedia con streaming por chunks `64 KiB` y soporte RFC 9110 `Range` (`200`, `206 Partial Content`, `416 Range Not Satisfiable`) + anti-*path-traversal*.
   - `DiscoveryService` multi-hilo (`list_discovery_sessions`, `allow_multiple_active=True`, `reply_session_by_id`, overrides en `confirm_session`) con `_InFlightGuard` (`409 Conflict` ante concurrencia sobre la misma sesión) y `_PathLockRegistry`.
   - Chat read-only sobre tareas (`POST /api/tasks/{task_id}/ask` → `DiscoveryService.ask_task_question`) rechazando `RUNNING`/`QUEUED` con `409`, coordinado con `task_guard` frente a gobernanza y re-verificando estado antes de `capture_snapshot`/`restore_snapshot`.
   - Endurecimiento SQLite WAL (`timeout=30.0`, `PRAGMA busy_timeout=5000;`) y servicio opcional de bundle estático SPA (`static_dir/index.html`).

---

## 2. Corte Vertical (Dominio → Puertos → Adaptadores → CLI)

1. **Dominio puro (`src/compass_factory/core/`)**:
   - [`models.py`](../../../src/compass_factory/core/models.py): `WebConfig`, `FactoryConfig.web`, `TaskQuestionAnswer`.
   - [`discovery.py`](../../../src/compass_factory/core/discovery.py): `list_sessions`, `allow_multiple_active`, `reply_session_by_id`, `ask_task_question`, `_PathLockRegistry`, eventos SSE de Discovery.
   - [`orchestrator.py`](../../../src/compass_factory/core/orchestrator.py): emisión de `stage_started`/`stage_completed` y hook `live_log_sink`.
2. **Puertos (`src/compass_factory/ports/`)**:
   - [`live_log.py`](../../../src/compass_factory/ports/live_log.py): `LiveLogEntry`, `LiveLogSinkPort`.
   - [`discovery_store.py`](../../../src/compass_factory/ports/discovery_store.py): `list_discovery_sessions`.
3. **Adaptadores, CLI y Plantilla (`src/compass_factory/`, `docs/`)**:
   - [`web_api.py`](../../../src/compass_factory/adapters/web_api.py), [`local_live_log.py`](../../../src/compass_factory/adapters/local_live_log.py), [`runner_common.py`](../../../src/compass_factory/adapters/runner_common.py), [`notifiers.py`](../../../src/compass_factory/adapters/notifiers.py), [`sqlite_store.py`](../../../src/compass_factory/adapters/sqlite_store.py), [`config_loader.py`](../../../src/compass_factory/adapters/config_loader.py), [`cli.py`](../../../src/compass_factory/cli.py), [`docs/Caddyfile.example`](../../../docs/Caddyfile.example).

---

## 3. Suite de Pruebas (`tests/`)
- `tests/test_web_config_and_live_log.py` (`WebConfig`, `JsonlLiveLogSink` incremental/concurrencia, `execute_subprocess` streaming/timeout/UTF-8, filtrado `TelegramNotifier`, SQLite WAL multi-hilo).
- `tests/test_discovery_multithread_and_task_ask.py` (Discovery multi-hilo preservando Telegram, `reply_session_by_id`, `ask_task_question` read-only + `RUNNING`/`QUEUED` -> `409` + reversión snapshot).
- `tests/test_web_api_auth_and_rest.py` (auth fail-closed, logout DoS regression, `401`/`405`/`404`, REST completo, HTTP `Range 206`/`416`, barreras reales `threading.Barrier` en Discovery `/messages` y `/ask` vs `/feedback`, SPA fallback).
- `tests/test_web_api_sse_and_cli.py` (SSE `/api/events` y `/api/tasks/{id}/stream`, cursor `evt:N|log:M`, truncado/corrupto, `factory serve` fail-closed y carga perezosa sin `.[web]`).
