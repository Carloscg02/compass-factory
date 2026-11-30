# Lista de Tareas TDD: `06-prespec-discovery-session`

> Todas las tareas siguen estrictamente el ciclo `RED -> GREEN -> REFACTOR` y requieren bloque `Prueba Observada:` con salida real de consola al marcarse `[x]`.

---

- [x] **Tarea 1 — Modelos Discovery, migración retrocompatible de `tasks` y `DiscoveryStorePort` en `SqliteTaskStore` (Seam 1)**
  - **Objetivo**: Añadir `DiscoveryStatus`, `DiscoveryTurn`, `DiscoverySessionRecord` y los campos opcionales `context_brief: str | None = None` y `pause_after_spec: bool = False` en `TaskRecord` (`core/models.py`); definir `ports/discovery_store.py` (`DiscoveryStorePort`) y ampliar `ports/task_store.py` (`create_task`); implementar migración idempotente vía `PRAGMA table_info(tasks)`, persistencia transaccional de `discovery_sessions` y `prune_discovery_sessions(older_than_days=30)` en `adapters/sqlite_store.py`.
  - **Tests TDD (`RED -> GREEN`)**: Crear `tests/test_discovery_store_and_migrations.py` cubriendo CA-1 sobre SQLite real en `tmp_path` (incluyendo migración desde DB previa de Spec 05 y poda > 30 días preservando sesiones recientes y `ACTIVE`).
  - **Verificación**: `.venv/bin/pytest tests/test_discovery_store_and_migrations.py` + `.venv/bin/pytest` + `.venv/bin/ruff check`.
  - **Prueba Observada**:
    ```text
    $ .venv/bin/pytest tests/test_discovery_store_and_migrations.py && .venv/bin/ruff check src tests
    ============================= test session starts ==============================
    platform linux -- Python 3.14.4, pytest-9.2.0, pluggy-1.7.0
    rootdir: .
    configfile: pyproject.toml
    collecting ...
    collected 4 items

    tests/test_discovery_store_and_migrations.py ....                        [100%]

    ============================== 4 passed in 0.14s ===============================
    All checks passed!
    ```

- [x] **Tarea 2 — Inyección de `context_brief` y `pause_after_spec` por tarea en `SddPipelineOrchestrator` (Seam 2)**
  - **Objetivo**: Ampliar `SddPipelineOrchestrator.enqueue_task` con `context_brief` y `pause_after_spec`, inyectar `context_brief` en `build_stage_prompt` para las etapas `spec` y `build`, y hacer que `_execute_stage_loop` pause en `AWAITING_APPROVAL` tras `spec` cuando `task.pause_after_spec=True` aunque `spec.require_approval=False`.
  - **Tests TDD (`RED -> GREEN`)**: Crear `tests/test_orchestrator_context_and_pause.py` cubriendo CA-2 con `SqliteTaskStore` y `GitWorktreeManager` reales en `tmp_path`.
  - **Verificación**: `.venv/bin/pytest tests/test_orchestrator_context_and_pause.py` + `.venv/bin/pytest` + `.venv/bin/ruff check`.
  - **Prueba Observada**:
    ```text
    $ .venv/bin/pytest tests/test_orchestrator_context_and_pause.py && .venv/bin/ruff check src tests
    ============================= test session starts ==============================
    platform linux -- Python 3.14.4, pytest-9.2.0, pluggy-1.7.0
    rootdir: .
    configfile: pyproject.toml
    collecting ...
    collected 2 items

    tests/test_orchestrator_context_and_pause.py ..                          [100%]

    ============================== 2 passed in 0.83s ===============================
    All checks passed!
    ```

- [x] **Tarea 3 — Motor de dominio `DiscoveryService` `read_only=True` y fallback `discovery -> spec_writer` (Seam 3)**
  - **Objetivo**: Implementar `src/compass_factory/core/discovery.py` (`DiscoveryService`, `build_discovery_prompt`, `parse_discovery_response`) con resolución de rol `discovery` -> `spec_writer`, ejecución siempre `read_only=True` con restauración de snapshot si está disponible, control de sesión única `ACTIVE` por `chat_id`, poda automática (`retention_days=30`) al iniciar sesión, chequeo de `docs/brain/decisions/index.md`/`architecture.md` en el prompt, extracción de brief estructurado con fallback determinista, resiliencia ante `COOLDOWN`/`ERROR`/`TIMEOUT` y `confirm_session`/`discard_session`.
  - **Tests TDD (`RED -> GREEN`)**: Crear `tests/test_discovery_service.py` cubriendo CA-3 con `SqliteTaskStore` y repo Git real en `tmp_path` (incluyendo poda automática en `start_session` e instrucciones ADR en el prompt).
  - **Verificación**: `.venv/bin/pytest tests/test_discovery_service.py` + `.venv/bin/pytest` + `.venv/bin/ruff check`.
  - **Prueba Observada**:
    ```text
    $ .venv/bin/pytest tests/test_discovery_service.py && .venv/bin/ruff check src tests
    ============================= test session starts ==============================
    platform linux -- Python 3.14.4, pytest-9.2.0, pluggy-1.7.0
    rootdir: .
    configfile: pyproject.toml
    collecting ...
    collected 4 items

    tests/test_discovery_service.py ....                                     [100%]

    ============================== 4 passed in 0.38s ===============================
    All checks passed!
    ```

- [x] **Tarea 4 — Integración en `TelegramBotService` y CLI `factory telegram` / `factory status` (Seam 4)**
  - **Objetivo**: Integrar `discovery_service` en `core/telegram_bot.py` (`/new`, `/discover`, `/confirm [--pause-after-spec]`, `/discard`, `/help`, teclado inline `disc_launch`/`disc_launch_pause`/`disc_discard`, validación de propiedad `chat_id` y enrutado texto libre respetando `_pending_feedback` > Discovery) compartiendo la validación anti-*path-traversal* de `/run`; cablear `DiscoveryService` en `factory telegram` y mostrar `pause_after_spec`/`context_brief` en `factory status <task_id>` (`cli.py`).
  - **Tests TDD (`RED -> GREEN`)**: Crear `tests/test_telegram_discovery_and_cli.py` cubriendo CA-4 y CA-5 con `SqliteTaskStore`, `ThreadingHTTPServer` y `CliRunner`.
  - **Verificación**: `.venv/bin/pytest` completo + `.venv/bin/ruff check` + `compass check --path .`.
  - **Prueba Observada**:
    ```text
    $ .venv/bin/pytest tests/test_telegram_discovery_and_cli.py && .venv/bin/pytest -q && .venv/bin/ruff check src tests && compass check --path .
    ============================= test session starts ==============================
    platform linux -- Python 3.14.4, pytest-9.2.0, pluggy-1.7.0
    rootdir: .
    configfile: pyproject.toml
    collecting ...
    collected 3 items

    tests/test_telegram_discovery_and_cli.py ...                             [100%]

    ============================== 3 passed in 1.19s ===============================
    ........................................................................ [ 51%]
    ....................................................................     [100%]
    140 passed in 18.59s
    All checks passed!
    === COMPASS_CHECK_PASSED ===
    Proyecto verificado correctamente en: .
    - Archivos del Cerebro: 5/5 presentes
    - Presupuestos de contexto respetados (AGENTS.md y handoff.md)
    - Aislamiento O(1) de decisiones tecnicas respetado
    - Enlaces simbolicos: 5 activos, 0 rotos
    - Tareas con Prueba Observada auditadas: 24 completadas validas
    ```
