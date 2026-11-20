# Plan Técnico: `01-config-and-task-store`

- **ID de Feature**: `01-config-and-task-store`
- **Spec de Referencia**: [`spec.md`](spec.md)

---

## 1. Alineación Arquitectónica y Gates

- **Architecture Alignment ([`docs/brain/architecture.md`](../../docs/brain/architecture.md))**:
  - Layout `src/compass_factory/` con separación hexagonal estricta:
    - `core/`: modelos inmutables/dataclasses y reglas puras de ciclo de vida y grafo declarativo de fases sin I/O (`models.py`, `fsm.py`).
    - `ports/`: contratos `Protocol` (`config_loader.py`, `task_store.py`).
    - `adapters/`: lectura YAML/Markdown (`config_loader.py`) y persistencia SQLite WAL (`sqlite_store.py`).
    - `cli.py`: adaptador de entrada `Typer` + `Rich` (*thin client* sin lógica de negocio).
  - Cumplimiento estricto de `Zero Personal Hardcoding`, `Routing Agnostico por Rol` y `Thin Client CLI` (patrón *Queue-First Core Engine* para habilitar luego `factory worker`, Telegram y Webhooks sin reescribir `core/`).
- **ADR Gate ([`docs/brain/decisions/index.md`](../../docs/brain/decisions/index.md))**:
  - Alineado con **ADR 0001** (Arquitectura Hexagonal) y **ADR 0002** (Core Engine Queue-First + modo dual, Pipeline enchufable en 2 niveles `TaskStatus` + `stages`, CLI `factory`, `factory.db` SQLite WAL, cascada `factory.yaml` + `docs/brain/architecture.md`, `worktree_setup_cmd`, `auto_merge_low_risk` opt-in). No se introducen patrones nuevos fuera de lo acordado.
- **UI / Frontend Gate**: `N/A` — Esta feature es puramente CLI/backend en Python (`E2E / Browser UI Tests: N/A`).

---

## 2. Diseño Técnico y Archivos a Crear

### 2.1 Empaquetado y Ejemplo Open-Source
- `./pyproject.toml`:
  - `name = "compass-factory"`, `version = "0.1.0"`, `requires-python = ">=3.12"`.
  - Dependencias: `typer>=0.12.0`, `rich>=13.0.0`, `pyyaml>=6.0.0`.
  - `[project.optional-dependencies]`: `dev = ["pytest>=8.0.0", "ruff>=0.6.0"]`.
  - `[project.scripts]`: `factory = "compass_factory.cli:app"`.
  - `[tool.pytest.ini_options]`: `testpaths = ["tests"]`, `pythonpath = ["src"]`.
  - `[tool.ruff]`: `line-length = 100`, `target-version = "py312"`.
- `./factory.example.yaml`:
  - Plantilla genérica documentando `db_path`, `worktree_base_dir`, `brain_path`, `commands.worktree_setup_cmd`, `roles` (`spec_writer`, `builder`, `auditor`), `stages` declarativos (con ejemplo comentado de inclusión/exclusión de fases como `security_sast` / `security_audit`), `timeouts` y `risk_policy` (`auto_merge_low_risk: false`, `protected_paths`, `max_diff_lines`).

### 2.2 Paquete Base y Dominio (`core/`)
- `src/compass_factory/__init__.py`: define `__version__ = "0.1.0"`.
- `src/compass_factory/core/models.py`:
  - `TaskStatus(str, Enum)` con los 7 estados fijos (`QUEUED`, `RUNNING`, `PAUSED_COOLDOWN`, `AWAITING_APPROVAL`, `COMPLETED`, `FAILED`, `CANCELLED`).
  - `StageKind(str, Enum)` (`AGENT`, `COMMAND`, `GATE`) y `StageOutcome(str, Enum)` (`SUCCESS`, `FAILURE`, `ESCALATE`).
  - Dataclasses `RoleRoutingConfig`, `VerificationCommands` (incluyendo `worktree_setup_cmd: str = "N/A"`), `PipelineStageConfig`, `RiskPolicyConfig`, `TimeoutConfig`, `FactoryConfig`, `TaskRecord`, `StepRunInput`, `StepRunRecord`.
- `src/compass_factory/core/fsm.py`:
  - `InvalidStateTransitionError(ValueError)` e `InvalidPipelineConfigError(ValueError)`.
  - `TERMINAL_STATUSES = frozenset({TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.CANCELLED})`.
  - `VALID_STATUS_TRANSITIONS: dict[TaskStatus, frozenset[TaskStatus]]` y `validate_status_transition(current: TaskStatus, target: TaskStatus) -> None`.
  - `DEFAULT_PIPELINE_STAGES: tuple[PipelineStageConfig, ...]` (6 fases SDD base: `spec`, `build`, `check`, `code_audit`, `consolidate`, `risk_gate`).
  - `validate_pipeline_stages(stages: tuple[PipelineStageConfig, ...] | list[PipelineStageConfig]) -> tuple[PipelineStageConfig, ...]`.
  - `get_first_enabled_stage(stages: tuple[PipelineStageConfig, ...] | list[PipelineStageConfig]) -> PipelineStageConfig`.
  - `resolve_next_stage(stages: tuple[PipelineStageConfig, ...] | list[PipelineStageConfig], current_stage_id: str, outcome: StageOutcome | str = StageOutcome.SUCCESS) -> PipelineStageConfig | None`.

