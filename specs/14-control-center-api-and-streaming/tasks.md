# Tasks: Spec 14 (`14-control-center-api-and-streaming`)

> Regla SDD: cada tarea `[x]` completada debe seguir el ciclo `RED -> GREEN -> REFACTOR` e incluir su bloque `Prueba Observada:` con salida real de consola.

---

- [x] **T1 — Extra `.[web]`, `WebConfig`, `LiveLogSinkPort`, Streaming de Subprocesos y Endurecimiento SQLite (`CA-1`, `CA-3`, `CA-7`)**
  - Añadir extra opcional `web = ["fastapi>=0.115.0", "uvicorn>=0.30.0"]` y `"httpx>=0.27.0"` en `dev` en `pyproject.toml`, e instalar en `.venv` (`pip install -e ".[dev,web]"`).
  - Añadir `WebConfig` y `FactoryConfig.web` en `src/compass_factory/core/models.py`, y `_parse_web` + validación estricta en cascada en `src/compass_factory/adapters/config_loader.py` (con herencia de `telegram.repos`).
  - Crear `src/compass_factory/ports/live_log.py` (`LiveLogEntry`, `LiveLogSinkPort`) e implementar `src/compass_factory/adapters/local_live_log.py` (`JsonlLiveLogSink` thread-safe con tope de bytes y anti-traversal).
  - Extender `execute_subprocess` en `src/compass_factory/adapters/runner_common.py` con callback opcional `on_output_line` (lectores paralelos en hilos `daemon=True` + cleanup de timeout `os.killpg` sin deadlocks).
  - Filtrar eventos finos (`stage_started`, `stage_completed`, `discovery_turn_started`, `discovery_turn_completed`) en `TelegramNotifier` (`src/compass_factory/adapters/notifiers.py`) manteniendo escritura completa en `JsonlFileNotifier`.
  - Endurecer `SqliteTaskStore._connect()` con `timeout=30.0` y `PRAGMA busy_timeout=5000;` en `src/compass_factory/adapters/sqlite_store.py`.
  - Crear suite TDD `tests/test_web_config_and_live_log.py`.

  Prueba Observada:
  ```text
  $ .venv/bin/ruff check src/compass_factory/core/models.py src/compass_factory/ports/live_log.py src/compass_factory/adapters/local_live_log.py src/compass_factory/adapters/config_loader.py src/compass_factory/adapters/runner_common.py src/compass_factory/adapters/notifiers.py src/compass_factory/adapters/sqlite_store.py tests/test_web_config_and_live_log.py && .venv/bin/pytest tests/test_web_config_and_live_log.py
  All checks passed!
  13 passed in 1.29s
  ```

- [x] **T2 — Eventos de Etapa en Orquestador, Discovery Multi-Hilo y Chat Read-Only `/ask` (`CA-3`, `CA-6`, `CA-7`)**
  - Emitir `stage_started` y `stage_completed` en `SddPipelineOrchestrator` (`src/compass_factory/core/orchestrator.py`) y aceptar `live_log_sink: LiveLogSinkPort | None = None`.
  - Añadir `list_discovery_sessions(status=None, limit=50)` en `src/compass_factory/ports/discovery_store.py` y `src/compass_factory/adapters/sqlite_store.py`.
  - Extender `DiscoveryService` (`src/compass_factory/core/discovery.py`) con `list_sessions`, `allow_multiple_active: bool = False`, `reply_session_by_id`, overrides en `confirm_session`, emisión de `discovery_turn_started`/`discovery_turn_completed`, y `ask_task_question` (`read_only=True` con rechazo `InvalidStateTransitionError` si `task.status == RUNNING`).
  - Crear suite TDD `tests/test_discovery_multithread_and_task_ask.py`.

  Prueba Observada:
  ```text
  $ .venv/bin/ruff check src/compass_factory/core/models.py src/compass_factory/core/orchestrator.py src/compass_factory/core/discovery.py src/compass_factory/ports/discovery_store.py src/compass_factory/adapters/sqlite_store.py src/compass_factory/adapters/runner_common.py src/compass_factory/adapters/docker_runner.py tests/test_discovery_multithread_and_task_ask.py && .venv/bin/pytest tests/test_discovery_multithread_and_task_ask.py tests/test_discovery_service.py tests/test_discovery_store_and_migrations.py tests/test_orchestrator.py tests/test_docker_agent_runner.py
  All checks passed!
  24 passed in 1.23s
  ```

