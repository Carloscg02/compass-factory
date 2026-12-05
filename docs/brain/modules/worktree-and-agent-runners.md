# Módulo Vertical: `worktree-and-agent-runners` (`Spec 02`)

> **Spec de referencia**: [`specs/02-worktree-and-agent-runners/spec.md`](../../../specs/02-worktree-and-agent-runners/spec.md)  
> **Estado**: Implementado, verificado (`69 passed` totales) y auditado (`VERDICT: APPROVED`).

---

## 1. Capacidad Funcional
Capa de aislamiento de repositorios en disco (`git worktree` con rama `factory/<task-id>` y hook `worktree_setup_cmd` con rollback atómico) y capa de ejecución headless agnóstica por rol (`AgentRunnerPort`, `RunnerRegistry`, detección determinista de `COOLDOWN`/`429`, timeouts con limpieza de grupo de procesos `os.killpg` y los adaptadores reales `AgyCliRunner` y `OpenCodeCliRunner`).

---

## 2. Corte Vertical (Dominio → Puertos → Adaptadores)

1. **Dominio puro (`src/compass_factory/core/`)**:
   - [`models.py`](../../../src/compass_factory/core/models.py): añade `WorktreeInfo`, `RunStatus` (`SUCCESS`, `ERROR`, `TIMEOUT`, `COOLDOWN`), `RunRequest` y `RunResult`.
   - [`registry.py`](../../../src/compass_factory/core/registry.py): `RunnerRegistry`, `UnknownRoleError` y `UnknownRunnerError` resolviendo `Role -> (AgentRunnerPort, model)` sin acoplamiento a proveedores concretos.
2. **Puertos (`src/compass_factory/ports/`)**:
   - [`worktree_manager.py`](../../../src/compass_factory/ports/worktree_manager.py): `WorktreeManagerPort` (`Protocol`).
   - [`agent_runner.py`](../../../src/compass_factory/ports/agent_runner.py): `AgentRunnerPort` (`Protocol`).
3. **Adaptadores (`src/compass_factory/adapters/`)**:
   - [`git_worktree.py`](../../../src/compass_factory/adapters/git_worktree.py): `GitWorktreeManager`, `WorktreeError`, `WorktreeSetupError`. Sanitiza `task_id`, crea worktrees aislados en `factory/<task_id>`, ejecuta `worktree_setup_cmd` en `cwd=worktree_path` con rollback atómico en fallo/timeout, parsea `git worktree list --porcelain` (exponiendo el SHA `HEAD` en `base_ref`) y limpia worktrees/ramas.
   - [`runner_common.py`](../../../src/compass_factory/adapters/runner_common.py): `execute_subprocess` (`Popen` con `stdin=DEVNULL`, `start_new_session=True` y `os.killpg(..., SIGKILL)` en `TimeoutExpired`), `detect_cooldown` (`429`, `RESOURCE_EXHAUSTED`, `quota exceeded`, `window exhausted` + parseo de `Retry-After` en `s`/`m`/`h`) y `run_cli_command`.
   - [`agy_runner.py`](../../../src/compass_factory/adapters/agy_runner.py): `AgyCliRunner` (`--print-timeout <sec>s`, `--dangerously-skip-permissions` en escritura, `--sandbox` en `read_only=True`, omisión de `--model` en `"default"`, detección `status == "ERROR"` y extracción de `usage.cache_read_tokens` + `cost_usd`).
   - [`opencode_runner.py`](../../../src/compass_factory/adapters/opencode_runner.py): `OpenCodeCliRunner` (`opencode run --format json`, `--auto` solo en escritura, omisión de `-m` en `"default"`, parseo NDJSON de eventos `text`/`part.text` y `step_finish`/`part.tokens.{input,output,cache.read}` + `part.cost`).
   - [`runner_factory.py`](../../../src/compass_factory/adapters/runner_factory.py): `build_default_runner_registry()` registrando `"agy"` y `"opencode"`.

---

## 3. Suite de Pruebas (`tests/`)
- `tests/test_git_worktree.py` (aislamiento sobre repos Git reales en `tmp_path`, `worktree_setup_cmd`, rollback en fallo/timeout, `list_worktrees` y `remove_worktree`).
- `tests/test_runner_registry.py` (`RunnerRegistry`, `detect_cooldown` y `execute_subprocess`).
- `tests/test_agy_runner.py` (`AgyCliRunner` con scripts stub ejecutables reales en `tmp_path`).
- `tests/test_opencode_runner.py` (`OpenCodeCliRunner` con stream NDJSON, ruido no-JSON y `build_default_runner_registry` contra `factory.example.yaml`).
