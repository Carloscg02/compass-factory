# Plan Técnico: Spec 12 (`12-extra-runners-and-issue-triggers`)

> **Spec de referencia**: [`specs/12-extra-runners-and-issue-triggers/spec.md`](spec.md)

---

## 1. Architecture Alignment

Alineación estricta con [`docs/brain/architecture.md`](../../docs/brain/architecture.md):

- **Regla 1 y 2 (Layout `src/` y Tipado Explícito)**: todos los nuevos módulos viven bajo `src/compass_factory/{core,ports,adapters}/` con anotaciones de tipo estrictas en firmas y protocolos públicos.
- **Regla 3 (TDD en Seams)**: tests en `tests/` usando scripts ejecutables reales en `tmp_path` para `ClaudeCliRunner`, `CodexCliRunner` y `GhIssueTracker`, bases SQLite reales en disco para migración y deduplicación, y `FakeIssueTracker` en memoria para `IssueTriggerService`, `FactoryWorker` y CLI — cero llamadas de red reales.
- **Regla 4 (Zero Personal Hardcoding)**: ningún nombre de repositorio real, ruta personal, token ni etiqueta fija en `core/`; todos los parámetros (`trigger_label`, `queued_label`, `roles`, `model_catalog`, `binary`) entran por `factory.yaml`, configuración o flags CLI.
- **Regla 5 y 7 (Routing Agnóstico y Extensibilidad Abierta)**: `ClaudeCliRunner` y `CodexCliRunner` implementan `CliAgentRunnerProtocol` y se enchufan en `RunnerRegistry` (y `DockerAgentRunner`) sin añadir condicionales por proveedor en `core/`. El seguimiento de issues entra mediante el puerto genérico `IssueTrackerPort`.
- **Regla 6 (Thin Client CLI)**: `cli.py` solo parsea flags de `factory issues sync` y `factory worker --poll-issues`, delega en `IssueTriggerService` / `FactoryWorker` y formatea salidas Rich/JSON.

---

## 2. ADR Gate

Consulta realizada a [`docs/brain/decisions/index.md`](../../docs/brain/decisions/index.md):

- **ADR-0001 (Arquitectura Hexagonal)**: Cumplido. `IssueTrackerPort` vive en `ports/`, `GhIssueTracker`, `ClaudeCliRunner` y `CodexCliRunner` viven en `adapters/`, y `IssueTriggerService` vive en `core/` sin dependencias de I/O.
- **ADR-0002 (Contrato `compass-harness`, FSM, `AgentRunner` y Persistencia Dual)**: Cumplido y directamente alineado. ADR-0002 §2.3 prevé explícitamente enchufar `claude -p` y `codex` como adaptadores nuevos tras `AgentRunner` sin tocar `core/`, y no se alteran los 7 estados del Nivel 1 de la FSM ni el contrato con `compass-harness`. No introduce dependencias externas nuevas (solo stdlib). **No requiere nuevo ADR (`SPEC_DECISION: PROCEED`)**.

## 3. UI / Frontend Gate

- Esta Spec 12 **no** crea ni modifica interfaz visual web (HTML/CSS/React/Vue/Svelte). No aplica el UI Gate.

---

## 4. Diseño Detallado por Componente

### 4.1 Detección Común de Errores JSON y Runners Extra (`adapters/runner_common.py`, `claude_runner.py`, `codex_runner.py`, `runner_factory.py`)
- **`adapters/runner_common.py`**:
  - Extender `_extract_explicit_json_error(stdout)` para reconocer también sobres de error de Claude (`bool(obj.get("is_error"))`) y Codex (`obj.get("type") == "turn.failed"`), permitiendo que `detect_cooldown` detecte señales `429`/rate-limit incluso cuando el CLI finaliza con `exit_code == 0`.