- [x] **T3 — Adaptador ASGI `web_api.py` (Auth *Fail-Closed*, REST, HTTP `Range 206`, Concurrencia, SSE y SPA) + CLI `factory serve` (`CA-1` a `CA-7`)**
  - Implementar `src/compass_factory/adapters/web_api.py` (`create_web_app`, `WebAppContext`, `WebAuthConfigError`):
    - Auth *fail-closed* (cookie firmada HMAC `HttpOnly; SameSite=Strict` + Bearer, `/api/health` público, rechazo de `--insecure-dev` en host no-loopback).
    - Endpoints REST de meta/modelos/métricas, tareas/gobernanza (`/approve`, `/decide`, `/feedback`, `/cancel`, `/diff`, `/ask`), artefactos con lectura por chunks `64 KiB` + HTTP `Range` (`206` / `416`) y Discovery multi-hilo con guard de concurrencia (`409 Conflict` ante turnos simultáneos y lock por repo/worktree).
    - Endpoints SSE no bloqueantes `GET /api/events` y `GET /api/tasks/{task_id}/stream` (`Last-Event-ID`, `X-Accel-Buffering: no`, `is_disconnected()`, tolerancia a líneas parciales/corruptas y cancelación limpia).
    - Servicio opcional de estáticos SPA cuando `static_dir/index.html` existe (sin interceptar `/api/*`).
  - Añadir subcomando *thin client* `factory serve` en `src/compass_factory/cli.py` (import perezoso) y plantilla genérica `docs/Caddyfile.example`.
  - Crear suites TDD `tests/test_web_api_auth_and_rest.py` y `tests/test_web_api_sse_and_cli.py`.

  Prueba Observada:
  ```text
  $ .venv/bin/ruff check src/compass_factory/adapters/web_api.py src/compass_factory/cli.py tests/test_web_api_auth_and_rest.py tests/test_web_api_sse_and_cli.py && .venv/bin/pytest tests/test_web_api_auth_and_rest.py tests/test_web_api_sse_and_cli.py
  All checks passed!
  8 passed, 1 warning in 3.22s
  ```

- [x] **T4 — Verificación Global y Barrera de Calidad (`pytest`, `ruff check`, `compass check`)**
  - Ejecutar la suite completa `.venv/bin/pytest`, `.venv/bin/ruff check src tests` y `compass check`, confirmando `0` errores y cero regresiones en Specs 01–13.

  Prueba Observada:
  ```text
  $ .venv/bin/pytest
  354 passed, 1 warning in 27.87s
  $ .venv/bin/ruff check src tests && compass check
  All checks passed!
  === COMPASS_CHECK_PASSED ===
  - Tareas con Prueba Observada auditadas: 46 completadas validas
  ```

- [x] **T5 — Correcciones de Auditoría Neon (Concurrencia SSE, Seguridad Auth, TOCTOU `/ask` y Casos Límite)**
  - **`MAJOR-1` (Event loop & O(N²) SSE)**: Offload de `ctx.store.get_task`, `_read_complete_jsonl_events` y lecturas de `live_logs` mediante `await asyncio.to_thread(...)`; lectura incremental por `byte_offset` en `JsonlLiveLogSink` / SSE (evitando re-escaneo O(N²)); manejo de truncado/rotación (`st_size < byte_offset`) y `FileNotFoundError`/`OSError`.
  - **`MAJOR-2` (DoS memoria en `/api/auth/logout`)**: Verificar firma HMAC y expiración antes de revocar en `_SessionCookieSigner.revoke`, almacenar `nonce -> exp` y podar entradas expiradas (`exp <= now`).
  - **`MAJOR-3` (Fail-closed en `/api/*` y preservación de `405`)**: Exigir autenticación en middleware/dependencia para cualquier `/api` o `/api/*` (salvo `/api/health`, `/api/auth/login`, `/api/auth/logout`) devolviendo `401` sin credenciales y preservando `405 Method Not Allowed` en métodos no permitidos sobre rutas existentes.
  - **`MAJOR-4` (Carrera TOCTOU worktree en `/ask`)**: Rechazar `ask_task_question` cuando `task.status in {TaskStatus.RUNNING, TaskStatus.QUEUED}` (`409 Conflict`), coordinar `task_id` con `_InFlightGuard` entre `/ask` y mutaciones de gobernanza (`/approve`, `/decide`, `/feedback`, `/cancel`), y re-verificar estado fresco antes de `restore_snapshot` para no revertir nunca un worktree reclamado externamente.
  - **`MINOR-1..4` y `NIT`s**: Usar `isascii() and isdigit()` + rechazo de `"\x00"` en `Range`/`Last-Event-ID`/`serve_spa`; validar completamente `PATCH /api/settings/models` antes de escribir en SQLite y rechazar `title`/`model` solo espacios; en `execute_subprocess`, usar `errors="replace"` y join sin truncado en salida normal; mapear `UnknownRoleError`/`UnknownRunnerError` a `400`, unificar cursor `Last-Event-ID` en `stream_task_events`, comprobar `is_disconnected()` durante replay inicial, sanitizar `\r\n` en `_format_sse` y deduplicar `JsonlLiveLogSink` en `cli.py` / `_serialize_task` en `web_api.py`.
  - Añadir tests TDD de regresión cubriendo todos los `[MAJOR]` y `[MINOR]` y verificar `.venv/bin/pytest`, `.venv/bin/ruff check src tests` y `compass check`.

  Prueba Observada:
  ```text
  $ .venv/bin/pytest
  357 passed, 1 warning in 30.56s
  $ .venv/bin/ruff check src tests && compass check
  All checks passed!
  === COMPASS_CHECK_PASSED ===
  - Tareas con Prueba Observada auditadas: 47 completadas validas
  ```
