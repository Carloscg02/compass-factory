# Plan Técnico — Spec 10: Perfiles de Workflow Enchufables y Modelos Remotos (`10-pluggable-workflows-and-remote-models`)

**Spec**: [spec.md](spec.md)  
**Estado**: Implementado y Auditado (APPROVED)  

---

## 1. Alineación Arquitectónica y Puertas de Gobernanza

- **Arquitectura Hexagonal (`docs/brain/architecture.md`)**:
  - `src/compass_factory/ports/workflow_loader.py` *(nuevo)*: protocolo `WorkflowLoaderPort` y excepción `WorkflowLoadError` para que `core/` cargue perfiles sin importar `adapters/`.
  - `src/compass_factory/core/models.py`: extensión retrocompatible de `PipelineStageConfig`, `FactoryConfig` y `TaskRecord`, más dataclasses inmutables `WorkflowProfile`, `ModelPresetConfig` y `WorkflowMetricsSummary`.
  - `src/compass_factory/core/workflows.py` *(nuevo)*: predicados puros de capacidades de etapa, parseo/serialización de `role_overrides`, y función única `resolve_effective_task_config` (reutilizada por orquestador, Telegram y CLI para evitar duplicación).
  - `src/compass_factory/adapters/workflow_loader.py` *(nuevo)*: `FileWorkflowLoader` y helpers `load_workflow_profile` / `list_workflow_profiles` sobre `src/compass_factory/workflows/{sdd,odd}.yaml` y directorios configurables.
  - `src/compass_factory/adapters/config_loader.py`, `sqlite_store.py`, `core/orchestrator.py`, `core/telegram_bot.py`, `cli.py`.
- **ADR Gate (`docs/brain/decisions/index.md`)**:
  - Evaluado frente a `0001-initial-architecture.md` y `0002-factory-architecture-and-pipeline.md`: respeta el pipeline de 2 niveles (`TaskStatus` fijos + `stages` declarativas) y el enrutamiento agnóstico `Role -> Runner + Model`. No introduce dependencias externas ni rompe contratos previos.
- **UI/Frontend Gate**:
  - `N/A` — No toca interfaz web; únicamente salidas Rich/`--json` en CLI y comandos/botones inline en Telegram.
- **Zero Personal Hardcoding (`Regla 4`) & Extensibilidad Abierta (`Regla 7`)**:
  - Ningún nombre de perfil ni catálogo personal queda fijado en `core/`; los workflows `sdd` y `odd` viven como datos YAML externos y cualquier perfil futuro se descubre automáticamente.

---

## 2. Diseño Detallado por Componente

### 2.1. Modelos, Workflows YAML y Loader (`core/models.py`, `core/workflows.py`, `ports/workflow_loader.py`, `adapters/workflow_loader.py`, `adapters/config_loader.py`)

- `PipelineStageConfig` (en `core/models.py`):
  - Campos nuevos con defaults retrocompatibles:
    - `prompt_instructions: str | None = None`
    - `decision_gate: bool = False`
    - `inject_context_brief: bool = False`
    - `audit_verdict: bool | None = None` (`None` infiere `read_only` salvo que `decision_gate=True` y no sea explícito `True`, ver `expects_audit_verdict`).
- Nuevos modelos en `core/models.py`:
  - `ModelPresetConfig(name: str, description: str = "", roles: dict[str, RoleRoutingConfig] = field(default_factory=dict))`
  - `WorkflowProfile(name: str, description: str = "", stages: tuple[PipelineStageConfig, ...] = (), source: str = "builtin")`
  - `WorkflowMetricsSummary(workflow_name: str, total_tasks: int, completed_tasks: int, failed_tasks: int, cancelled_tasks: int, active_tasks: int, success_rate: float, total_cost_usd: float, avg_cost_usd: float, total_input_tokens: int, total_output_tokens: int, total_cached_tokens: int, avg_duration_sec: float, avg_step_runs: float)`
- `FactoryConfig`:
  - Añade `workflow: str = "sdd"`, `workflows_dir: Path | None = None`, `active_preset: str | None = None`, `presets: dict[str, ModelPresetConfig] = field(default_factory=dict)`, `model_catalog: dict[str, tuple[str, ...]] = field(default_factory=dict)`.