### 2.3 Puertos (`ports/`)
- `src/compass_factory/ports/config_loader.py`: `ConfigLoaderPort` (`Protocol`).
- `src/compass_factory/ports/task_store.py`: `TaskStorePort` (`Protocol`).

### 2.4 Adaptadores (`adapters/`)
- `src/compass_factory/adapters/config_loader.py`:
  - `ConfigLoadError(ValueError)`.
  - `parse_architecture_commands(arch_path: Path) -> dict[str, str]`: parsea los campos de `## 2. Verification Commands` de `docs/brain/architecture.md` generado por `compass-harness` (`Unit & Integration Tests`, `Static / Lint Gate`, `E2E / Browser UI Tests`).
  - `load_factory_config(repo_path: Path, global_config_path: Path | None = None) -> FactoryConfig`: combina defaults < global `factory.yaml` < `docs/brain/architecture.md` < `<repo_path>/factory.yaml` (incluyendo reemplazo de `stages` y aplicación de `stage_overrides` por `id`), valida la integridad del grafo de fases con `validate_pipeline_stages` y rechaza YAML malformado con `ConfigLoadError`.
- `src/compass_factory/adapters/sqlite_store.py`:
  - `TaskNotFoundError(LookupError)`.
  - `SqliteTaskStore(db_path: Path)` con `PRAGMA journal_mode=WAL` y `PRAGMA foreign_keys=ON`.
  - Métodos públicos:
    - `initialize() -> None`
    - `create_task(task_id: str, repo_path: str, title: str, initial_stage: str = "spec") -> TaskRecord`
    - `get_task(task_id: str) -> TaskRecord | None`
    - `list_tasks(status: TaskStatus | None = None, limit: int = 50) -> list[TaskRecord]`
    - `transition_task(task_id: str, target_status: TaskStatus, current_stage: str | None = None, error: str | None = None, worktree_path: str | None = None, branch_name: str | None = None) -> TaskRecord`
    - `pause_for_cooldown(task_id: str, retry_after: str, reason: str | None = None) -> TaskRecord`
    - `resume_from_cooldown(task_id: str) -> TaskRecord`
    - `claim_next_runnable_task(now_iso: str | None = None) -> TaskRecord | None`
    - `record_step_run(task_id: str, step_input: StepRunInput) -> StepRunRecord`
    - `list_step_runs(task_id: str) -> list[StepRunRecord]`

### 2.5 CLI (`src/compass_factory/cli.py`)
- `app = typer.Typer(name="factory", help="Compass Factory: Orquestador SDD autónomo y auditable.", no_args_is_help=True)`
- Callback `--version` / `-v` (`compass-factory v0.1.0`).
- `@app.command("config")`: `--repo`, `--global-config`, `--json`.
- `@app.command("status")`: argumento opcional `task_id`, `--db`.

---

## 3. Seams bajo Prueba (Estrategia TDD)

| Seam | Interfaz pública bajo prueba | Qué atrapa (*What it catches*) | Qué deja fuera (*What it misses*) |
| :--- | :--- | :--- | :--- |
| **Seam 1: FSM 2 Niveles + `SqliteTaskStore`** | `validate_status_transition`, `validate_pipeline_stages`, `resolve_next_stage` y métodos públicos de `SqliteTaskStore` (incluido `claim_next_runnable_task`) sobre `tmp_path / "factory.db"` real | Transiciones ilegales de `TaskStatus`, grafos rotos de `stages` (ej. `on_failure_goto` a fase inexistente/desactivada), salto de fases excluidas, inserción de nuevas fases (ej. ciberseguridad), pérdida de `paused_from_stage` / `retry_after`, prioridad de cooldown vencido sobre `QUEUED` FIFO, bloqueo si `retry_after > now_iso`, acumulación atómica de tokens/costes y modo `WAL`. | Contención extrema multi-proceso bajo decenas de hilos concurrentes (en Fase 1–2 el runner es secuencial). |
| **Seam 2: `load_factory_config`** | `load_factory_config(repo_path, global_config_path)` sobre directorios temporales reales con `factory.yaml` y `docs/brain/architecture.md` | Errores de precedencia en cascada, parseo de markdown real de `compass-harness`, resolución de `worktree_setup_cmd`, carga de `stages` personalizados y `stage_overrides`, YAML inválido o filtración de defaults personales hardcodeados. | Cambios futuros si `compass-harness` altera radicalmente el formato de `architecture.md`. |
| **Seam 3: CLI `factory`** | `CliRunner().invoke(app, ...)` + ejecución real del binario `.venv/bin/factory` | Errores de wiring Typer, flags `--version`/`-v`/`--json`, salida legible (incluyendo `stages` y `step_runs`) y códigos de error al consultar tareas o repos inexistentes (manteniendo `cli.py` como *thin client*). | Subcomandos futuros `run`, `resume` y `worker` (pertenecen a la `Spec 03` y Fase 2). |
