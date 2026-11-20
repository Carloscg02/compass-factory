# Plan Técnico: `02-worktree-and-agent-runners`

- **ID de Feature**: `02-worktree-and-agent-runners`
- **Spec de Referencia**: [`spec.md`](spec.md)

---

## 1. Alineación Arquitectónica y Gates

- **Architecture Alignment ([`docs/brain/architecture.md`](../../docs/brain/architecture.md))**:
  - Mantiene estrictamente el layout `src/compass_factory/` y la separación hexagonal:
    - `core/models.py`: añade `WorktreeInfo`, `RunStatus`, `RunRequest`, `RunResult` (sin dependencias de I/O).
    - `core/registry.py`: `RunnerRegistry`, `UnknownRoleError`, `UnknownRunnerError` (depende únicamente de `AgentRunnerPort` y `RoleRoutingConfig`).
    - `ports/worktree_manager.py`: `WorktreeManagerPort` (`Protocol`).
    - `ports/agent_runner.py`: `AgentRunnerPort` (`Protocol`).
    - `adapters/git_worktree.py`: `GitWorktreeManager`, `WorktreeError`, `WorktreeSetupError`.
    - `adapters/runner_common.py`: `detect_cooldown` y ejecución controlada de subprocesos (`execute_subprocess`).
    - `adapters/agy_runner.py`: `AgyCliRunner`.
    - `adapters/opencode_runner.py`: `OpenCodeCliRunner`.
    - `adapters/runner_factory.py`: `build_default_runner_registry`.
  - Cumple `Zero Personal Hardcoding` (binarios y rutas configurables, cero rutas personales) y `Routing Agnostico por Rol`.
- **ADR Gate ([`docs/brain/decisions/index.md`](../../docs/brain/decisions/index.md))**:
  - Totalmente alineado con **ADR 0001** (Hexagonal) y **ADR 0002** (contrato `AgentRunner`, solo `AgyCliRunner` y `OpenCodeCliRunner` en Fase 1, `git worktree` en `factory/<task-id>` con `worktree_setup_cmd`, y señalización de `429` para `PAUSED_COOLDOWN`). No requiere nuevo ADR.
- **UI / Frontend Gate**: `N/A` — Feature puramente de infraestructura/backend Python (`E2E / Browser UI Tests: N/A`).

---

## 2. Diseño Técnico y Archivos a Crear / Modificar

### 2.1 Dominio (`core/`)
- **Modificar `src/compass_factory/core/models.py`**:
  - `WorktreeInfo(frozen=True, slots=True)`: `task_id: str`, `repo_path: Path`, `worktree_path: Path`, `branch_name: str`, `base_ref: str`, `setup_executed: bool = False`.
  - `RunStatus(StrEnum)`: `SUCCESS = "success"`, `ERROR = "error"`, `TIMEOUT = "timeout"`, `COOLDOWN = "cooldown"`.
  - `RunRequest(frozen=True, slots=True)`: `workspace_dir: Path`, `prompt: str`, `model: str = "default"`, `timeout_sec: int = 900`, `read_only: bool = False`, `env_overrides: dict[str, str] | None = None`.
  - `RunResult(frozen=True, slots=True)`: `status: RunStatus`, `exit_code: int`, `output: str`, `raw_stdout: str = ""`, `raw_stderr: str = ""`, `duration_sec: float = 0.0`, `input_tokens: int = 0`, `output_tokens: int = 0`, `cached_tokens: int = 0`, `cost_usd: float = 0.0`, `retry_after_sec: int | None = None`, `error: str | None = None`, `runner: str = ""`, `model: str = ""`.
- **Crear `src/compass_factory/core/registry.py`**:
  - `UnknownRoleError(KeyError)` y `UnknownRunnerError(KeyError)`.
  - `RunnerRegistry`: `register(name: str, runner: AgentRunnerPort) -> None`, `get(name: str) -> AgentRunnerPort`, `list_runners() -> tuple[str, ...]`, `resolve_for_role(role: str, roles_config: dict[str, RoleRoutingConfig]) -> tuple[AgentRunnerPort, str]`.

### 2.2 Puertos (`ports/`)
- **Crear `src/compass_factory/ports/worktree_manager.py`**: `WorktreeManagerPort(Protocol)`.
- **Crear `src/compass_factory/ports/agent_runner.py`**: `AgentRunnerPort(Protocol)`.

### 2.3 Adaptadores (`adapters/`)
- **Crear `src/compass_factory/adapters/git_worktree.py`**:
  - `WorktreeError(RuntimeError)` y `WorktreeSetupError(WorktreeError)`.
  - `GitWorktreeManager(worktree_base_dir: Path)`:
    - Sanitiza `task_id` (`[A-Za-z0-9._-]+`, rechaza vacíos o `..`).
    - Verifica repo Git con `git -C <repo_path> rev-parse --is-inside-work-tree`.
    - Crea `worktree_base_dir` si no existe y ejecuta `git -C <repo_path> worktree add -b factory/<safe_task_id> <worktree_path> <base_ref>`.
    - Si `setup_cmd` no es vacío ni `"N/A"` (case-insensitive), ejecuta `subprocess.run(setup_cmd, shell=True, cwd=worktree_path, capture_output=True, text=True, timeout=setup_timeout_sec)`. Ante fallo o `TimeoutExpired`, hace rollback (`remove_worktree(..., delete_branch=True)`) y lanza `WorktreeSetupError`.
    - `remove_worktree`: ejecuta `git -C <repo_path> worktree remove --force <worktree_path>` (y `git worktree prune`), y si `delete_branch=True`, borra la rama asociada con `git -C <repo_path> branch -D <branch_name>`.
    - `list_worktrees`: parsea `git -C <repo_path> worktree list --porcelain` filtrando `branch refs/heads/factory/*` (usando el SHA `HEAD` del porcelain como `base_ref` y `setup_executed=False`).
