# Módulo Vertical: `config-and-task-store` (`Spec 01`)

> **Spec de referencia**: [`specs/01-config-and-task-store/spec.md`](../../../specs/01-config-and-task-store/spec.md)  
> **Estado**: Implementado, verificado (`45 passed`) y auditado (`VERDICT: APPROVED`).

---

## 1. Capacidad Funcional
Base fundacional *Queue-First* de `compass-factory`: empaquetado instalable (`factory` CLI), modelo de **Pipeline Enchufable en 2 Niveles** (`TaskStatus` + `PipelineStageConfig`), cargador de configuración en cascada compatible con `compass-harness`, y cola persistente transaccional en SQLite WAL (`factory.db`).

---

## 2. Corte Vertical (Dominio → Puertos → Adaptadores → CLI)

1. **Dominio puro (`src/compass_factory/core/`)**:
   - [`models.py`](../../../src/compass_factory/core/models.py):
     - Nivel 1 (`TaskStatus`): `QUEUED`, `RUNNING`, `PAUSED_COOLDOWN`, `AWAITING_APPROVAL`, `COMPLETED`, `FAILED`, `CANCELLED`.
     - Nivel 2 (`StageKind`, `StageOutcome`, `PipelineStageConfig`): fases declarativas (`id`, `kind`, `enabled`, `role`, `skills`, `commands`, `read_only`, `on_failure_goto`, `on_escalate_goto`, `max_retries`).
     - Config y registros: `RoleRoutingConfig`, `VerificationCommands` (incluye `worktree_setup_cmd`), `RiskPolicyConfig`, `TimeoutConfig`, `FactoryConfig`, `TaskRecord`, `StepRunInput`, `StepRunRecord`.
   - [`fsm.py`](../../../src/compass_factory/core/fsm.py):
     - `DEFAULT_PIPELINE_STAGES` (`spec`, `build`, `check`, `code_audit`, `consolidate`, `risk_gate`), `VALID_STATUS_TRANSITIONS`, `validate_status_transition`, `validate_pipeline_stages`, `get_first_enabled_stage`, `resolve_next_stage` (`InvalidStateTransitionError`, `InvalidPipelineConfigError`).
2. **Puertos (`src/compass_factory/ports/`)**:
   - [`config_loader.py`](../../../src/compass_factory/ports/config_loader.py): `ConfigLoaderPort` (`Protocol`).
   - [`task_store.py`](../../../src/compass_factory/ports/task_store.py): `TaskStorePort` (`Protocol`).
3. **Adaptadores (`src/compass_factory/adapters/`)**:
   - [`config_loader.py`](../../../src/compass_factory/adapters/config_loader.py): `CascadeConfigLoader`, `load_factory_config`, `parse_architecture_commands`, `ConfigLoadError`. Aplica precedencia `defaults < global factory.yaml < docs/brain/architecture.md < repo factory.yaml` (incluyendo `stages` y `stage_overrides`) cumpliendo `Zero Personal Hardcoding`.
   - [`sqlite_store.py`](../../../src/compass_factory/adapters/sqlite_store.py): `SqliteTaskStore`, `TaskNotFoundError`. Habilita `PRAGMA journal_mode=WAL` y `PRAGMA foreign_keys=ON`, gestiona `tasks` y `step_runs` con transacciones `BEGIN IMMEDIATE`, `pause_for_cooldown`, `resume_from_cooldown`, `claim_next_runnable_task(now_iso)` (prioridad de cooldown vencido sobre `QUEUED` FIFO) y acumulación atómica de tokens/coste.
4. **Adaptador de entrada CLI y Plantilla (`src/compass_factory/cli.py`, raíz)**:
   - [`cli.py`](../../../src/compass_factory/cli.py): *thin client* `Typer` (`--version`/`-v`, `factory config --repo ... [--json]`, `factory status [task_id] --db ...`).
   - [`pyproject.toml`](../../../pyproject.toml) y [`factory.example.yaml`](../../../factory.example.yaml).

---

## 3. Suite de Pruebas (`tests/`)
- `tests/test_cli_skeleton.py` (versión, `--help`, guarda `Zero Personal Hardcoding`).
- `tests/test_fsm.py` (transiciones `TaskStatus`, fases enchufables de ciberseguridad, `enabled=False`, `resolve_next_stage` y grafos inválidos).
- `tests/test_config_loader.py` (precedencia en cascada, `architecture.md`, `stages` y `stage_overrides`).
- `tests/test_sqlite_store.py` (modo `WAL`, ciclo de vida, `PAUSED_COOLDOWN`, `claim_next_runnable_task`, `step_runs` y acumulados).
- `tests/test_cli_commands.py` (`factory config` y `factory status`).
