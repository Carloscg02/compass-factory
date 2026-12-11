# Spec 16: Aislamiento de Verificación en Contenedor con `DockerChecker` (`16-isolated-docker-verify`)

**Estado**: En Implementación (SDD)  
**Fase**: Fase 4 / Endurecimiento de Ejecución — Aislamiento real de dependencias en etapa `verify` / `check`  
**Base de Diseño**: `docs/brain/architecture.md` (Reglas 1–7), `docs/PRIVATE_LOCAL.md` (topología VPS ARM64 y aislamiento de `factory`), Spec 08 (`DockerAgentRunner`) y Spec 13/14 (`COMPASS_ARTIFACTS_DIR` + recolección multimedia).

---

## 1. Contexto y Problema Real

Durante la primera ejecución real en la VPS ARM64 (`factory`), los turnos de agente se ejecutaron aislados con `DockerAgentRunner` (`docker.enabled: true`), pero las etapas deterministas (`verify` / `check` ejecutadas por `SubprocessChecker`) corrieron directamente sobre el entorno del host (`factory`):
- Fallaron por falta de dependencias de desarrollo/proyecto en el host (p. ej. `httpx` de `.[dev]`, `npm`, Node.js, Playwright Chromium o `compass` según repo).
- Obligaban a contaminar manualmente la VPS o el portátil por cada nuevo stack o repositorio gestionado por la fábrica.

Para que cualquier usuario pueda ejecutar `compass-factory` sobre proyectos de cualquier stack sin instalar dependencias en el host:
1. La etapa `verify` / `check` (comandos `test_cmd`, `lint_cmd`, `e2e_cmd`, `compass check`, y re-checks tras resolución de conflictos de merge) debe poder ejecutarse de forma declarativa en contenedores efímeros aislados mediante `DockerChecker`, configurable globalmente y por repositorio (`verify_docker` en `factory.yaml`).
2. Debe ser 100 % compatible con `COMPASS_ARTIFACTS_DIR` y la recolección multimedia de Spec 13/14.
3. Debe soportar de forma declarativa (sin hardcoding) aislamiento real en daemon dedicado (`binary` y `docker_host`) para que en la VPS ARM64 el usuario `factory` opere su propio Docker Rootless (`unix:///run/user/<uid>/docker.sock`) sin pertenecer al grupo `docker` raíz ni compartir socket con servicios coexistentes (`arrendis`).

---

## 2. Fuera de Alcance (Non-Goals)

- Contenedores persistentes de larga vida reutilizados entre múltiples comandos o tareas (cada comando de verificación nace limpio en su propio contenedor efímero `--rm`).
- Gestión automática de ciclo de vida del daemon Docker del host desde Python (la configuración de Docker Rootless en la VPS forma parte del despliegue operativo posterior a la auditoría).
- Modificación de la PWA `web/` o de los flujos de usuario de Spec 15.

---

## 3. Criterios de Aceptación (`CA-1` a `CA-9`)

### `CA-1` — Modelos de Dominio y Defaults Seguros (`core/models.py`)
- **Dado** `FactoryConfig`, **cuando** se inicializa sin configuración explícita, **entonces** expone `verify_docker: VerifyDockerConfig` con defaults seguros y retrocompatibles:
  - `enabled=False`, `image=""`, `binary="docker"`, `docker_host=None`, `network="none"`, `memory_limit="2g"`, `cpus=1.0`, `pids_limit=256`, `shm_size="512m"`, `user=None`, `workdir_container="/workspace"`, `artifacts_container_dir="/compass-artifacts"`, `remove_container=True`, `cleanup_timeout_sec=5`, `seccomp_profile=None`, `extra_mounts=()`, `env_passthrough=()`.
- **Dado** `DockerRunnerConfig`, **entonces** añade `binary: str = "docker"` y `docker_host: str | None = None` manteniendo compatibilidad total con todos los defaults previos.

