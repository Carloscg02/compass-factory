# Spec 12: Runners Extra (`ClaudeCliRunner`, `CodexCliRunner`) y Triggers por GitHub Issues (`12-extra-runners-and-issue-triggers`)

**Estado**: Especificación lista para implementación TDD  
**Fase**: Fase 3 — Expansión de Proveedores Headless y Entrada Autónoma desde GitHub Issues (quinto bloque de la Fase 3).  
**Base de Diseño**: `docs/PRODUCT_INTENT.md` (Secciones 2.1 y 2.5), `docs/RESEARCH_NOTES.md` (Secciones 3–4), `docs/brain/architecture.md` (Reglas 1–7) y `docs/brain/decisions/0002-factory-architecture-and-pipeline.md`.

---

## 1. Problema y Alcance Funcional

Hasta la Spec 11, `compass-factory` incluye dos adaptadores CLI concretos (`AgyCliRunner` y `OpenCodeCliRunner`) y acepta tareas únicamente mediante CLI (`factory run`) o Telegram (`/run`, `/new`). Para cerrar la Fase 3 manteniendo el contrato agnóstico y open-source de la fábrica, esta Spec 12 añade dos capacidades verticales sobre la arquitectura hexagonal existente sin acoplar `core/` a proveedores ni herramientas externas:

1. **Adaptadores CLI Extra (`ClaudeCliRunner` y `CodexCliRunner`)**:
   - **`ClaudeCliRunner`** (`adapters/claude_runner.py`): envuelve el modo headless `claude -p <prompt> --output-format json`, cumpliendo `CliAgentRunnerProtocol` y `AgentRunnerPort`.
     - Soporta flags de solo lectura (`--permission-mode plan` cuando `read_only=True`) frente a ejecución autónoma en escritura (`--dangerously-skip-permissions` cuando `read_only=False`), y `--model <model>` cuando `model` es distinto de `"default"`.
     - Parsea la salida JSON de Claude Code (`result`, fallback `response`/`text`/`output`/`content`; `usage.input_tokens`, `usage.output_tokens`, `usage.cache_read_input_tokens` / `cache_read_tokens` / `cached_tokens`; `total_cost_usd` / `cost_usd`; detección de errores `is_error`, `subtype="error*"`, `error` y señales de cooldown `429`/rate-limit).
   - **`CodexCliRunner`** (`adapters/codex_runner.py`): envuelve el modo headless `codex exec --json -C <workspace_dir>`, cumpliendo `CliAgentRunnerProtocol` y `AgentRunnerPort`.
     - Soporta flags de sandbox (`--sandbox read-only` cuando `read_only=True`, `--sandbox workspace-write` cuando `read_only=False`), `-m <model>` cuando `model` es distinto de `"default"`, y prompt posicional al final.
     - Parsea la salida NDJSON de Codex (`item.completed` con `agent_message`/`message`, `turn.completed` con `usage.input_tokens`/`output_tokens`/`cached_input_tokens` y `cost_usd`, errores `error` / `turn.failed` y señales de cooldown `429`/rate-limit).
   - **Registro por defecto, Docker y control remoto**:
     - `build_default_runner_registry` registra `"agy"`, `"claude"`, `"codex"` y `"opencode"` con soporte completo para `DockerAgentRunner` cuando `docker.enabled=True`.
     - Compatibilidad completa en `CascadeConfigLoader` (`roles`, `presets`, `model_catalog`), `factory models` y Telegram `/models`.

2. **Triggers desde GitHub Issues (`IssueTrackerPort`, `GhIssueTracker`, `IssueTriggerService`, SQLite dedup, CLI y Worker)**:
   - **Puerto `IssueTrackerPort`** (`ports/issue_tracker.py`) + **Adaptador `GhIssueTracker`** (`adapters/gh_issue_tracker.py`, solo biblioteca estándar `subprocess` + `json`):
     - `list_open_issues` vía `gh issue list --state open --label <label> --limit <limit> --json number,title,body,url,labels,state,author`.
     - `update_labels` vía `gh issue edit <number> --add-label ... [--remove-label ...]`.
     - `add_comment` vía `gh issue comment <number> --body ...`.
   - **Configuración declarativa `issues:` en `factory.yaml`** (`IssueTriggerConfig` en `CascadeConfigLoader`):
     - `enabled` (`false`), `trigger_label` (`"send-to-factory"`), `queued_label` (`"factory-queued"`), `remove_trigger_label` (`false`), `comment_on_enqueue` (`true`), `limit` (`50`), `pause_after_spec` (`false`), `workflow` (`null`).
   - **Deduplicación estricta en SQLite (`SqliteTaskStore`)**:
     - Migración idempotente que añade `source_issue_number INTEGER` y `source_issue_url TEXT` a `tasks` y crea el índice único parcial `idx_tasks_repo_source_issue ON tasks (repo_path, source_issue_number) WHERE source_issue_number IS NOT NULL`.
     - Garantiza a nivel de base de datos que una misma issue de un mismo repositorio **nunca** puede encolarse dos veces (incluso si se re-etiqueta o se reinicia el worker).
   - **Servicio de dominio puro `IssueTriggerService`** (`core/issue_triggers.py`, cero I/O directo):
     - Consulta issues abiertas con `trigger_label`, descarta duplicados existentes en SQLite y aquellas que ya portan `queued_label`.
     - Encola exactamente una tarea por issue vía `SddPipelineOrchestrator.enqueue_task(...)` con `source_issue_number`, `source_issue_url` y `context_brief` estructurado con el contenido de la issue.
     - Transiciona etiquetas añadiendo `queued_label` (y opcionalmente retirando `trigger_label`) y publica comentario de confirmación si `comment_on_enqueue=True`.
     - Soporta modo `dry_run=True` sin escrituras en SQLite ni mutaciones en GitHub.
   - **Superficies CLI *thin client* y Daemon**:
     - `factory issues sync [--repo] [--global-config] [--db] [--dry-run] [--json]`.
     - Integración opcional en `FactoryWorker` (`poll_issues=True`) y CLI `factory worker --poll-issues`.

