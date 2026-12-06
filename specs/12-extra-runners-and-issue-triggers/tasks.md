# Tasks: Spec 12 (`12-extra-runners-and-issue-triggers`)

> Regla SDD: cada tarea `[x]` completada debe seguir el ciclo `RED -> GREEN -> REFACTOR` e incluir su bloque `Prueba Observada:` con salida real de consola.

---

- [x] **T1 — `ClaudeCliRunner`, `CodexCliRunner`, Cooldown JSON y Registro con `DockerAgentRunner` (`CA-1`, `CA-2`, `CA-3`)**
  - Extender `_extract_explicit_json_error` en `src/compass_factory/adapters/runner_common.py` para reconocer sobres de error JSON de Claude (`is_error: true`) y Codex (`type == "turn.failed"`).
  - Implementar `src/compass_factory/adapters/claude_runner.py` (`ClaudeCliRunner`, `claude -p --output-format json`, flags `--permission-mode plan` / `--dangerously-skip-permissions`, parsing de texto, tokens, `cache_read_input_tokens`, `total_cost_usd`, errores y cooldown).
  - Implementar `src/compass_factory/adapters/codex_runner.py` (`CodexCliRunner`, `codex exec --json -C <dir>`, flags `--sandbox read-only` / `--sandbox workspace-write`, parsing NDJSON de `item.completed`/`turn.completed`/`turn.failed`/`error`, tokens, `cached_input_tokens`, `cost_usd` y cooldown).
  - Registrar `"claude"` y `"codex"` en `build_default_runner_registry` (`src/compass_factory/adapters/runner_factory.py`) con compatibilidad completa para `DockerAgentRunner`.
  - Actualizar la aserción de lista de runners en `tests/test_opencode_runner.py`, y crear suite TDD `tests/test_claude_and_codex_runners.py` con scripts ejecutables stub en `tmp_path`.
  - Prueba Observada:
    ```text
    $ pytest tests/test_claude_and_codex_runners.py tests/test_opencode_runner.py tests/test_docker_registry_and_cli.py tests/test_runner_registry.py && ruff check src/compass_factory/adapters/ tests/test_claude_and_codex_runners.py tests/test_opencode_runner.py
    24 passed in 5.00s
    All checks passed!
    ```

- [x] **T2 — Soporte de `claude` y `codex` en `CascadeConfigLoader`, `factory models` y Telegram `/models` (`CA-3`)**
  - Verificar y cubrir mediante tests TDD (`tests/test_extra_runners_config_and_models.py`) la configuración de `claude` y `codex` en `roles`, `presets` y `model_catalog` vía `CascadeConfigLoader`, inspección y overrides con `factory models` (`--set`, `--json`) y control remoto en `TelegramBotService` (`/models`, `/models set`).
  - Prueba Observada:
    ```text
    $ pytest tests/test_extra_runners_config_and_models.py && ruff check tests/test_extra_runners_config_and_models.py
    2 passed in 0.83s
    All checks passed!
    ```

- [x] **T3 — Puerto `IssueTrackerPort`, Adaptador `GhIssueTracker` y Configuración `issues:` (`CA-4`)**
  - Añadir modelos `IssueTriggerConfig`, `GitHubIssue`, `IssueSyncItem`, `IssueSyncReport`, campos `source_issue_number`/`source_issue_url` en `TaskRecord`, `issues` en `FactoryConfig` e `issues_enqueued` en `WorkerRunSummary` dentro de `src/compass_factory/core/models.py`.
  - Crear `src/compass_factory/ports/issue_tracker.py` (`IssueTrackerPort`, `IssueTrackerError`).
  - Implementar `src/compass_factory/adapters/gh_issue_tracker.py` (`GhIssueTracker` usando únicamente stdlib `subprocess`/`json` para `gh issue list`, `gh issue edit` y `gh issue comment`).
  - Añadir parsing y validación de `issues:` en `src/compass_factory/adapters/config_loader.py` y renderizado en `_render_config_tables` (`src/compass_factory/cli.py`).
  - Crear suite TDD `tests/test_gh_issue_tracker_and_config.py` usando script ejecutable `gh` stub en `tmp_path`.
  - Prueba Observada:
    ```text
    $ pytest tests/test_gh_issue_tracker_and_config.py && ruff check src/compass_factory/core/models.py src/compass_factory/ports/issue_tracker.py src/compass_factory/adapters/gh_issue_tracker.py src/compass_factory/adapters/config_loader.py src/compass_factory/cli.py tests/test_gh_issue_tracker_and_config.py
    3 passed in 0.53s
    All checks passed!
    ```