### `CA-2` — Carga en Cascada y Validación de Seguridad (`adapters/config_loader.py`)
- **Dado** `CascadeConfigLoader` leyendo `factory.yaml` global -> `factory.yaml` de repositorio, **cuando** aparece la sección `verify_docker:` (y/o `docker.binary`, `docker.docker_host`), **entonces** hace merge en cascada por capas sin mutar defaults previos y valida lanzando `ConfigLoadError` ante cualquiera de estos fallos:
  - `enabled=True` con `image` vacío.
  - `binary` vacío o con espacios en blanco; `docker_host` vacío/booleano/no-string si se especifica (no null).
  - `cpus <= 0` o no finito, `pids_limit < 16`, `cleanup_timeout_sec <= 0`, `network` vacío, `memory_limit` vacío, `shm_size` vacío o no-string (cuando no es null).
  - `workdir_container` o `artifacts_container_dir` vacíos o no absolutos POSIX.
  - `extra_mounts` con rutas vacías/relativas o que referencien `docker.sock`, `.env` o `.env.*`.
  - `env_passthrough` con nombres vacíos o secretos en `SECRET_ENV_DENYLIST` (`COMPASS_TELEGRAM_BOT_TOKEN`, `TELEGRAM_BOT_TOKEN`, `GH_TOKEN`, `GITHUB_TOKEN`).
  - `seccomp_profile` distinto de `"unconfined"` o ruta absoluta segura validada con `is_valid_seccomp_profile`.

### `CA-3` — Adaptador `DockerChecker` y Fallback Multi-Repo (`adapters/docker_checker.py`)
- **Dado** `DockerChecker` implementando `DeterministicCheckerPort`, **cuando** `verify_docker.enabled` es `False`, **entonces** delega íntegramente en `SubprocessChecker` (fallback nativo 100 % retrocompatible).
- **Dado** un único `FactoryWorker` atendiendo múltiples repositorios, **cuando** `run_commands(..., verify_docker=cfg.verify_docker)` recibe la configuración efectiva por tarea/repo, **entonces** prevalece el `verify_docker` de esa llamada sobre el `default_config` del adaptador, permitiendo activar/desactivar Docker o usar imágenes distintas por repositorio.

### `CA-4` — Ejecución Endurecida, Worktrees Git, `DOCKER_HOST` y Limpieza en Timeout
- **Dado** `verify_docker.enabled=True`, **cuando** `DockerChecker.run_commands(...)` ejecuta comandos resueltos (omitiendo comandos vacíos o `N/A` mediante `_resolve_command`), **entonces** lanza un contenedor efímero por comando con:
  - `<binary>` (p. ej. `docker` o `podman`), `run`, `--rm` (si `remove_container=True`), `--name compass-verify-<uuid12>`.
  - Endurecimiento: `--cap-drop=ALL`, `--security-opt no-new-privileges:true`, `--security-opt seccomp=<profile>` opcional, `--user <uid:gid>`, `--memory <memory_limit>`, `--cpus <cpus>`, `--pids-limit <pids_limit>`, `--shm-size <shm_size>` (cuando esté definido), `--network <network>`, `--workdir <workdir_container>`.
  - Montaje del workspace: `-v <host_workspace>:<workdir_container>:rw`.
  - Soporte de `git worktree`: si `resolve_git_common_dir(workspace_dir)` devuelve un directorio válido y no prohibido, lo monta como `-v <common_git_dir>:<common_git_dir>:ro`.
  - Comando final `<image> sh -c <resolved_cmd>`.
  - Filtrado de secretos: `SECRET_ENV_DENYLIST` excluido de `env_passthrough` y `extra_env`; montajes prohibidos (`docker.sock`, `.env`, `.env.*`) descartados también en tiempo de ejecución (*defense in depth*).
  - `DOCKER_HOST`: si `docker_host` está configurado, se inyecta **únicamente** en el entorno del subproceso host (`env_overrides={"DOCKER_HOST": ...}`) para el CLI Docker (tanto en `run` como en `rm -f`), **nunca** como `-e DOCKER_HOST=...` dentro del contenedor.
  - Timeout: si `execute_subprocess` expira (`timed_out=True`), ejecuta `<binary> rm -f <container_name>` best-effort y marca el resultado como fallido (`passed=False`).

### `CA-5` — Compatibilidad Multimedia Spec 13/14 (`COMPASS_ARTIFACTS_DIR`)
- **Dado** `extra_env` con `COMPASS_ARTIFACTS_DIR=<host_staging_dir>` (ruta válida y no prohibida), **cuando** `DockerChecker` construye el comando del contenedor, **entonces**:
  - Monta `-v <host_staging_dir>:<artifacts_container_dir>:rw`.
  - Reescribe la variable de entorno dentro del contenedor a `-e COMPASS_ARTIFACTS_DIR=<artifacts_container_dir>`.
  - De este modo cualquier screenshot/vídeo escrito por `e2e_cmd` en `$COMPASS_ARTIFACTS_DIR` o en `scan_dirs` dentro de `/workspace` queda visible en el host y es recolectado por `LocalArtifactStore`.

