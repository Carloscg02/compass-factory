# Plan Técnico — Spec 08: `DockerAgentRunner` (`08-docker-agent-runner`)

**Spec**: [spec.md](spec.md)  
**Estado**: Implementado y Auditado (APPROVED)  

---

## 1. Alineación Arquitectónica y Puertas de Gobernanza

- **Arquitectura Hexagonal (`docs/brain/architecture.md`)**:
  - `src/compass_factory/core/models.py`: solo dataclasses inmutables (`DockerMountSpec`, `DockerRunnerConfig`, extensión de `FactoryConfig`), sin dependencias de `subprocess`, red ni Docker SDK.
  - `src/compass_factory/adapters/runner_common.py`: define `@runtime_checkable class CliAgentRunnerProtocol(Protocol)` junto a `ParsedCliPayload` y utilidades compartidas de ejecución/cooldown. Mantener el protocolo junto a `ParsedCliPayload` evita dependencias invertidas del paquete `ports/` sobre tipos de adaptador y permite que cualquier CLI runner futuro quede soportado por `DockerAgentRunner` sin modificar la capa Docker (**Regla 7 — Extensibilidad Abierta**).
  - `src/compass_factory/adapters/docker_runner.py`: nuevo adaptador decorador (`DockerAgentRunner`) y resolvedor puro de worktrees (`resolve_git_common_dir`).
  - `src/compass_factory/adapters/runner_factory.py` y `src/compass_factory/cli.py`: cableado por inyección de dependencias (`docker_config=cfg.docker`) manteniendo fallback nativo cuando `docker.enabled` es `False`.
- **ADR Gate (`docs/brain/decisions/index.md`)**:
  - Evaluado contra `0001-initial-architecture.md` (Arquitectura Hexagonal, worktrees Git, runners CLI) y `0002-factory-architecture-and-pipeline.md` (orquestación por turno y enrutamiento por rol).
  - El diseño introduce un adaptador decorador opcional en `adapters/` sin alterar el modelo de turnos por worktree ni la interfaz `RunnerRegistry`. No rompe ADRs vigentes ni requiere un ADR adicional previo.
- **UI/Frontend Gate**:
  - `N/A` — No se crea ni modifica interfaz web (`HTML/CSS/JS/React/Vue/Svelte`). Solo se amplía `_render_config_tables` en terminal CLI (`Rich`).
- **Zero Personal Hardcoding (`Regla 4`)**:
  - Ni el código, ni `docker/Dockerfile.runner`, ni los tests ni los defaults contendrán rutas personales (p. ej. `/home/<usuario>`), IPs de servidor ni tokens reales.

---

## 2. Diseño Detallado por Componente

### 2.1. Modelos y Carga Declarativa (`core/models.py` + `adapters/config_loader.py`)

En `src/compass_factory/core/models.py`:

```python
@dataclass(frozen=True, slots=True)
class DockerMountSpec:
    source: str
    target: str
    read_only: bool = False


@dataclass(frozen=True, slots=True)
class DockerRunnerConfig:
    enabled: bool = False
    image: str = "compass-factory-runner:latest"
    network: str = "bridge"
    memory_limit: str = "2g"
    cpus: float = 1.0
    pids_limit: int = 256
    user: str | None = None
    workdir_container: str = "/workspace"
    remove_container: bool = True
    cleanup_timeout_sec: int = 5
    extra_mounts: tuple[DockerMountSpec, ...] = ()
    env_passthrough: tuple[str, ...] = ()
```

En `FactoryConfig`: añadir `docker: DockerRunnerConfig = field(default_factory=DockerRunnerConfig)`.

