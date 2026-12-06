# Módulo Vertical: `extra-runners-and-issue-triggers` (`Spec 12`)

> **Spec de referencia**: [`specs/12-extra-runners-and-issue-triggers/spec.md`](../../../specs/12-extra-runners-and-issue-triggers/spec.md)  
> **Estado**: Implementado y verificado (`302 passed` totales, `ruff check` y `compass check` en verde).

---

## 1. Capacidad Funcional
Expansión de proveedores CLI headless y entrada autónoma desde GitHub Issues respetando estrictamente la arquitectura hexagonal (Reglas 1–7, *Zero Personal Hardcoding*, *Thin Client CLI*):

1. **Adaptadores CLI Extra (`ClaudeCliRunner` y `CodexCliRunner`)**:
   - [`ClaudeCliRunner`](../../../src/compass_factory/adapters/claude_runner.py): envuelve `claude -p <prompt> --output-format json`, aplica `--permission-mode plan` en `read_only=True` frente a `--dangerously-skip-permissions` en escritura, omite `--model` cuando es `"default"`, y parsea texto, `input_tokens`/`output_tokens`/`cache_read_input_tokens`, `total_cost_usd`, sobres de error (`is_error`, `subtype="error*"`) y señales de `COOLDOWN` (`429`/rate-limit).
   - [`CodexCliRunner`](../../../src/compass_factory/adapters/codex_runner.py): envuelve `codex exec --json -C <workspace_dir>`, aplica `--sandbox read-only` o `--sandbox workspace-write`, omite `-m` en `"default"`, y parsea NDJSON (`item.completed`, `turn.completed`, `turn.failed`, `error`, `usage.cached_input_tokens`, `cost_usd` y `COOLDOWN`).
   - Registro unificado en [`build_default_runner_registry`](../../../src/compass_factory/adapters/runner_factory.py) (`"agy"`, `"claude"`, `"codex"`, `"opencode"`) con compatibilidad completa para `DockerAgentRunner`, `CascadeConfigLoader` (`roles`, `presets`, `model_catalog`), CLI `factory models` y Telegram `/models`.
2. **Triggers desde GitHub Issues (`IssueTrackerPort`, `GhIssueTracker`, `IssueTriggerService`, SQLite dedup, CLI y Worker)**:
   - Puerto [`IssueTrackerPort`](../../../src/compass_factory/ports/issue_tracker.py) + adaptador stdlib [`GhIssueTracker`](../../../src/compass_factory/adapters/gh_issue_tracker.py) (`gh issue list`, `gh issue edit`, `gh issue comment`) con validación anti-flag-injection y errores tipados `IssueTrackerError`.
   - Configuración declarativa `issues:` (`IssueTriggerConfig` en `CascadeConfigLoader`) con `trigger_label="send-to-factory"` y `queued_label="factory-queued"` por defecto.
   - Deduplicación estricta e idempotente en [`SqliteTaskStore`](../../../src/compass_factory/adapters/sqlite_store.py): migración automática que añade `source_issue_number`/`source_issue_url` y el índice único parcial `idx_tasks_repo_source_issue` en `(repo_path, source_issue_number)`, más `get_task_by_source_issue` y `DuplicateIssueTaskError`.
   - Servicio de dominio puro [`IssueTriggerService`](../../../src/compass_factory/core/issue_triggers.py) (cero I/O): encola exactamente 1 tarea por issue elegible con `context_brief` estructurado, añade `factory-queued`, retira opcionalmente `trigger_label`, comenta el `task_id` y soporta `dry_run=True`.
   - Superficies: CLI *thin client* `factory issues sync [--repo] [--global-config] [--db] [--dry-run] [--json]` y polling opcional resiliente en `FactoryWorker` / `factory worker --poll-issues`.

---

## 2. Corte Vertical (Dominio → Puertos → Adaptadores → CLI)

1. **Dominio puro (`src/compass_factory/core/`)**:
   - [`models.py`](../../../src/compass_factory/core/models.py): `IssueTriggerConfig`, `GitHubIssue`, `IssueSyncItem`, `IssueSyncReport`, `TaskRecord.source_issue_number`/`source_issue_url`, `FactoryConfig.issues`, `WorkerRunSummary.issues_enqueued`.
   - [`fsm.py`](../../../src/compass_factory/core/fsm.py): `DuplicateIssueTaskError`.
   - [`issue_triggers.py`](../../../src/compass_factory/core/issue_triggers.py): `IssueTriggerService`, `build_issue_task_id`, `build_issue_task_title`, `build_issue_context_brief`.
   - [`orchestrator.py`](../../../src/compass_factory/core/orchestrator.py) y [`worker.py`](../../../src/compass_factory/core/worker.py): propagación de issue origen en `enqueue_task` y polling opcional con tolerancia a `IssueTrackerError`.
2. **Puertos (`src/compass_factory/ports/`)**:
   - [`issue_tracker.py`](../../../src/compass_factory/ports/issue_tracker.py): `IssueTrackerPort`, `IssueTrackerError`.
   - [`task_store.py`](../../../src/compass_factory/ports/task_store.py): `get_task_by_source_issue` y parámetros `source_issue_number`/`source_issue_url` en `create_task`.
3. **Adaptadores y CLI (`src/compass_factory/`)**:
   - [`runner_common.py`](../../../src/compass_factory/adapters/runner_common.py), [`claude_runner.py`](../../../src/compass_factory/adapters/claude_runner.py), [`codex_runner.py`](../../../src/compass_factory/adapters/codex_runner.py), [`runner_factory.py`](../../../src/compass_factory/adapters/runner_factory.py).
   - [`gh_issue_tracker.py`](../../../src/compass_factory/adapters/gh_issue_tracker.py), [`config_loader.py`](../../../src/compass_factory/adapters/config_loader.py), [`sqlite_store.py`](../../../src/compass_factory/adapters/sqlite_store.py), [`cli.py`](../../../src/compass_factory/cli.py).

---

## 3. Suite de Pruebas (`tests/`)
- `tests/test_claude_and_codex_runners.py` (5 casos): `ClaudeCliRunner`, `CodexCliRunner` (stubs ejecutables en `tmp_path`, permisos/sandbox, JSON/NDJSON, tokens, coste, errores, cooldown, timeout, binario ausente) y registro con `DockerAgentRunner`.
- `tests/test_extra_runners_config_and_models.py` (2 casos): `CascadeConfigLoader`, CLI `factory models` y Telegram `/models` con `claude` y `codex`.
- `tests/test_gh_issue_tracker_and_config.py` (3 casos): `GhIssueTracker` con stub `gh` ejecutable (`list`, `edit`, `comment`, validaciones y errores) y configuración `issues:` en cascada.
- `tests/test_issue_triggers_and_worker.py` (6 casos): migración SQLite idempotente y deduplicación por repo, `IssueTriggerService` (idempotencia, carrera concurrente, `dry_run`, errores parciales), `FactoryWorker` (`poll_issues=True` + resiliencia) y CLI `factory issues sync` / `factory worker --poll-issues`.