- **`adapters/claude_runner.py`**:
  - `_parse_claude_stdout(stdout: str) -> ParsedCliPayload`:
    - Parsea JSON objeto único (con tolerancia a JSON/texto plano no estructurado).
    - `output`: busca en `("result", "response", "text", "output", "content")`.
    - `usage`: `input_tokens`, `output_tokens`, `cached_tokens` desde `cache_read_input_tokens` -> `cache_read_tokens` -> `cached_tokens`.
    - `cost_usd`: `total_cost_usd` -> `cost_usd` -> `usage.cost_usd`.
    - `is_error`: `bool(payload.get("is_error"))` o `str(payload.get("subtype", "")).lower().startswith("error")` o `str(payload.get("status", "")).upper() == "ERROR"` o `bool(payload.get("error"))`.
  - `ClaudeCliRunner`:
    - `name = "claude"`, `__init__(binary="claude", default_cooldown_sec=DEFAULT_COOLDOWN_SEC)`.
    - `build_command(request)`: `[self._binary, "-p", request.prompt, "--output-format", "json"]` + `["--model", model]` (si `model` no es vacío ni `"default"`) + (`["--permission-mode", "plan"]` si `request.read_only` si no `["--dangerously-skip-permissions"]`).
    - `parse_stdout(stdout)` y `run(request)` delegando en `run_cli_command`.
- **`adapters/codex_runner.py`**:
  - `_parse_codex_ndjson(stdout: str) -> ParsedCliPayload`:
    - Itera líneas JSON (`{...}`).
    - Texto: acumula mensajes desde `item.completed` cuando `item.type in {"agent_message", "message"}` (extrayendo `item["text"]` o bloque `content[*].text`), y fallback `type == "message"`.
    - Métricas: en `turn.completed` lee `usage.input_tokens`, `usage.output_tokens`, `usage.cached_input_tokens` (fallback `cached_tokens`), `cost_usd` (en evento o en `usage`); también soporta `usage` en otros eventos sin doble conteo.
    - Errores: `type == "error"`, `type == "turn.failed"`, o `event.get("error")` truthy extrayendo mensaje legible (`dict.message` o `str`).
    - Fallback si no hubo eventos JSON: devuelve `stdout.strip()`.
  - `CodexCliRunner`:
    - `name = "codex"`, `__init__(binary="codex", default_cooldown_sec=DEFAULT_COOLDOWN_SEC)`.
    - `build_command(request)`: `[self._binary, "exec", "--json", "-C", str(request.workspace_dir), "--sandbox", "read-only" if request.read_only else "workspace-write"]` + `["-m", model]` (si `model` no es vacío ni `"default"`) + `[request.prompt]`.
    - `parse_stdout(stdout)` y `run(request)` delegando en `run_cli_command`.
- **`adapters/runner_factory.py`**:
  - Extender `build_default_runner_registry` con `claude_binary: str = "claude"` y `codex_binary: str = "codex"`, registrando `[AgyCliRunner, ClaudeCliRunner, CodexCliRunner, OpenCodeCliRunner]` y envolviendo todos en `DockerAgentRunner` si `docker_config.enabled`.
  - Actualizar la aserción existente de lista exacta en `tests/test_opencode_runner.py` de `("agy", "opencode")` a `("agy", "claude", "codex", "opencode")`.

### 4.2 Modelos, Configuración `issues:` y Persistencia SQLite (`core/models.py`, `adapters/config_loader.py`, `ports/task_store.py`, `adapters/sqlite_store.py`, `core/orchestrator.py`)
- **`core/models.py`**:
  - Añadir `IssueTriggerConfig`, `GitHubIssue`, `IssueSyncItem`, `IssueSyncReport`.
  - Añadir `issues: IssueTriggerConfig = field(default_factory=IssueTriggerConfig)` en `FactoryConfig`.
  - Añadir `source_issue_number: int | None = None` y `source_issue_url: str | None = None` en `TaskRecord`.
  - Añadir `issues_enqueued: int = 0` en `WorkerRunSummary`.
- **`adapters/config_loader.py`**:
  - Añadir `_parse_issues(prev: IssueTriggerConfig, raw: Any) -> IssueTriggerConfig` y `_validate_issues_config`:
    - Validar `trigger_label` y `queued_label` (strings no vacíos, sin prefijo `-`).
    - Validar `limit` (`_parse_strict_int`, `>= 1`).
    - Validar `workflow` opcional con `validate_workflow_name`.
  - Integrar en `_apply_yaml_layer` y `load_factory_config`.