- **Crear `src/compass_factory/adapters/runner_common.py`**:
  - `DEFAULT_COOLDOWN_SEC = 900`.
  - `SubprocessOutcome(frozen=True, slots=True)`: `exit_code: int`, `stdout: str`, `stderr: str`, `duration_sec: float`, `timed_out: bool`, `not_found: bool`, `error: str | None`.
  - `execute_subprocess(cmd: list[str], cwd: Path, timeout_sec: int, env_overrides: dict[str, str] | None = None) -> SubprocessOutcome`: usa `subprocess.Popen(..., stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)` con `communicate(timeout=timeout_sec)` y `os.killpg` en caso de `TimeoutExpired` (matando también subprocesos hijos), midiendo `duration_sec` con `time.monotonic()`.
  - `detect_cooldown(stdout: str, stderr: str, exit_code: int, default_cooldown_sec: int = DEFAULT_COOLDOWN_SEC) -> int | None`: detecta patrones `429`, `rate limit`, `too many requests`, `quota exceeded`, `resource_exhausted`, `window exhausted`, y parsea `Retry-After` o expresiones de tiempo (`Xs`, `Xm`, `Xh`, `X seconds/minutes/hours`).
- **Crear `src/compass_factory/adapters/agy_runner.py`**:
  - `AgyCliRunner(binary: str = "agy", default_cooldown_sec: int = DEFAULT_COOLDOWN_SEC)`:
    - `name = "agy"`.
    - `build_command(request: RunRequest) -> list[str]`: incluye `--print-timeout {request.timeout_sec}s`, `--dangerously-skip-permissions` si `not request.read_only`, o `--sandbox` si `request.read_only`.
    - Parsea JSON de `agy` soportando formatos reales de respuesta (`response`/`text`/`output`/`content`, `status == "ERROR"` + `error`, y bloque `usage`/`stats` con `input_tokens`, `output_tokens`, `cache_read_tokens` -> `cached_tokens`, `cost_usd`).
- **Crear `src/compass_factory/adapters/opencode_runner.py`**:
  - `OpenCodeCliRunner(binary: str = "opencode", default_cooldown_sec: int = DEFAULT_COOLDOWN_SEC)`:
    - `name = "opencode"`.
    - `build_command(request: RunRequest) -> list[str]`.
    - Parsea stream NDJSON línea a línea (eventos `text` con `part.text`, `step_finish` con `part.tokens.input`, `part.tokens.output`, `part.tokens.cache.read`, `part.cost`, `usage`, `error`, tolerando líneas no-JSON), acumulando `output`, `input_tokens`, `output_tokens`, `cached_tokens` y `cost_usd`.
- **Crear `src/compass_factory/adapters/runner_factory.py`**:
  - `build_default_runner_registry(agy_binary: str = "agy", opencode_binary: str = "opencode") -> RunnerRegistry`.

---

## 3. Seams bajo Prueba (Estrategia TDD)

| Seam | Interfaz pública bajo prueba | Qué atrapa (*What it catches*) | Qué deja fuera (*What it misses*) |
| :--- | :--- | :--- | :--- |
| **Seam 1: `GitWorktreeManager`** | `create_worktree`, `list_worktrees`, `remove_worktree` sobre repos Git reales inicializados en `tmp_path` | Errores de sintaxis/flags de `git worktree`, aislamiento real entre ramas, ejecución real de `worktree_setup_cmd` en el worktree, rollback atómico al fallar o expirar el setup, y limpieza completa de directorio/rama. | Conflictos de red con remotes (`git fetch`/`push`) que no forman parte de la creación local del worktree. |
| **Seam 2: `RunnerRegistry` + `detect_cooldown`** | `register`, `get`, `resolve_for_role`, `build_default_runner_registry` y `detect_cooldown` | Acoplamiento indebido a proveedores en `core/`, errores ante roles/runners faltantes, falsos positivos/negativos en detección de `429` y extracción de `retry_after_sec` en segundos/minutos/horas. | Mensajes propietarios no documentados de futuros proveedores aún no integrados. |
| **Seam 3: `AgyCliRunner` & `OpenCodeCliRunner`** | `runner.run(RunRequest)` invocando scripts stub ejecutables reales en `tmp_path` (sin mockear `subprocess`) | Construcción exacta de `argv` (incluyendo `read_only=True` vs `False` y omisión de modelo `"default"`), `cwd` real, parseo JSON (`agy`) y NDJSON multi-línea (`opencode`), métricas de tokens/coste, `RunStatus.COOLDOWN`, `RunStatus.TIMEOUT` real con `sleep` y `RunStatus.ERROR` (`127`) ante binario ausente. | Cambios de contrato en versiones futuras de los binarios reales `agy` u `opencode` instalados en producción (verificable en smoke test manual de Fase 1). |