En `src/compass_factory/adapters/config_loader.py`:
- Parsear la clave opcional `docker:` en `_apply_yaml_layer` soportando listas de dicts en `extra_mounts` y listas de strings en `env_passthrough`, fusionando capas sin mutar defaults.
- Validaciones en `_validate_docker_config(...)` lanzando `ConfigLoadError`:
  1. `cpus <= 0` -> error.
  2. `pids_limit < 16` -> error.
  3. `cleanup_timeout_sec <= 0` -> error.
  4. `enabled is True` con `image.strip() == ""` -> error.
  5. `workdir_container` vacío o no absoluto -> error.
  6. Cada `DockerMountSpec` en `extra_mounts`: `source` o `target` vacío -> error; `target` no absoluto -> error; cualquier referencia a `docker.sock` o rutas terminadas/segmentadas en `.env` (`.env`, `.env.*`) en `source` o `target` -> error.
  7. Cada variable en `env_passthrough`: nombre vacío o incluido en la denylist de secretos (`COMPASS_TELEGRAM_BOT_TOKEN`, `TELEGRAM_BOT_TOKEN`, `GH_TOKEN`, `GITHUB_TOKEN`, o variantes equivalentes normalizadas) -> error.

### 2.2. Contrato `CliAgentRunnerProtocol` (`runner_common.py`, `agy_runner.py`, `opencode_runner.py`)

En `src/compass_factory/adapters/runner_common.py`:
- Definir `@runtime_checkable class CliAgentRunnerProtocol(Protocol)` con:
  - `name: str` (atributo/propiedad)
  - `default_cooldown_sec: int` (atributo/propiedad)
  - `def build_command(self, request: RunRequest) -> list[str]: ...`
  - `def parse_stdout(self, stdout: str) -> ParsedCliPayload: ...`
  - `def run(self, request: RunRequest) -> RunResult: ...`

En `src/compass_factory/adapters/agy_runner.py` y `src/compass_factory/adapters/opencode_runner.py`:
- Exponer `default_cooldown_sec` como propiedad (`@property def default_cooldown_sec(self) -> int: return self._default_cooldown_sec`).
- Exponer `parse_stdout(self, stdout: str) -> ParsedCliPayload` delegando en `_parse_agy_stdout` y `_parse_opencode_ndjson` respectivamente.
- Refactorizar internamente si conviene para evitar duplicar lógica de parseo, manteniendo intactos el formato de salida, cooldowns y resultados nativos.

### 2.3. Adaptador Decorador `DockerAgentRunner` (`adapters/docker_runner.py`)

Componentes principales:

1. **Constantes de Seguridad (Defense in Depth)**:
   - `SECRET_ENV_DENYLIST: frozenset[str] = frozenset({"COMPASS_TELEGRAM_BOT_TOKEN", "TELEGRAM_BOT_TOKEN", "GH_TOKEN", "GITHUB_TOKEN"})`
   - `_FORBIDDEN_PATH_NAMES`: rechazo en tiempo de construcción de flags de cualquier montaje que apunte a `docker.sock` o archivos `.env` / `.env.*`, incluso si un `DockerRunnerConfig` se construyó programáticamente saltándose `CascadeConfigLoader`.

2. **Resolución de Worktree Git (`resolve_git_common_dir(workspace_dir: Path) -> Path | None`)**:
   - Comprueba `dot_git = workspace_dir / ".git"`.
   - Si no existe o ya es un directorio (`.git/` dentro del propio workspace), devuelve `None` (no hace falta montaje externo adicional porque ya está dentro de `/workspace`).
   - Si `dot_git` es un fichero regular, lee la línea `gitdir: <target>`.
   - Resuelve `<gitdir>` (si es relativo, respecto a `workspace_dir`).
   - Si `<gitdir>/commondir` existe (estándar de `git worktree`), lee su contenido y resuelve la ruta relativa a `<gitdir>` para obtener el `.git` común del repositorio padre.
   - Si no existe `commondir` pero `<gitdir>` sigue el patrón `.../.git/worktrees/<name>`, toma `<gitdir>.parent.parent`.
   - Devuelve el `Path.resolve()` del common dir solo si existe y difiere (queda fuera) de `workspace_dir.resolve()`. En cualquier otro caso devuelve `None`.

