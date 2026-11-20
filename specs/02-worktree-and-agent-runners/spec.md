# Especificación (Spec): `02-worktree-and-agent-runners`

- **ID de Feature**: `02-worktree-and-agent-runners`
- **Estado**: Completado y Auditado (`VERDICT: APPROVED`)
- **Objetivo**: Implementar la capa de aislamiento de repositorios (`WorktreeManagerPort` + `GitWorktreeManager` sobre `git worktree` con rama `factory/<task-id>` y hook `worktree_setup_cmd`) y la capa de ejecución headless agnóstica por rol (`AgentRunnerPort`, `RunnerRegistry`, detección de `COOLDOWN` / `429`, timeouts estrictos y los adaptadores reales `AgyCliRunner` y `OpenCodeCliRunner`).

---

## 1. Alcance Funcional (Qué vamos a construir)

1. **Modelos de Dominio y Registro Agnóstico de Runners (`core/models.py`, `core/registry.py`)**:
   - `WorktreeInfo` (dataclass inmutable): `task_id`, `repo_path`, `worktree_path`, `branch_name`, `base_ref`, `setup_executed: bool`.
   - `RunStatus(StrEnum)`: `SUCCESS`, `ERROR`, `TIMEOUT`, `COOLDOWN`.
   - `RunRequest` (dataclass inmutable): `workspace_dir: Path`, `prompt: str`, `model: str = "default"`, `timeout_sec: int = 900`, `read_only: bool = False`, `env_overrides: dict[str, str] | None = None`.
   - `RunResult` (dataclass inmutable): `status: RunStatus`, `exit_code: int`, `output: str`, `raw_stdout: str`, `raw_stderr: str`, `duration_sec: float`, `input_tokens: int = 0`, `output_tokens: int = 0`, `cached_tokens: int = 0`, `cost_usd: float = 0.0`, `retry_after_sec: int | None = None`, `error: str | None = None`, `runner: str = ""`, `model: str = ""`.
   - `RunnerRegistry` en `core/registry.py`:
     - Permite registrar adaptadores `AgentRunnerPort` por nombre (`register`, `get`, `list_runners`).
     - Resuelve `(AgentRunnerPort, model)` a partir de un rol abstracto (`spec_writer`, `builder`, `auditor`) y `roles: dict[str, RoleRoutingConfig]` (`resolve_for_role`), lanzando `UnknownRoleError` o `UnknownRunnerError` si falta la configuración.
     - Mantiene `core/` 100 % agnóstico de proveedores concretos.

2. **Puertos Hex (`ports/worktree_manager.py`, `ports/agent_runner.py`)**:
   - `WorktreeManagerPort(Protocol)`:
     - `create_worktree(repo_path: Path, task_id: str, base_ref: str = "HEAD", setup_cmd: str = "N/A", setup_timeout_sec: int = 300) -> WorktreeInfo`
     - `remove_worktree(repo_path: Path, worktree_path: Path, delete_branch: bool = False) -> None`
     - `list_worktrees(repo_path: Path) -> list[WorktreeInfo]`
   - `AgentRunnerPort(Protocol)`:
     - `name: str`
     - `run(request: RunRequest) -> RunResult`

3. **Gestor de Aislamiento Git (`adapters/git_worktree.py`)**:
   - `GitWorktreeManager(worktree_base_dir: Path)` implementando `WorktreeManagerPort`.
   - Valida que `repo_path` sea un repositorio Git válido (lanza `WorktreeError` si no lo es) y sanitiza `task_id` para construir una ruta segura `<worktree_base_dir>/<safe_task_id>` y rama `factory/<safe_task_id>`.
   - Ejecuta `git worktree add -b factory/<safe_task_id> <worktree_path> <base_ref>` sin contaminar el working tree original.
   - Si `setup_cmd` no está vacío ni es `"N/A"`, ejecuta el comando dentro de `worktree_path` con `timeout=setup_timeout_sec` para mitigar la trampa de entornos ignorados por Git (`.venv`, `node_modules`, etc.). Si el setup falla o expira, **limpia el worktree y la rama recién creados** (rollback atómico) y lanza `WorktreeSetupError`.
   - `remove_worktree(repo_path, worktree_path, delete_branch=False)` elimina el worktree con `git worktree remove --force` y opcionalmente borra la rama `factory/<task-id>` (`git branch -D`).
   - `list_worktrees(repo_path)` parsea `git worktree list --porcelain` y devuelve únicamente los worktrees activos asociados a ramas `factory/*` (con `base_ref` igual al SHA `HEAD` reportado por Git y `setup_executed=False`).