- **`ports/task_store.py` y `adapters/sqlite_store.py`**:
  - Definir `DuplicateIssueTaskError(ValueError)` en `adapters/sqlite_store.py` (o `core/fsm.py` para que `core/issue_triggers.py` pueda importarla sin acoplar `core/` a `adapters/` — **regla hexagonal**: definir `DuplicateIssueTaskError` en `core/fsm.py` o `ports/task_store.py` para que `core/` nunca importe de `adapters/`!).
  - En `_SCHEMA_SQL`: añadir `source_issue_number INTEGER` y `source_issue_url TEXT` en `tasks`.
  - En `initialize()`: migración idempotente vía `PRAGMA table_info(tasks)` añadiendo `source_issue_number` y `source_issue_url` si faltan, más:
    ```sql
    CREATE UNIQUE INDEX IF NOT EXISTS idx_tasks_repo_source_issue
    ON tasks (repo_path, source_issue_number)
    WHERE source_issue_number IS NOT NULL;
    ```
  - Extender `create_task(..., source_issue_number: int | None = None, source_issue_url: str | None = None)`: validar `source_issue_number > 0` si no es `None`; capturar `sqlite3.IntegrityError` por duplicado de `(repo_path, source_issue_number)` y elevar `DuplicateIssueTaskError`.
  - Añadir `get_task_by_source_issue(self, repo_path: str, issue_number: int) -> TaskRecord | None` a `TaskStorePort` y `SqliteTaskStore`.
  - En `SddPipelineOrchestrator.enqueue_task(...)`: aceptar `source_issue_number: int | None = None` y `source_issue_url: str | None = None` y propagarlos a `self._store.create_task(...)`.

### 4.3 Puerto `IssueTrackerPort`, Adaptador `GhIssueTracker` y Servicio `IssueTriggerService`
- **`ports/issue_tracker.py`**:
  - `IssueTrackerError(RuntimeError)`
  - `IssueTrackerPort(Protocol)` (`@runtime_checkable`) con `list_open_issues`, `update_labels`, `add_comment`.
- **`adapters/gh_issue_tracker.py`**:
  - `GhIssueTracker(gh_binary: str = "gh", timeout_sec: int = 60)` usando únicamente `subprocess.run` y `json.loads` (stdlib).
  - Validación defensiva de `label` (no vacío, no empieza por `-`), `issue_number > 0` y `limit >= 1`.
  - `list_open_issues`: ejecuta `gh issue list --state open --label <label> --limit <limit> --json number,title,body,url,labels,state,author` en `cwd=repo_path`, normaliza etiquetas/autor y ordena por `number` ascendente.
  - `update_labels`: ejecuta `gh issue edit <number> [--add-label ...] [--remove-label ...]`.
  - `add_comment`: ejecuta `gh issue comment <number> --body <body>`.
- **`core/issue_triggers.py`** (dominio puro, cero I/O):
  - `build_issue_task_id(repo_path: Path, issue_number: int) -> str`: `f"issue-{issue_number}-{sha256(resolved_repo)[:6]}"` (determinista, seguro para ramas `factory/<task-id>`, sin colisiones multi-repo en la misma BD).
  - `build_issue_task_title(issue: GitHubIssue) -> str`: `f"Issue #{issue.number}: {issue.title.strip()}"`.
  - `build_issue_context_brief(issue: GitHubIssue) -> str`: bloque Markdown compacto con Issue #, URL, autor, etiquetas y cuerpo completo.
  - `IssueTriggerService(tracker, store, orchestrator)`:
    - `sync_repo(repo_path: Path, config: FactoryConfig, *, dry_run: bool = False) -> IssueSyncReport`:
      1. Lista issues abiertas con `config.issues.trigger_label` y `limit=config.issues.limit`.
      2. Deduplica por SQLite (`store.get_task_by_source_issue(repo_key, issue.number)`) -> `skipped_duplicate`.
      3. Si ya porta `queued_label` (case-insensitive) -> `skipped_already_queued`.
      4. Si `dry_run=True` -> `would_enqueue` sin efectos secundarios.
      5. Encola vía `orchestrator.enqueue_task(...)` (manejando `DuplicateIssueTaskError` como `skipped_duplicate`), añade `queued_label` (y retira `trigger_label` si `remove_trigger_label=True`) vía `tracker.update_labels`, y comenta vía `tracker.add_comment` si `comment_on_enqueue=True`. Si falla la mutación en GitHub tras encolar en SQLite, registra el aviso/error por item sin abortar el resto del lote ni perder la deduplicación.

