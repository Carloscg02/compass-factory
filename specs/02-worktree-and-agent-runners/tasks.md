# Lista de Tareas TDD: `02-worktree-and-agent-runners`

- **ID de Feature**: `02-worktree-and-agent-runners`
- **Plan de Referencia**: [`plan.md`](plan.md)
- **Regla de Cierre**: Ninguna tarea puede marcarse como `[x]` sin incluir debajo su bloque de **Prueba Observada** real y verificada.

---

## Tareas

- [x] **Tarea 1 (CA-1, CA-2, CA-3): Modelos de Worktree, Puerto `WorktreeManagerPort` y `GitWorktreeManager`**
  - Ciclo TDD (`RED -> GREEN -> REFACTOR`) sobre el Seam 1 usando repos Git reales en `tmp_path`:
    - **RED**: `tests/test_git_worktree.py` probando:
      1. `create_worktree` crea worktree aislado y rama `factory/<task-id>` sin alterar el repo principal (`setup_executed=False` cuando `setup_cmd="N/A"`).
      2. Rechazo con `WorktreeError` si `repo_path` no es repo Git o si `task_id` es inválido/duplicado.
      3. Ejecución exitosa de `worktree_setup_cmd` dentro del worktree (`setup_executed=True`).
      4. Fallo o timeout de `worktree_setup_cmd` ejecuta rollback (elimina worktree y rama) y lanza `WorktreeSetupError`.
      5. `list_worktrees` lista los worktrees `factory/*` activos y `remove_worktree` elimina worktree (con `delete_branch=False` y `delete_branch=True`).
    - **GREEN**: añadir `WorktreeInfo` en `core/models.py`, crear `ports/worktree_manager.py` y `adapters/git_worktree.py`.
  - **Prueba Observada**:
    - **RED**: `.venv/bin/pytest tests/test_git_worktree.py` -> exit code `2` (`ModuleNotFoundError: No module named 'compass_factory.adapters.git_worktree'`).
    - **GREEN**: `.venv/bin/pytest tests/test_git_worktree.py -v` -> `5 passed in 1.19s`; `.venv/bin/ruff check src tests` -> `All checks passed!`.

- [x] **Tarea 2 (CA-4, CA-7): Modelos de Ejecución (`RunStatus`, `RunRequest`, `RunResult`), Puerto `AgentRunnerPort`, `RunnerRegistry` y `detect_cooldown`**
  - Ciclo TDD (`RED -> GREEN -> REFACTOR`) sobre el Seam 2:
    - **RED**: `tests/test_runner_registry.py` probando registro/resolución de roles (`resolve_for_role`), `UnknownRoleError`, `UnknownRunnerError`, `build_default_runner_registry()` y casos de `detect_cooldown` (`429`, `RESOURCE_EXHAUSTED`, `window exhausted`, `Retry-After: 120`, `try again in 5 minutes`, `reset in 2h`, fallback a `default_cooldown_sec`, y no-disparo en éxito normal).
    - **GREEN**: añadir `RunStatus`, `RunRequest`, `RunResult` en `core/models.py`, crear `ports/agent_runner.py`, `core/registry.py` y `adapters/runner_common.py`.
  - **Prueba Observada**:
    - **RED**: `.venv/bin/pytest tests/test_runner_registry.py` -> exit code `2` (`ModuleNotFoundError: No module named 'compass_factory.adapters.runner_common'`).
    - **GREEN**: `.venv/bin/pytest tests/test_runner_registry.py -v` -> `12 passed in 1.10s`; `.venv/bin/ruff check src tests` -> `All checks passed!`. (Nota: `build_default_runner_registry()` se verifica en Tarea 4 tras implementar ambos runners).

- [x] **Tarea 3 (CA-5, CA-7): Adaptador `AgyCliRunner` (`adapters/agy_runner.py`)**
  - Ciclo TDD (`RED -> GREEN -> REFACTOR`) sobre el Seam 3 usando binarios stub ejecutables reales en `tmp_path`:
    - **RED**: `tests/test_agy_runner.py` probando:
      1. Modo escritura (`read_only=False`) pasa `--print-timeout`, `--dangerously-skip-permissions`, `--output-format json`, `--model <m>`, ejecuta en `cwd=workspace_dir` con `stdin=DEVNULL` y parsea `response` + `usage.cache_read_tokens` + `cost_usd` desde JSON real de `agy` (y detecta `status == "ERROR"`).
      2. Modo solo lectura (`read_only=True`) omite `--dangerously-skip-permissions` y pasa `--sandbox`; `model="default"` omite `--model`.
      3. Detección de `RunStatus.COOLDOWN` con `retry_after_sec` ante stderr/JSON con `429` / `RESOURCE_EXHAUSTED`.
      4. `RunStatus.TIMEOUT` ante proceso que excede `timeout_sec` y `RunStatus.ERROR` (`exit_code=127`) ante binario inexistente.
    - **GREEN**: implementar `adapters/agy_runner.py`.
  - **Prueba Observada**:
    - **RED**: `.venv/bin/pytest tests/test_agy_runner.py` -> exit code `2` (`ModuleNotFoundError: No module named 'compass_factory.adapters.agy_runner'`).
    - **GREEN**: `.venv/bin/pytest tests/test_agy_runner.py -v` -> `3 passed in 1.16s`; `.venv/bin/ruff check src tests` -> `All checks passed!`.

- [x] **Tarea 4 (CA-6, CA-7): Adaptador `OpenCodeCliRunner` (`adapters/opencode_runner.py`) y `build_default_runner_registry` (`adapters/runner_factory.py`)**
  - Ciclo TDD (`RED -> GREEN -> REFACTOR`) sobre el Seam 3 usando binarios stub ejecutables reales en `tmp_path`:
    - **RED**: `tests/test_opencode_runner.py` probando:
      1. Modo escritura (`read_only=False`) pasa `run --format json --auto -m <m> <prompt>`, ejecuta en `cwd=workspace_dir` y agrega texto + tokens (`input`, `output`, `cached`) + `cost_usd` desde un stream NDJSON multi-línea con líneas no-JSON intercaladas.
      2. Modo solo lectura (`read_only=True`) omite `--auto`, y `model="default"` omite `-m`.
      3. Detección de `RunStatus.COOLDOWN` (`429` / `window exhausted`), `RunStatus.TIMEOUT` y `RunStatus.ERROR` (`exit_code=127`) ante binario ausente.
      4. `build_default_runner_registry()` registra `"agy"` y `"opencode"` resolviendo roles de `factory.example.yaml`.
    - **GREEN**: implementar `adapters/opencode_runner.py` y `adapters/runner_factory.py`.
    - Verificación integral: `.venv/bin/pytest -v`, `.venv/bin/ruff check src tests` y `compass check --path .`.
  - **Prueba Observada**:
    - **RED**: `.venv/bin/pytest tests/test_opencode_runner.py` -> exit code `2` (`ModuleNotFoundError: No module named 'compass_factory.adapters.opencode_runner'`).
    - **GREEN**: `.venv/bin/pytest tests/test_opencode_runner.py -v` -> `4 passed in 1.15s`; tras refactor DRY en `adapters/runner_common.py`, `.venv/bin/pytest -v` -> `69 passed in 4.69s`, `.venv/bin/ruff check src tests` -> `All checks passed!`, `/home/<user>/.local/bin/compass check --path .` -> `COMPASS_CHECK_PASSED`.