- `TaskRecord`:
  - Añade `workflow_name: str = "sdd"`, `model_preset: str | None = None`, `role_overrides_json: str | None = None`.
- `pyproject.toml`: añade `[tool.setuptools.package-data]` `compass_factory = ["workflows/*.yaml"]`.
- `src/compass_factory/workflows/sdd.yaml`, `odd.yaml` y `odd-no-rdd.yaml`:
  - `sdd.yaml`: `name: sdd`, las 6 etapas equivalentes a `DEFAULT_PIPELINE_STAGES` (`spec` con `decision_gate: true`, `inject_context_brief: true`, `prompt_instructions`; `build` con `inject_context_brief: true`, `prompt_instructions`; `check`; `code_audit` con `audit_verdict: true`; `consolidate` con `prompt_instructions`; `risk_gate`).
  - `odd.yaml`: `name: odd`, 5 etapas:
    1. `explore` (`kind: agent`, `role: spec_writer`, `read_only: true`, `decision_gate: true`, `audit_verdict: false`, `inject_context_brief: true`, `handoff_output: true`, `max_retries: 2`).
    2. `implement` (`kind: agent`, `role: builder`, `skills: [tdd]`, `read_only: false`, `inject_context_brief: true`, `max_retries: 3`).
    3. `verify` (`kind: command`, `commands: [test_cmd, lint_cmd]`, `on_failure_goto: implement`, `max_retries: 2`).
    4. `review` (`kind: agent`, `role: auditor`, `read_only: true`, `audit_verdict: true`, `risk_tiered_review: true`, `on_failure_goto: implement`, `on_escalate_goto: explore`, `max_retries: 1`).
    5. `risk_gate` (`kind: gate`, `read_only: true`, `max_retries: 1`).
  - `odd-no-rdd.yaml`: `name: odd-no-rdd`, 4 etapas (`explore -> implement -> verify -> risk_gate`, sin `review`).
- `src/compass_factory/core/workflows.py`:
  - `is_decision_gate_stage(stage: PipelineStageConfig) -> bool`: `stage.decision_gate or (stage.id == "spec" and not stage.read_only)`.
  - `expects_audit_verdict(stage: PipelineStageConfig) -> bool`: si `stage.audit_verdict is not None` retorna `stage.audit_verdict`; si `stage.decision_gate` y `stage.id != "code_audit"` retorna `False`; si no retorna `stage.read_only`.
  - `should_inject_context_brief(stage: PipelineStageConfig) -> bool`: `stage.inject_context_brief or stage.id in {"spec", "build"}`.
  - `resolve_feedback_target_stage(stages, current_stage_id, explicit_target=None) -> str`: si `explicit_target` existe y está habilitado, lo devuelve; si `current_stage` es `is_decision_gate_stage`, permanece en `current_stage_id`; si no, busca la primera etapa `AGENT` habilitada con `read_only=False` y `not is_decision_gate_stage`, con fallback al stage actual.
  - `parse_role_override_spec(raw: str) -> tuple[str, RoleRoutingConfig]`: parsea `role=runner:model` usando `runner, model = value.split(":", 1)` (soportando modelos con `:` como `opencode/deepseek:free`) y rechaza valores vacíos/malformados.
  - `serialize_role_overrides(overrides)` / `deserialize_role_overrides(raw_json)`.
  - `resolve_effective_task_config(...)`: unifica precedencia (`factory.yaml` < `runtime_settings` global < `runtime_settings` repo < `task.model_preset` < `task.role_overrides_json`) y carga perfil de workflow si `workflow_name != base_config.workflow` (o si hay override de workflow).
- `CascadeConfigLoader` en `config_loader.py`:
  - Acumula si hubo `stages:` explícito o `stage_overrides:` en capas YAML; si no hubo `stages:` explícito, resuelve las etapas del `workflow` configurado mediante `FileWorkflowLoader` antes de aplicar `stage_overrides` encima (evitando falsos errores al hacer `stage_overrides` sobre etapas de `odd` como `implement`/`verify`).
  - Valida `workflow` (token seguro sin `/`, `..`, espacios; debe resolver en `FileWorkflowLoader`), `workflows_dir`, `presets`, `active_preset` (debe existir en `presets` si no es `None`), `model_catalog`.