4. **Detección Determinista de Cooldown (`429`) y Ejecución Subprocess Segura (`adapters/runner_common.py`)**:
   - `detect_cooldown(stdout: str, stderr: str, exit_code: int, default_cooldown_sec: int = 900) -> int | None`:
     - Detecta señales de cuota agotada o rate limit (`429`, `rate limit`, `too many requests`, `quota exceeded`, `resource_exhausted`, `window exhausted`, `try again in ...`).
     - Extrae `retry_after_sec` cuando el mensaje indica segundos, minutos u horas (p. ej. `Retry-After: 120`, `try again in 5 minutes`, `reset in 2h`); si no hay duración explícita, devuelve `default_cooldown_sec`.
     - Nunca dispara falsos positivos cuando `exit_code == 0` salvo que el payload JSON de error indique explícitamente rate limit/error.
   - Helper común de ejecución de subprocesos que garantiza:
     - `cwd=request.workspace_dir`, `stdin=subprocess.DEVNULL` (evita cuelgues si el CLI pide input interactivo, p. ej. OAuth caducado), y propagación controlada de `env_overrides`.
     - Sesión de proceso aislada (`start_new_session=True`) con limpieza de grupo de procesos (`os.killpg`) ante `TimeoutExpired`, devolviendo `RunResult(status=RunStatus.TIMEOUT, exit_code=-1, ...)`.
     - Captura de `FileNotFoundError` (binario CLI ausente) devolviendo `RunResult(status=RunStatus.ERROR, exit_code=127, ...)`.

5. **Adaptadores CLI Reales (`adapters/agy_runner.py`, `adapters/opencode_runner.py`, `adapters/runner_factory.py`)**:
   - **`AgyCliRunner`** (`name = "agy"`, binario configurable, por defecto `"agy"`):
     - Modo escritura (`read_only=False`): `agy -p <prompt> [--model <model>] --output-format json --print-timeout <timeout_sec>s --dangerously-skip-permissions`.
     - Modo solo lectura (`read_only=True`, Auditor): omite `--dangerously-skip-permissions` y añade `--sandbox` (`agy -p <prompt> [--model <model>] --output-format json --print-timeout <timeout_sec>s --sandbox`).
     - Si `model` es `"default"` o vacío, omite `--model` para delegar en el modelo por defecto del CLI.
     - Parsea la salida JSON real de `agy` extrayendo `response` (o `text`/`output`/`content`), detectando `status == "ERROR"` + `error`, y leyendo `usage.input_tokens`, `usage.output_tokens`, `usage.cache_read_tokens` (con fallback a `cached_tokens`) y `cost_usd`, con degradación segura si la salida no es JSON válido.
   - **`OpenCodeCliRunner`** (`name = "opencode"`, binario configurable, por defecto `"opencode"`):
     - Modo escritura (`read_only=False`): `opencode run --format json --auto [-m <model>] <prompt>`.
     - Modo solo lectura (`read_only=True`, Auditor): omite `--auto`.
     - Si `model` es `"default"` o vacío, omite `-m`.
     - Parsea el stream **NDJSON** de `opencode run --format json`, concatenando eventos `text` (`part.text`) y agregando `part.tokens.input`, `part.tokens.output`, `part.tokens.cache.read` y `part.cost` de los eventos `step_finish` (tolerando líneas no-JSON).
   - **`build_default_runner_registry()`**: construye un `RunnerRegistry` pre-registrado con `"agy"` (`AgyCliRunner`) y `"opencode"` (`OpenCodeCliRunner`).

---

## 2. Fuera de Alcance (Qué NO entra en esta Spec)

- Orquestación del bucle SDD completo (`factory run`, `factory resume`), `SubprocessChecker` (`pytest` / `ruff` / `compass check`) y `RiskGate` sobre `git diff` (`Spec 03: 03-sdd-pipeline-orchestrator`).
- Contenedores Docker ARM64 (`DockerRunner`), `K8sJobRunner` y worker daemon 24/7 (`Fase 2`).
- Llamadas reales a APIs de pago durante `pytest` (los tests de runners usan scripts/comandos stub reales en `tmp_path` o inyección del binario ejecutable, sin consumir cuota real ni red).

---

## 3. Criterios de Aceptación (Requisitos para TDD)