---

## 2. Fuera de Alcance (Non-Goals)

- Llamadas reales de red o autenticación contra Anthropic, OpenAI o GitHub en tests (toda verificación usa scripts ejecutables *stub* en `tmp_path`, SQLite real y `FakeIssueTracker`).
- Webhooks HTTP entrantes de GitHub (el modelo de Fase 3 es *polling* idempotente vía `gh` CLI sin abrir puertos públicos en la VPS).
- Sincronización bidireccional de comentarios/cierre automático de issues al completar el PR (pospuesto a evolución posterior; aquí se encola, se etiqueta `factory-queued` y se comenta el `task_id` encolado).
- Hardcoding de repositorios, rutas personales o nombres de proyectos privados en `src/` o `tests/` (Regla 4: *Zero Personal Hardcoding*).

---

## 3. Criterios de Aceptación (`CA-1` a `CA-6`)

### `CA-1` — `ClaudeCliRunner` Headless JSON, Permisos, Métricas y Cooldown
- **Dado** `ClaudeCliRunner(binary=<stub>)` cumpliendo `CliAgentRunnerProtocol`:
  - En modo escritura (`read_only=False`), construye `[binary, "-p", prompt, "--output-format", "json", "--model", model, "--dangerously-skip-permissions"]` (omitiendo `--model` si `model == "default"`).
  - En modo solo lectura (`read_only=True`), incluye `--permission-mode plan` y **nunca** `--dangerously-skip-permissions`.
  - Parsea `result` (o `response`/`text`/`output`/`content`), `usage.input_tokens`, `usage.output_tokens`, `usage.cache_read_input_tokens` (fallback `cache_read_tokens`/`cached_tokens`) y `total_cost_usd` (fallback `cost_usd`).
  - Detecta `RunStatus.COOLDOWN` con `retry_after_sec` ante señales `429`/rate-limit tanto con código de salida no cero como con código `0` y sobre JSON `{"is_error": true, ...}`, además de `RunStatus.ERROR`, `RunStatus.TIMEOUT` y binario inexistente (`exit_code=127`).

### `CA-2` — `CodexCliRunner` Headless NDJSON, Sandbox, Métricas y Cooldown
- **Dado** `CodexCliRunner(binary=<stub>)` cumpliendo `CliAgentRunnerProtocol`:
  - Construye `[binary, "exec", "--json", "-C", str(workspace_dir), "--sandbox", <"read-only"|"workspace-write">, ...]` con `-m <model>` solo si `model != "default"`, y el prompt como argumento posicional final.
  - Parsea eventos NDJSON (`item.completed` con `agent_message`/`message`, `turn.completed` con `usage.input_tokens`, `usage.output_tokens`, `usage.cached_input_tokens` y `cost_usd`, y errores `error` / `turn.failed`).
  - Detecta `RunStatus.COOLDOWN` con `retry_after_sec` ante `429`/rate-limit (incluyendo `turn.failed` / `error` con exit code `0` o distinto de `0`), `RunStatus.ERROR`, `RunStatus.TIMEOUT` y binario inexistente.

### `CA-3` — Registro Unificado, `DockerAgentRunner`, `CascadeConfigLoader`, `factory models` y Telegram `/models`
- **Dado** `build_default_runner_registry(...)`:
  - Registra `"agy"`, `"claude"`, `"codex"` y `"opencode"` (`list_runners() == ("agy", "claude", "codex", "opencode")`).
  - Con `docker_config=DockerRunnerConfig(enabled=True)`, envuelve los 4 runners en `DockerAgentRunner` preservando `name`, traduciendo `workspace_dir` a `workdir_container`, montando `:ro` en `read_only=True` y delegando `parse_stdout`.
