# Lista de Tareas TDD: `01-config-and-task-store`

- **ID de Feature**: `01-config-and-task-store`
- **Plan de Referencia**: [`plan.md`](plan.md)
- **Regla de Cierre**: Ninguna tarea puede marcarse como `[x]` sin incluir debajo su bloque de **Prueba Observada** real y verificada.

---

## Tareas

- [x] **Tarea 1 (CA-1, CA-3): Empaquetado `pyproject.toml`, `factory.example.yaml`, `.venv` y CLI base (`--version`, `--help`)**
  - Configurar `pyproject.toml`, crear `factory.example.yaml` (genérico, sin datos personales, con `worktree_setup_cmd` y ejemplo declarativo de `stages` incluyendo ciberseguridad comentada) y preparar el entorno virtual `.venv` con `pytest` y `ruff`.
  - Ciclo TDD (`RED -> GREEN -> REFACTOR`):
    - **RED**: `tests/test_cli_skeleton.py` verificando `__version__ == "0.1.0"`, `factory --version`, `-v` y `--help`.
    - **GREEN**: implementar `src/compass_factory/__init__.py`, paquetes vacíos (`core/`, `ports/`, `adapters/`) y `src/compass_factory/cli.py`.
  - **Prueba Observada**:
    - **RED**: `.venv/bin/pytest tests/test_cli_skeleton.py` -> exit code `2`, `ModuleNotFoundError: No module named 'compass_factory'`.
    - **GREEN**: `.venv/bin/pip install -e ".[dev]"` + `.venv/bin/pytest -v tests/test_cli_skeleton.py` -> `4 passed in 0.08s`; `.venv/bin/factory --version` -> `compass-factory v0.1.0`; `.venv/bin/ruff check src tests` -> `All checks passed!`.

- [x] **Tarea 2 (CA-4): Modelos de dominio y Pipeline Enchufable de 2 Niveles (`core/models.py`, `core/fsm.py`)**
  - Ciclo TDD (`RED -> GREEN -> REFACTOR`) sobre el Seam 1 (dominio puro):
    - **RED**: `tests/test_fsm.py` validando los 7 estados de `TaskStatus`, `validate_status_transition` (transiciones válidas y rechazo con `InvalidStateTransitionError`), `DEFAULT_PIPELINE_STAGES`, inclusión de fases extra (p. ej. `security_sast` + `security_audit` con `skills`), exclusión con `enabled=False`, navegación `resolve_next_stage` en `success`/`failure`/`escalate` y rechazo de grafos rotos (`InvalidPipelineConfigError`).
    - **GREEN**: implementar `core/models.py` y `core/fsm.py`.
  - **Prueba Observada**:
    - **RED**: `.venv/bin/pytest tests/test_fsm.py` -> exit code `2`, `ModuleNotFoundError: No module named 'compass_factory.core.fsm'`.
    - **GREEN**: `.venv/bin/pytest -v tests/test_fsm.py` -> `26 passed in 0.04s`; `.venv/bin/ruff check src tests` -> `All checks passed!`.

- [x] **Tarea 3 (CA-2, CA-3): Cargador de Configuración en Cascada (`adapters/config_loader.py`)**
  - Ciclo TDD (`RED -> GREEN -> REFACTOR`) sobre el Seam 2:
    - **RED**: `tests/test_config_loader.py` con repos temporales reales validando precedencia `defaults < global factory.yaml < docs/brain/architecture.md < repo factory.yaml`, extracción de comandos de `compass-harness`, resolución de `worktree_setup_cmd`, configuración personalizada de `stages` y `stage_overrides`, errores de YAML o pipeline inválido y ausencia de defaults personales.
    - **GREEN**: implementar `ports/config_loader.py` y `adapters/config_loader.py`.
  - **Prueba Observada**:
    - **RED**: `.venv/bin/pytest tests/test_config_loader.py` -> exit code `2`, `ModuleNotFoundError: No module named 'compass_factory.adapters.config_loader'`.
    - **GREEN**: `.venv/bin/pytest -v tests/test_config_loader.py` -> `6 passed in 0.06s`; `.venv/bin/ruff check src tests` -> `All checks passed!`.

- [x] **Tarea 4 (CA-5, CA-6): Almacén SQLite WAL, Cola Ejecutable y Checkpoints (`adapters/sqlite_store.py`)**
  - Ciclo TDD (`RED -> GREEN -> REFACTOR`) sobre el Seam 1 (persistencia real en `tmp_path`):
    - **RED**: `tests/test_sqlite_store.py` verificando `PRAGMA journal_mode=WAL`, ciclo de vida (`QUEUED -> RUNNING -> COMPLETED/FAILED/AWAITING_APPROVAL`), `pause_for_cooldown` -> `resume_from_cooldown` preservando `current_stage`, `claim_next_runnable_task(now_iso)` (prioridad de cooldown vencido sobre `QUEUED` FIFO y bloqueo si `retry_after > now_iso`), rechazo de transiciones inválidas, e inserción de `step_runs` (con `stage_id` libre como `"security_audit"`) acumulando tokens y coste atómicamente en `tasks`.
    - **GREEN**: implementar `ports/task_store.py` y `adapters/sqlite_store.py`.
  - **Prueba Observada**:
    - **RED**: `.venv/bin/pytest tests/test_sqlite_store.py` -> exit code `2`, `ModuleNotFoundError: No module named 'compass_factory.adapters.sqlite_store'`.
    - **GREEN**: `.venv/bin/pytest -v tests/test_sqlite_store.py` -> `6 passed in 0.05s`; `.venv/bin/ruff check src tests` -> `All checks passed!`.

- [x] **Tarea 5 (CA-7): Subcomandos CLI `factory config` y `factory status` + Verificación Final**
  - Ciclo TDD (`RED -> GREEN -> REFACTOR`) sobre el Seam 3:
    - **RED**: `tests/test_cli_commands.py` probando `factory config --repo ... [--json]`, `factory status --db ...` (listado y detalle por `task_id` con `step_runs`) y códigos de error ante tarea o repo inexistentes.
    - **GREEN**: implementar `config` y `status` en `src/compass_factory/cli.py`.
    - Verificar instalación editable en `.venv`, ejecutar `.venv/bin/factory --version`, `.venv/bin/factory config --repo .`, `.venv/bin/pytest`, `.venv/bin/ruff check` y `compass check --path .`.
  - **Prueba Observada**:
    - **RED**: `.venv/bin/pytest tests/test_cli_commands.py` -> exit code `1`, `3 failed` (`No such command 'config'`, exit code `2`).
    - **GREEN**: `.venv/bin/pytest -v` -> `45 passed in 0.21s`; `.venv/bin/ruff check src tests` -> `All checks passed!`; `.venv/bin/factory --version` -> `compass-factory v0.1.0`; `.venv/bin/factory config --repo . --json` -> exit code `0` (JSON válido con `test_cmd: "pytest"`, `lint_cmd: "ruff check"` y los 6 `stages`); `/home/<user>/.local/bin/compass check --path .` -> `COMPASS_CHECK_PASSED`.