3. **Construcción del Comando `docker run`**:
   - Nombre de contenedor único por turno: `f"compass-turn-{uuid.uuid4().hex[:12]}"`.
   - User efectivo: `config.user` si no es `None`, o `f"{os.getuid()}:{os.getgid()}"` (fallback seguro si `getuid` no aplicase).
   - Flags fijos de endurecimiento:
     - `["docker", "run"]` (o `[self._docker_binary, "run"]`)
     - `["--rm"]` si `config.remove_container`
     - `["--name", container_name]`
     - `["--cap-drop=ALL", "--security-opt", "no-new-privileges:true"]`
     - `["--memory", config.memory_limit, "--cpus", str(config.cpus), "--pids-limit", str(config.pids_limit)]`
     - `["--network", config.network, "--user", effective_user, "--workdir", config.workdir_container]`
   - Montajes (`-v`):
     - Workspace: `f"{request.workspace_dir}:{config.workdir_container}:{mode}"` donde `mode = "ro" if request.read_only else "rw"`.
     - Common Git dir (si `resolve_git_common_dir` devuelve ruta fuera de `workspace_dir`): `f"{common_git_dir}:{common_git_dir}:{mode}"` con el mismo `mode` (`ro` si `read_only=True`, `rw` si `read_only=False`) para que `git status`/`git diff` lean referencias y objetos sin exponer otros worktrees.
     - `extra_mounts` filtrados contra montajes prohibidos (`docker.sock`, `.env`).
   - Variables de entorno (`-e`):
     - Parte de `_build_execution_env(request)` + variables explícitas en `config.env_passthrough` presentes en `os.environ`, excluyendo siempre cualquier clave en `SECRET_ENV_DENYLIST` (o coincidente en mayúsculas).
   - Imagen y comando del runner interno:
     - Crea `container_request = replace(request, workspace_dir=Path(config.workdir_container))` (o equivalente dataclass) para que flags como `--dir` en `OpenCodeCliRunner` apunten a `/workspace` dentro del contenedor.
     - Añade `config.image` seguido de `self._inner.build_command(container_request)`.

4. **Ejecución, Parseo Genérico y Limpieza ante Timeout**:
   - Invoca `execute_subprocess(cmd, cwd=request.workspace_dir, env=host_env, timeout_sec=request.timeout_sec)`.
   - Si `outcome.timed_out`:
     - Ejecuta `_cleanup_container(container_name)` invocando `execute_subprocess([self._docker_binary, "rm", "-f", container_name], cwd=request.workspace_dir, env=host_env, timeout_sec=self._config.cleanup_timeout_sec)` en bloque `try/except Exception` best-effort.
     - Retorna `RunResult(status=RunStatus.TIMEOUT, ...)`.
   - En finalización normal:
     - Evalúa `detect_cooldown(outcome.stdout, outcome.stderr, default_cooldown_sec=self._inner.default_cooldown_sec)`.
     - Si hay cooldown -> `RunStatus.COOLDOWN`.
     - Llama a `self._inner.parse_stdout(outcome.stdout)` para extraer `text`, `session_id`, `cost_usd`, `tokens_used` y errores estructurados.
     - Mapea exit code / error al mismo esquema `RunResult` (`COMPLETED` / `FAILED`) que `run_cli_command` en `runner_common.py` (reutilizando helper compartido en `runner_common.py` para no duplicar lógica de conversión `SubprocessOutcome + ParsedCliPayload -> RunResult`).

### 2.4. Cableado en `runner_factory.py` y `cli.py`

- `src/compass_factory/adapters/runner_factory.py`:
  - `build_default_runner_registry(agy_binary: str = "agy", opencode_binary: str = "opencode", docker_config: DockerRunnerConfig | None = None, docker_binary: str = "docker") -> RunnerRegistry`.
  - Si `docker_config is not None and docker_config.enabled`: envuelve `AgyCliRunner` y `OpenCodeCliRunner` con `DockerAgentRunner(..., config=docker_config, docker_binary=docker_binary)`.
  - Si no: comportamiento idéntico al actual (runners nativos).
- `src/compass_factory/cli.py`:
  - `_build_orchestrator` y `telegram_command`: pasan `docker_config=cfg.docker` a `build_default_runner_registry(...)`.
  - `_render_config_tables`: añade fila/sección de aislamiento Docker (`Enabled`, `Image`, `Network`, `Memory`, `CPUs`, `PIDs Limit`).

### 2.5. Imagen Base Multi-Arch (`docker/Dockerfile.runner`)