### `CA-6` — Paridad `binary` y `docker_host` en `DockerAgentRunner` (`adapters/docker_runner.py`)
- **Dado** `DockerAgentRunner` con `DockerRunnerConfig.binary` y `DockerRunnerConfig.docker_host`, **cuando** ejecuta un turno o limpia un contenedor tras timeout, **entonces** usa `config.binary` (respetando un parámetro explícito `docker_binary` si el invocador lo pasa distinto de `None`) y pasa `DOCKER_HOST=config.docker_host` únicamente al subproceso CLI del host, sin exponerlo dentro del contenedor.

### `CA-7` — Cableado en `SddPipelineOrchestrator` y `cli.py`
- **Dado** `SddPipelineOrchestrator`:
  - `_run_checker_commands` inspecciona la firma de `self._checker.run_commands` y pasa `extra_env` y/o `verify_docker=config.verify_docker` solo cuando el adaptador los acepta (compatibilidad con fakes en tests).
  - `_run_enabled_command_checks` (re-checks tras resolver conflictos Git) delega también en `_run_checker_commands` para respetar `verify_docker`.
  - `_run_command_stage` registra `StepRunInput.runner="docker_checker"` si `config.verify_docker.enabled` es `True` y `"subprocess_checker"` en caso contrario.
- **Dado** `src/compass_factory/cli.py`:
  - `_build_orchestrator` instancia `checker=DockerChecker(default_config=cfg.verify_docker)`.
  - `_render_config_tables` muestra `verify_docker.*` (`enabled`, `image`, `binary`, `network`, `memory_limit`, `cpus`, `pids_limit`, `shm_size`, sin secretos).

### `CA-8` — Imagen Multi-Arch Full-Stack `docker/Dockerfile.verify`
- **Dado** `docker/Dockerfile.verify`, **cuando** se valida su estructura estática, **entonces**:
  - Base `ubuntu:24.04` con soporte multi-arch (`ARG TARGETARCH`, `linux/amd64` y `linux/arm64`).
  - Venv Python `/opt/verify-venv` con `pytest`, `ruff`, `httpx`, `fastapi`, `uvicorn`, `pyyaml`, `typer`, `rich` y hook parametrizado `INSTALL_COMPASS` / `COMPASS_INSTALL_CMD`.
  - Node.js 22 + Playwright Chromium (`PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright`, `INSTALL_PLAYWRIGHT=true`) y caché/hook reproducible para `node_modules` web (`/opt/web-node-modules`) sin hardcodear ningún proyecto ni ruta personal.
  - Usuario no-root (`RUNNER_UID`/`RUNNER_GID`/`RUNNER_USER`), `WORKDIR /workspace`, `USER ${RUNNER_USER}` final, y cero secretos, `.env`, `docker.sock` ni rutas `/home/<usuario>`.

### `CA-9` — Suite Completa en Verde
- `pytest`, `ruff check` y `compass check` finalizan con exit code 0 sin regresiones sobre los tests existentes.

---

## 4. Seams de Prueba Identificados

1. `tests/test_verify_docker_config.py` — `VerifyDockerConfig`, `DockerRunnerConfig`, `FactoryConfig.verify_docker`, `CascadeConfigLoader`.
2. `tests/test_docker_agent_runner.py` — `DockerAgentRunner` (`binary`, `docker_host`, aislamiento en subproceso host vs contenedor).
3. `tests/test_docker_checker.py` — `DockerChecker` (fallback, override por llamada, flags de endurecimiento, `--shm-size`, worktree `:ro`, `COMPASS_ARTIFACTS_DIR`, denylist, `DOCKER_HOST`, limpieza `rm -f` en timeout, resumen de fallos).
4. `tests/test_docker_verify_wiring.py` — `SddPipelineOrchestrator` (`_run_checker_commands`, `_run_enabled_command_checks`, `StepRunInput.runner`) y `cli._build_orchestrator` / `_render_config_tables`.
5. `tests/test_dockerfile_verify.py` — contrato estático de `docker/Dockerfile.verify`.