- **CA-1 (Creación y Aislamiento de `git worktree`)**: `GitWorktreeManager.create_worktree` crea un worktree real en `<worktree_base_dir>/<task_id>` sobre la rama `factory/<task_id>` desde `base_ref`. Las modificaciones dentro del worktree no afectan al repositorio principal ni a su rama activa. Si `repo_path` no es un repositorio Git válido o `task_id` es inválido/colisiona, lanza `WorktreeError`.
- **CA-2 (Hook `worktree_setup_cmd` y Rollback Atómico)**: Si `setup_cmd` es `"N/A"` o vacío, no ejecuta ningún comando (`setup_executed=False`). Si `setup_cmd` está definido (p. ej. crear un marcador o `.venv`), lo ejecuta con `cwd=worktree_path` y marca `setup_executed=True`. Si `setup_cmd` devuelve exit code != 0 o excede `setup_timeout_sec`, hace rollback eliminando el worktree y la rama recién creada y lanza `WorktreeSetupError`.
- **CA-3 (Listado y Limpieza de Worktrees)**: `list_worktrees(repo_path)` devuelve los worktrees activos en ramas `factory/*`, y `remove_worktree(repo_path, worktree_path, delete_branch=True|False)` elimina limpiamente el directorio del worktree y, solo cuando `delete_branch=True`, elimina también la rama `factory/<task-id>`.
- **CA-4 (Registro Agnóstico `RunnerRegistry`)**: `RunnerRegistry.resolve_for_role(role, roles_config)` devuelve `(runner, model)` para roles configurados sin que `core/` conozca `AgyCliRunner` ni `OpenCodeCliRunner`. Lanza `UnknownRoleError` si el rol no existe en `roles_config` y `UnknownRunnerError` si el runner referenciado no está registrado. `build_default_runner_registry()` registra `"agy"` y `"opencode"`.
- **CA-5 (`AgyCliRunner` — Construcción de Comandos, Modo Read-Only y Parseo JSON)**: `AgyCliRunner.run(request)` construye exactamente los flags esperados (`--print-timeout <timeout_sec>s`, `--dangerously-skip-permissions` únicamente cuando `read_only=False`, `--sandbox` cuando `read_only=True`; omite `--model` cuando `model == "default"`), ejecuta en `cwd=request.workspace_dir` con `stdin=DEVNULL`, detecta `"status": "ERROR"`, y extrae `output`, `input_tokens`, `output_tokens`, `cache_read_tokens` (como `cached_tokens`) y `cost_usd` desde JSON.
- **CA-6 (`OpenCodeCliRunner` — Construcción de Comandos, Modo Read-Only y Parseo NDJSON)**: `OpenCodeCliRunner.run(request)` construye los flags esperados (`--auto` únicamente cuando `read_only=False`; omite `-m` cuando `model == "default"`), ejecuta en `cwd=request.workspace_dir` con `stdin=DEVNULL` y agrega texto (`part.text`), tokens (`part.tokens.input`, `part.tokens.output`, `part.tokens.cache.read`) y `part.cost` desde un stream NDJSON multi-línea tolerando líneas de ruido no-JSON.
- **CA-7 (Detección de Cooldown `429`, Timeouts y Binario Ausente)**: Ambos runners detectan respuestas de rate limit / cuota agotada (`429`, `RESOURCE_EXHAUSTED`, `quota exceeded`, `window exhausted`) devolviendo `RunStatus.COOLDOWN` con `retry_after_sec` parseado (o fallback configurable); ante expiración de `timeout_sec` devuelven `RunStatus.TIMEOUT` sin colgar el proceso; y ante binario inexistente devuelven `RunStatus.ERROR` (`exit_code=127`) con mensaje claro.

---

## 4. Identificación Preliminar de Seams

1. **Seam 1 (`GitWorktreeManager` sobre repos Git reales en `tmp_path`)**: `create_worktree`, `list_worktrees` y `remove_worktree` ejecutando `git` real en repos temporales (incluyendo `worktree_setup_cmd` exitoso, fallido y timeout con rollback).
2. **Seam 2 (`RunnerRegistry` + `detect_cooldown`)**: resolución pura `Role -> (AgentRunnerPort, model)`, errores `UnknownRoleError`/`UnknownRunnerError`, y parseo determinista de señales `429` / `Retry-After` / duraciones (`s`, `m`, `h`).
3. **Seam 3 (`AgyCliRunner` y `OpenCodeCliRunner` vía binarios stub ejecutables en `tmp_path`)**: ejecución real de `subprocess` contra scripts Python ejecutables en `tmp_path` que simulan `agy` (JSON) y `opencode` (NDJSON), verificando argumentos exactos (`argv`), `cwd`, `read_only`, parseo de tokens/coste, `COOLDOWN`, `TIMEOUT` y binario ausente sin mocks internos del SUT.