### 2.2. Desacoplamiento de `SddPipelineOrchestrator` (`core/orchestrator.py`)

- `__init__(..., workflow_loader: WorkflowLoaderPort | None = None)`.
- Método público `list_registered_runners() -> tuple[str, ...]` delegando en `self._runner_registry.list_runners()`.
- `build_stage_prompt(stage, task, feedback=None, decision_context=None)`:
  - Si `stage.prompt_instructions`: usa `stage.prompt_instructions` directamente.
  - Si `expects_audit_verdict(stage)` y no `is_decision_gate_stage(stage)`: añade regla `READ-ONLY` + `VERDICT: APPROVED | REQUEST_CHANGES | ESCALATE_SPEC`.
  - Si `stage.read_only` y `is_decision_gate_stage(stage)` (caso `explore` en ODD): añade regla `READ-ONLY` + reglas de `SPEC_DECISION: PROCEED | NEEDS_HUMAN_DECISION` (sin exigir `VERDICT: APPROVED`).
  - Si `is_decision_gate_stage(stage)` y no `stage.read_only` (caso `spec` en SDD): añade instrucciones `spec` (si no hay `prompt_instructions`) + reglas `SPEC_DECISION`.
  - Fallback legacy para `"build"` y `"consolidate"` cuando `prompt_instructions is None`.
  - Inyecta `decision_context` cuando `is_decision_gate_stage(stage)` y `task.context_brief` cuando `should_inject_context_brief(stage)`.
- `_run_agent_stage_with_decision`:
  - `snapshot` si `stage.read_only` (siempre protege cualquier stage `read_only`, incluido `explore`!).
  - `decision_context` cargado si `is_decision_gate_stage(stage)`.
  - `outcome = parse_audit_outcome(result.output) if expects_audit_verdict(stage) else StageOutcome.SUCCESS`.
  - Evalúa `parse_spec_decision(result.output)` si `outcome == StageOutcome.SUCCESS and is_decision_gate_stage(stage)`.
- `_execute_stage_loop`:
  - Pausa en `pending_decision` cuando `is_decision_gate_stage(current_stage) and pending_decision is not None and next_stage is not None`.
  - Pausa en `task.pause_after_spec` cuando `is_decision_gate_stage(current_stage)`.
- `enqueue_task(..., workflow_name=None, model_preset=None, role_overrides=None)` y `run_task`:
  - Resuelven la configuración efectiva vía `resolve_effective_task_config(...)` leyendo `runtime_settings` del `TaskStorePort` y validando que `workflow_name` y `model_preset` existan y que los runners de `role_overrides` estén registrados en `self._runner_registry`!
- `cli._with_spec_checkpoint`: marca `require_approval=True` en toda etapa donde `is_decision_gate_stage(stage)` sea `True`.

### 2.3. Persistencia SQLite y Métricas Comparables (`ports/task_store.py`, `adapters/sqlite_store.py`)

- Tabla `tasks`:
  - Columnas nuevas: `workflow_name TEXT NOT NULL DEFAULT 'sdd'`, `model_preset TEXT`, `role_overrides_json TEXT`.
  - En `initialize()`: `ALTER TABLE` idempotente antes de `CREATE INDEX IF NOT EXISTS idx_tasks_workflow_status ON tasks (workflow_name, status);`.
- Nueva tabla `runtime_settings`:
  - `scope TEXT NOT NULL, key TEXT NOT NULL, value_json TEXT NOT NULL, updated_at TEXT NOT NULL, PRIMARY KEY (scope, key)`.
- Nuevos métodos en `TaskStorePort` y `SqliteTaskStore`:
  - `get_runtime_setting(scope: str, key: str) -> str | None`
  - `set_runtime_setting(scope: str, key: str, value_json: str) -> None`
  - `delete_runtime_setting(scope: str, key: str) -> bool`
  - `list_runtime_settings(scope: str | None = None) -> dict[tuple[str, str], str]`
  - `get_workflow_metrics(repo_path: str | None = None, workflow_name: str | None = None) -> list[WorkflowMetricsSummary]`:
    - Agrega por `workflow_name`: conteos por estado (`COMPLETED`, `FAILED`, `CANCELLED`, activos), `success_rate = completed / (completed + failed)` (0.0 si 0), `total_cost_usd`, `avg_cost_usd`, totales de tokens, y subconsulta/join sobre `step_runs` para calcular `avg_duration_sec` y `avg_step_runs` por tarea.