### 4.4 Integración en `FactoryWorker` y CLI *Thin Client* (`core/worker.py`, `cli.py`)
- **`core/worker.py`**:
  - Añadir a `FactoryWorker.__init__`: `issue_trigger_service: IssueTriggerService | None = None`, `issue_poll_repos: Sequence[Path] = ()`.
  - Añadir a `FactoryWorker.run_loop`: `poll_issues: bool = False`.
  - En cada ciclo, si `poll_issues` y `self._issue_trigger_service is not None`, invocar `sync_repo` sobre las rutas deduplicadas de `self._issue_poll_repos` (capturando `IssueTrackerError` para mantener resiliencia del daemon) y sumar `report.enqueued` en `WorkerRunSummary.issues_enqueued`.
- **`cli.py`**:
  - Subgrupo Typer `issues_app` montado en `app.add_typer(issues_app, name="issues")` con comando `@issues_app.command("sync")`:
    - Opciones: `--repo` (`Path = Path(".")`), `--global-config`, `--db`, `--dry-run`, `--json`.
    - Delegación directa a `IssueTriggerService(tracker=GhIssueTracker(), store=store, orchestrator=orchestrator).sync_repo(...)` + renderizado Rich o JSON.
  - En `worker_command`: añadir `--poll-issues` (`bool = False`), inyectar `IssueTriggerService` + `[repo]` en `FactoryWorker`, pasar `poll_issues=poll_issues` a `run_loop` y mostrar `issues_enqueued` en `_render_worker_summary`.
  - En `_render_config_tables`: mostrar filas `issues.*`.
  - En `_render_task_detail`: mostrar `source_issue_number` / `source_issue_url` cuando existan.

---

## 5. Seams bajo Prueba (`tests/`)

1. **`tests/test_claude_and_codex_runners.py`**:
   - Tests reales con scripts Python ejecutables en `tmp_path` para `ClaudeCliRunner` y `CodexCliRunner`: flags escritura vs solo lectura, omisión de `--model`/`-m` en `"default"`, parsing de texto/tokens/cached/coste, `is_error`/`turn.failed`, detección `COOLDOWN` (`429` con exit code 0 y != 0), `TIMEOUT` y binario ausente (`127`).
   - Compatibilidad de ambos runners dentro de `DockerAgentRunner` (comando `docker run` con `:ro`/`:rw`, traducción de `workspace_dir` a `/workspace` y `parse_stdout`) y registro en `build_default_runner_registry`.
2. **`tests/test_extra_runners_config_and_models.py`**:
   - Integración con `CascadeConfigLoader` (roles, presets, `model_catalog` para `claude` y `codex`), CLI `factory models` (`--json`, `--set` con `claude` y `codex`, rechazo de runner desconocido) y `TelegramBotService` (`/models`, `/models set ... claude ...`, `/models set ... codex ...`).
   - Actualización de `tests/test_runner_registry.py` y `tests/test_opencode_runner.py` para `("agy", "claude", "codex", "opencode")`.
3. **`tests/test_gh_issue_tracker_and_config.py`**:
   - Tests reales con script ejecutable `gh` stub en `tmp_path` para `GhIssueTracker`: `list_open_issues` (flags exactos, orden ascendente, parseo labels/author, validación anti-flag-injection), `update_labels` (`--add-label`/`--remove-label`), `add_comment` (`--body`), manejo de errores y JSON malformado.
   - Tests de `CascadeConfigLoader` para la sección `issues:` (defaults, overrides en cascada, validaciones de error).
4. **`tests/test_issue_triggers_and_worker.py`**:
   - Migración idempotente SQLite pre-Spec-12 añadiendo `source_issue_number`/`source_issue_url` + índice único parcial; verificación de `get_task_by_source_issue`, rechazo `DuplicateIssueTaskError` en mismo repo y coexistencia del mismo número en repos distintos.
   - Tests de `IssueTriggerService` con SQLite real y `FakeIssueTracker`: encolado 1:1, transición `factory-queued`, `remove_trigger_label`, comentario opcional, idempotencia total en re-syncs incluso si se quita `factory-queued`, `dry_run=True`, y manejo de errores parciales del tracker.
   - Tests de CLI `factory issues sync [--repo] [--global-config] [--db] [--dry-run] [--json]` y `FactoryWorker` / `factory worker --poll-issues` (encolado + ejecución en ciclo único y tolerancia a `IssueTrackerError`).