- **Dado** `factory.yaml` con roles, `presets` y `model_catalog` apuntando a `claude` y `codex`:
  - `CascadeConfigLoader` los carga y valida limpiamente.
  - `factory models` / `factory models --set builder=claude:<modelo> --set auditor=codex:<modelo>` y Telegram `/models` / `/models set ...` listan y aceptan `claude` y `codex` (rechazando runners desconocidos).

### `CA-4` — `IssueTrackerPort`, `GhIssueTracker` y Configuración `issues:`
- **Dado** `GhIssueTracker(gh_binary=<stub>)` usando únicamente biblioteca estándar:
  - `list_open_issues(repo_path, label=..., limit=...)` invoca `gh issue list --state open --label <label> --limit <limit> --json number,title,body,url,labels,state,author` en `cwd=repo_path`, parsea `GitHubIssue` ordenados por `number` ascendente y rechaza etiquetas inválidas (vacías o iniciadas en `-`).
  - `update_labels` invoca `gh issue edit <number> --add-label ... [--remove-label ...]`.
  - `add_comment` invoca `gh issue comment <number> --body ...`.
  - Propaga `IssueTrackerError` ante errores de ejecución, binario ausente o JSON inválido.
- **Dado** un `factory.yaml` con sección `issues:`, `CascadeConfigLoader` resuelve y valida `IssueTriggerConfig` con default `trigger_label="send-to-factory"` y `queued_label="factory-queued"`.

### `CA-5` — Deduplicación Idempotente en SQLite y Servicio de Dominio `IssueTriggerService`
- **Dado** una base de datos SQLite previa a Spec 12 sin `source_issue_number`/`source_issue_url`:
  - `SqliteTaskStore.initialize()` añade ambas columnas y el índice único parcial `idx_tasks_repo_source_issue` de forma idempotente.
  - `get_task_by_source_issue(repo_path, issue_number)` localiza la tarea asociada y el índice único impide insertar un duplicado para el mismo `(repo_path, source_issue_number)` (permitiendo el mismo número de issue en repositorios distintos).
- **Dado** `IssueTriggerService.sync_repo(repo_path, config, dry_run=...)`:
  - Encola exactamente 1 tarea por issue elegible con `source_issue_number`, `source_issue_url` y `context_brief` con el contexto de la issue.
  - Añade la etiqueta `queued_label` (`factory-queued` por defecto), retira `trigger_label` solo si `remove_trigger_label=True`, y comenta el `task_id` si `comment_on_enqueue=True`.
  - En ejecuciones repetidas (incluso si el tracker vuelve a devolver la misma issue sin `factory-queued`), omite la issue como `skipped_duplicate` y nunca crea una segunda tarea ni duplica comentarios.
  - Con `dry_run=True`, reporta `would_enqueue` sin insertar en SQLite ni invocar `update_labels`/`add_comment`.

### `CA-6` — CLI `factory issues sync` y Polling en `FactoryWorker` / `factory worker --poll-issues`
- **Dado** el CLI *thin client*:
  - `factory issues sync [--repo] [--global-config] [--db] [--dry-run] [--json]` delega en `IssueTriggerService` + `GhIssueTracker` y renderiza tabla Rich o JSON válido con `IssueSyncReport`.
- **Dado** `FactoryWorker` y `factory worker --poll-issues`:
  - Con `poll_issues=True`, el worker sincroniza issues antes de reclamar la siguiente tarea en cada ciclo, acumula `issues_enqueued` en `WorkerRunSummary`, ejecuta inmediatamente las tareas recién encoladas y tolera fallos transitorios de `IssueTrackerError` sin abortar el bucle daemon.
  - Con `poll_issues=False` (por defecto), mantiene el comportamiento previo sin llamar al tracker.

---

## 4. Seams Preliminares

1. **Runners CLI y Factory**: `adapters/runner_common.py`, `adapters/claude_runner.py`, `adapters/codex_runner.py`, `adapters/runner_factory.py`.
2. **Puerto y Adaptador GitHub Issues**: `ports/issue_tracker.py`, `adapters/gh_issue_tracker.py`.
3. **Modelos, Config y Persistencia**: `core/models.py`, `adapters/config_loader.py`, `ports/task_store.py`, `adapters/sqlite_store.py`, `core/orchestrator.py` (`enqueue_task`).
4. **Dominio de Triggers y Worker**: `core/issue_triggers.py`, `core/worker.py`.
5. **Superficies de Entrada**: `cli.py` (`factory issues sync`, `factory worker --poll-issues`, `factory config`, `factory status`, `factory models`) y `core/telegram_bot.py` (`/models`).