### 2.4. Telegram Remoto (`core/telegram_bot.py`)

- `TelegramBotService.__init__(..., workflow_loader: WorkflowLoaderPort | None = None)`.
- Nuevos comandos:
  - `/workflows`: lista perfiles desde `workflow_loader.list_workflows(...)` (o mensaje claro si no configurado).
  - `/metrics [workflow]`: consulta `store.get_workflow_metrics(workflow_name=...)` y formatea comparativa compacta móvil.
  - `/models`: muestra runners registrados (`orchestrator.list_registered_runners()`), `model_catalog`, `active_preset` y routing efectivo actual por rol (con fuente: base / preset / override).
  - `/models set <role> <runner> <model>` (y `<role>=<runner>:<model>`): valida runner en `orchestrator.list_registered_runners()` y persiste en `runtime_settings` (`scope="global"` o repo si `--repo` futuro; por defecto `"global"` salvo prefijo `@<alias>` opcional).
  - `/models reset [role]`: limpia un rol o todos los `role_overrides` en `runtime_settings`.
  - `/preset`: muestra presets disponibles, activo actual y teclado inline `preset:<name>` + `preset:__clear__`.
  - `/preset <name>` / `/preset reset`: valida preset en `cfg.presets`, persiste/limpia `active_preset` en `runtime_settings`.
  - Callback `preset:<name>`: actualiza `active_preset` (o borra si `__clear__`), responde callback y envía confirmación.
  - `/run <alias> [--workflow <name>] [--preset <name>] [--model <role=runner:model>] [--depends-on <task_id>] <title>`: extrae flags en bucle único, valida/resuelve configuración y encola con overrides.
  - `/status`, `/logs` y `/help`: reflejan `workflow` / `preset` / `role_overrides` y documentan los nuevos comandos.

### 2.5. CLI *Thin Client* (`src/compass_factory/cli.py`)

- `_build_orchestrator` y `telegram_command` inyectan `FileWorkflowLoader()`.
- `factory workflows [--repo] [--global-config] [--json]`
- `factory metrics [--db] [--repo] [--workflow] [--json]`
- `factory models [--repo] [--global-config] [--db] [--set ROLE=RUNNER:MODEL ...] [--reset] [--json]`
- `factory preset [NAME] [--repo] [--global-config] [--db] [--reset] [--json]`
- `factory run` añade `--workflow`, `--preset`, `--model` (repetible).
- `_render_config_tables` y `_render_task_detail` muestran `workflow`, `active_preset`, `presets` y `role_overrides`.

### 2.6. Alineación ODD + RDD Proporcional al Riesgo (`CA-6`)

- **`core/models.py` & `core/risk_gate.py`**:
  - `RddReviewTier(StrEnum)` (`passive`, `medium`, `high`), `RddReviewPlan(tier, lenses, skip_reviewer, risk_evaluation, reason)`.
  - `PipelineStageConfig` añade `risk_tiered_review: bool = False` y `handoff_output: bool = False`.
  - `CANONICAL_4R_LENSES = ("risk", "resilience", "readability", "reliability")` y `evaluate_rdd_review_plan(...)` evaluando `HIGH_RISK` antes de `_PASSIVE_DOC_EXTENSIONS = {".md", ".txt", ".rst", ".adoc"}` para que rutas protegidas como `AGENTS.md` sean siempre `HIGH` y nunca `PASSIVE`.
- **`adapters/workflow_loader.py` & `adapters/config_loader.py`**:
  - Parseo de `risk_tiered_review` y `handoff_output` en `parse_stage_mapping` y `_apply_stage_overrides`; prioridad `{"sdd": 0, "odd": 1, "compass-odd": 2, "odd-no-rdd": 3}`.