- [x] **T4 — Deduplicación Idempotente en SQLite y Dominio `IssueTriggerService` (`CA-5`)**
  - Definir `DuplicateIssueTaskError` en `src/compass_factory/core/fsm.py`, añadir `get_task_by_source_issue` y parámetros `source_issue_number`/`source_issue_url` en `TaskStorePort` y `SqliteTaskStore` con migración idempotente e índice único parcial `idx_tasks_repo_source_issue`.
  - Propagar `source_issue_number`/`source_issue_url` en `SddPipelineOrchestrator.enqueue_task` (`src/compass_factory/core/orchestrator.py`).
  - Implementar `src/compass_factory/core/issue_triggers.py` (`IssueTriggerService` puro sin I/O, `build_issue_task_id`, `build_issue_task_title`, `build_issue_context_brief`, idempotencia por SQLite + `factory-queued`, comentario opcional y `dry_run`).
  - Añadir tests TDD en `tests/test_issue_triggers_and_worker.py` con SQLite real y `FakeIssueTracker`.
  - Prueba Observada:
    ```text
    $ pytest tests/test_issue_triggers_and_worker.py && ruff check src/compass_factory/core/fsm.py src/compass_factory/ports/task_store.py src/compass_factory/adapters/sqlite_store.py src/compass_factory/core/orchestrator.py src/compass_factory/core/issue_triggers.py tests/test_issue_triggers_and_worker.py
    2 passed in 0.33s
    All checks passed!
    ```

- [x] **T5 — CLI `factory issues sync` y Polling en `FactoryWorker` / `factory worker --poll-issues` (`CA-6`)**
  - Integrar polling opcional de issues (`issue_trigger_service`, `issue_poll_repos`, `poll_issues=False`) con tolerancia a `IssueTrackerError` en `src/compass_factory/core/worker.py`.
  - Exponer `factory issues sync [--repo] [--global-config] [--db] [--dry-run] [--json]`, `--poll-issues` en `factory worker`, y campos de issue origen en `factory status` dentro de `src/compass_factory/cli.py` manteniendo el CLI estrictamente *thin client*.
  - Completar tests de integración CLI y Worker en `tests/test_issue_triggers_and_worker.py`.
  - Prueba Observada:
    ```text
    $ pytest tests/test_issue_triggers_and_worker.py && ruff check src/compass_factory/adapters/sqlite_store.py src/compass_factory/cli.py tests/test_issue_triggers_and_worker.py
    6 passed in 1.85s
    All checks passed!
    ```

- [x] **T6 — Verificación Global y Barrera de Calidad (`pytest`, `ruff check`, `compass check`)**
  - Ejecutar la suite completa `pytest`, `ruff check src tests` y `compass check`, confirmando `0` errores, cero llamadas de red reales y cero regresiones en las Specs 01–11.
  - Prueba Observada:
    ```text
    $ PYTHONPATH=src pytest -q && ruff check src tests && compass check
    302 passed in 39.79s
    All checks passed!
    === COMPASS_CHECK_PASSED ===
    Proyecto verificado correctamente en: /workspace
    - Archivos del Cerebro: 5/5 presentes
    - Presupuestos de contexto respetados (AGENTS.md y handoff.md)
    - Aislamiento O(1) de decisiones tecnicas respetado
    - Enlaces simbolicos: 5 activos, 0 rotos
    - Tareas con Prueba Observada auditadas: 39 completadas validas
    ```