- `FROM --platform=$TARGETPLATFORM ubuntu:24.04` con `ARG TARGETARCH`, `ARG RUNNER_UID=1000`, `ARG RUNNER_GID=1000`, `ARG RUNNER_USER=compass`.
- Instalación limpia de `python3`, `python3-pip`, `python3-venv`, `git`, `curl`, `ca-certificates` + limpieza de `/var/lib/apt/lists/*`.
- Entorno Python con `pytest` y `ruff` accesibles en `PATH`.
- Bloques declarativos reproducibles para instalación opcional/parametrizada de runtimes `opencode` y `agy` (sin credenciales ni rutas personales).
- Usuario no-root (`USER ${RUNNER_USER}` o `${RUNNER_UID}:${RUNNER_GID}`), `WORKDIR /workspace`, sin copiar `.env` ni secrets.

---

## 3. Seams de Verificación y Estrategia de Pruebas

Todos los tests unitarios ejecutan sin requerir demonio Docker local (`monkeypatch` / fakes deterministas sobre `execute_subprocess` o runner stubs):

1. **`tests/test_docker_config.py` (CA-1)**:
   - Defaults seguros cuando `docker` falta o `enabled: false`.
   - Carga válida completa con `extra_mounts` y `env_passthrough`.
   - Rechazo con `ConfigLoadError` de `cpus <= 0`, `pids_limit < 16`, `cleanup_timeout_sec <= 0`, `image=""` con `enabled=True`, rutas vacías/no absolutas, `docker.sock`, `.env`, y secretos en denylist (`COMPASS_TELEGRAM_BOT_TOKEN`, `TELEGRAM_BOT_TOKEN`, `GH_TOKEN`, `GITHUB_TOKEN`).
2. **`tests/test_docker_agent_runner.py` (CA-2, CA-3)**:
   - Cumplimiento de `CliAgentRunnerProtocol` por `AgyCliRunner`, `OpenCodeCliRunner` y un runner fake de un futuro proveedor (Regla 7).
   - Verificación exacta de flags Docker de hardening (`--rm`, `--name compass-turn-...`, `--cap-drop=ALL`, `--security-opt no-new-privileges:true`, `--memory`, `--cpus`, `--pids-limit`, `--network`, `--user`, `--workdir`).
   - Montaje `:ro` cuando `read_only=True` y `:rw` cuando `read_only=False`.
   - Resolución de `git worktree` (`.git` fichero con `gitdir:` relativo/absoluto y `commondir`) montando el `.git` común fuera del workspace sin exponer worktrees hermanos, frente a repo normal (`.git/` directorio) que no genera montaje extra.
   - Bloqueo en runtime de variables denylisted en `env_passthrough` / entorno y rechazo de `docker.sock` / `.env` aunque se pasen directo en dataclass.
   - Timeout -> ejecución best-effort de `docker rm -f <container_name>` y retorno de `RunResult(status=RunStatus.TIMEOUT)`.
   - Cooldown y mapeo de `ParsedCliPayload` (`COMPLETED` / `FAILED` / `COOLDOWN`).
3. **`tests/test_docker_registry_and_cli.py` (CA-4)**:
   - `build_default_runner_registry` con `docker_config=None`, `enabled=False` (runners nativos) y `enabled=True` (`DockerAgentRunner`).
   - Cableado de `cfg.docker` desde `_build_orchestrator` y `telegram_command` (con mocks/fakes ligeros).
   - Salida de `_render_config_tables` reflejando estado e imagen/límites Docker sin secretos.
4. **`tests/test_dockerfile_runner.py` (CA-5)**:
   - Lectura y validación estática de `docker/Dockerfile.runner`: base `ubuntu:24.04`, multi-arch (`TARGETPLATFORM`/`TARGETARCH`), `python3`, `git`, `pytest`, `ruff`, usuario no-root (`USER`), `WORKDIR /workspace`, ausencia de tokens, `.env` o rutas personales.

---

## 4. Verificación Final de la Spec

Tras completar todas las tareas TDD en `tasks.md`:
1. `.venv/bin/pytest` -> suite completa en verde sin regresiones.
2. `.venv/bin/ruff check src tests` -> cero errores de estilo/lint.
3. Auditoría independiente (Subagent Auditor read-only) sobre Spec 08 -> veredicto `APPROVED`.
4. Consolidación de `docs/brain/` y evaluación de guía (`mentor-guide`) solo tras aprobación y verificación final.