- **`workflows/odd.yaml`, `workflows/compass-odd.yaml` & `workflows/odd-no-rdd.yaml`**:
  - `odd.yaml`: `explore` (`handoff_output: true`, *resume test* y `## Allowed edit surfaces`), `implement` (`odd/tasks/<task_id>.md` para *Large*, `Allowed edit surfaces`, TDD 1 RED + 1 regresión + nota condicional para `docs/brain/handoff.md`), `verify`, `review` (`risk_tiered_review: true`, `max_retries: 1`), `risk_gate`.
  - `compass-odd.yaml`: perfil híbrido con alineación completa de cerebro (`explore -> implement -> verify [test_cmd, lint_cmd, compass check] -> review [4R RDD, max_retries: 1] -> consolidate [docs/brain/handoff.md <= 30 lines] -> risk_gate`).
  - `odd-no-rdd.yaml`: `explore -> implement (+ nota condicional docs/brain/handoff.md) -> verify -> risk_gate`.
- **`core/orchestrator.py`**:
  - `build_stage_prompt` acepta `handoff_context` y `rdd_review_plan` inyectando lentes **4R** y regla de 1 corrección acotada (solo hallazgos severos causados por el candidato bloquean).
  - En `_run_agent_stage_with_decision`: si `stage.risk_tiered_review` es `True`, evalúa el diff con `evaluate_rdd_review_plan`; si es `PASSIVE`, omite la invocación LLM y registra `step_run(runner="rdd_gate", status="skipped_passive")`. Si `stage.handoff_output` es `True`, persiste hasta 3000 chars en `step_runs.summary`.
  - En `_execute_stage_loop`: reconstruye `handoff_context` desde `step_runs` previos (manteniendo continuidad tras `pause_after_spec` o `NEEDS_HUMAN_DECISION`) y lo actualiza al completarse una etapa `handoff_output=True`.

---

## 3. Seams de Verificación y Estrategia de Pruebas

1. **`tests/test_workflow_profiles.py` (`CA-1`)**: carga de `sdd.yaml` y `odd.yaml`, precedencia repo > `workflows_dir` > global > builtin, perfiles custom, validación de `presets`/`active_preset`/`model_catalog` y `stage_overrides` sobre `odd`.
2. **`tests/test_orchestrator_workflows.py` (`CA-2`)**: ejecución end-to-end de `odd` (incluyendo `explore` read-only con `SPEC_DECISION` y `pause_after_spec`), workflow custom (`analyze -> patch -> verify -> gate`), `feedback_task` agnóstico y precedencia de overrides.
3. **`tests/test_workflow_metrics_and_overrides_store.py` (`CA-3`)**: migración idempotente pre-Spec-10, `runtime_settings` CRUD y cálculo exacto de `get_workflow_metrics` comparando `sdd` vs `odd`.
4. **`tests/test_telegram_workflows_and_models.py` (`CA-4`)**: `/workflows`, `/metrics`, `/models` (`set`/`reset` y rechazo de runner desconocido), `/preset` + callback inline `preset:<name>`, `/run` con `--workflow`/`--preset`/`--model` (con `:` en model ID).
5. **`tests/test_cli_workflows_and_models.py` (`CA-5`)**: CLI `workflows`, `metrics`, `models`, `preset`, `run` con overrides y `config`/`status` en modo tabla y `--json`.
6. **`tests/test_rdd_risk_tiered_review.py` (`CA-6`, `CA-7`)**: `evaluate_rdd_review_plan`, `odd` vs `compass-odd` vs `odd-no-rdd`, handoff `explore -> implement` (continuo y tras pausa), tiers `PASSIVE`/`MEDIUM`/`HIGH`, límite duro de 1 corrección acotada en `review` y ejecución end-to-end de `compass-odd` (`verify` con `compass check` + `consolidate`).

---

## 4. Verificación Final de la Spec

1. `.venv/bin/pytest` -> suite completa en verde sin regresiones.
2. `.venv/bin/ruff check src tests` -> cero errores.
3. `compass check --path .` -> `=== COMPASS_CHECK_PASSED ===`.
4. Auditoría independiente read-only (`sdd-auditor`) -> `VERDICT: APPROVED`.
5. Consolidación de `docs/brain/` (`modules/pluggable-workflows-and-remote-models.md`, `index.md`, `handoff.md` <= 30 líneas).
