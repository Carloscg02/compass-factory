# Plan Técnico — Spec 16: `DockerChecker` y Verificación Aislada (`16-isolated-docker-verify`)

**Spec**: [spec.md](spec.md)  
**Estado**: Consensuado (SDD)

---

## 1. Alineación Arquitectónica y Puertas de Gobernanza

- **Arquitectura Hexagonal (`docs/brain/architecture.md`)**:
  - **Dominio (`core/models.py`, `core/orchestrator.py`)**: `VerifyDockerConfig` (dataclass inmutable) y extensión menor de `DockerRunnerConfig` (`binary`, `docker_host`), sin dependencias de I/O. `SddPipelineOrchestrator` sigue hablando exclusivamente con `DeterministicCheckerPort`, pasando `verify_docker` solo cuando la firma del adaptador lo declara (`inspect.signature`).
  - **Adaptadores (`adapters/`)**:
    - `adapters/config_loader.py`: parseo en cascada y validación de invariantes de seguridad para `verify_docker` y `docker`.
    - `adapters/docker_checker.py`: implementa `DeterministicCheckerPort` como Strategy/Decorator sobre `SubprocessChecker`, reutilizando los helpers de seguridad y worktrees de `docker_runner.py` (`SECRET_ENV_DENYLIST`, `is_forbidden_mount_path`, `is_valid_seccomp_profile`, `resolve_git_common_dir`, `_resolve_effective_user`) y la resolución/formateo de `subprocess_checker.py` (`_resolve_command`, `_format_failure_summary`).
    - `adapters/docker_runner.py`: paridad con `config.binary` y `config.docker_host`.
  - **CLI (`cli.py`)**: `_build_orchestrator` cablea `DockerChecker(default_config=cfg.verify_docker)` y `_render_config_tables` expone `verify_docker.*`.
- **ADR Gate (`docs/brain/decisions/index.md`)**:
  - Revisado contra `0001-initial-architecture.md`, `0002-factory-architecture-and-pipeline.md` y `0003-control-center-pwa-and-multimedia-evidence.md`.
  - Sigue exactamente el patrón Strategy/Decorator y puertos hexagonales ya establecido en Spec 08 (`DockerAgentRunner`) y preserva íntegro el flujo de staging/recolección multimedia de Spec 13 (`COMPASS_ARTIFACTS_DIR` + `LocalArtifactStore`). No contradice ningún ADR ni requiere ADR previo nuevo.
- **UI/Frontend Gate**:
  - `N/A` — No modifica `web/` ni crea componentes UI visuales. Solo amplía la tabla informativa CLI en `_render_config_tables`.
- **Zero Personal Hardcoding (Regla 4)**:
  - Prohibido hardcodear rutas `/home/<usuario>`, sockets concretos (`/run/user/1002/...`) o nombres de repos en `src/`, `tests/` o `docker/Dockerfile.verify`. Toda configuración de `docker_host`, `image` o `binary` entra por `factory.yaml`.

---

## 2. Arquitectura de Seguridad Consensuada en la VPS ARM64

Tras evaluar el entorno real en `80.225.189.17` (`Ubuntu 22.04`, kernel `6.8.0-1059-oracle`, `unprivileged_userns_clone=1`, `apparmor_restrict_unprivileged_userns=0`, `/etc/subuid` con `factory:231072:65536`) se consensuó la **Opción A — Docker Rootless dedicado para `factory`**:

1. **Aislamiento de daemon respecto a `arrendis`**:
   - Sacar al usuario `factory` del grupo `docker` raíz (`gpasswd -d factory docker`), eliminando todo acceso de `compass-worker` a `/var/run/docker.sock` y a los contenedores de producción (`arrendis-backend-1`, `arrendis-caddy-1`).
   - Ejecutar `dockerd-rootless` bajo `factory` (`systemd --user` + `loginctl enable-linger factory`) escuchando en `unix:///run/user/<uid>/docker.sock`.
   - Declarar `docker.docker_host` y `verify_docker.docker_host` en `/home/factory/factory.yaml`.
2. **Defensa en profundidad dentro del contenedor de verificación**:
   - `network: "none"` por defecto en `verify_docker` para evitar exfiltración o dependencias ocultas de red durante tests/lint/E2E locales.
   - `--cap-drop=ALL`, `--security-opt no-new-privileges:true`, `--user <uid:gid>`, `--memory`, `--cpus`, `--pids-limit`, `--shm-size 512m` (necesario para Chromium/Playwright).
   - `DOCKER_HOST` se inyecta **solo** en el subproceso CLI del host que habla con el daemon, jamás dentro del contenedor (`-e`).
   - El código bajo prueba nunca ve `.env*`, `docker.sock` ni variables de `SECRET_ENV_DENYLIST`.

---

## 3. Diseño Detallado por Componente

### 3.1. `core/models.py` & `adapters/config_loader.py`
- Añadir `binary: str = "docker"` y `docker_host: str | None = None` a `DockerRunnerConfig`.
- Añadir `VerifyDockerConfig` a `core/models.py` y `verify_docker: VerifyDockerConfig = field(default_factory=VerifyDockerConfig)` a `FactoryConfig`.
- Extraer validaciones y parseo compartido en `config_loader.py` para las propiedades comunes entre `DockerRunnerConfig` y `VerifyDockerConfig` (`cpus`, `pids_limit`, `cleanup_timeout_sec`, `workdir_container`, `extra_mounts`, `env_passthrough`, `seccomp_profile`, `binary`, `docker_host`), evitando duplicación.

### 3.2. `adapters/docker_runner.py`
- `DockerAgentRunner.__init__(self, inner, config, docker_binary: str | None = None)` resuelve `self._docker_binary = docker_binary if docker_binary is not None else config.binary`.
- Helper `_host_docker_env()` que devuelve `{"DOCKER_HOST": self._config.docker_host}` si está definido y `None` en caso contrario; se pasa como `env_overrides` en `execute_subprocess` tanto en `run()` como en `_cleanup_container()`.

### 3.3. `adapters/docker_checker.py`
- `DockerChecker` implementa `DeterministicCheckerPort`:
  - `run_commands(workspace_dir, commands, command_config, timeout_sec, extra_env=None, verify_docker=None) -> StageCheckReport`.
  - Toma `effective_cfg = verify_docker if verify_docker is not None else self._default_config`.
  - Si `not effective_cfg.enabled`, delega en `self._fallback.run_commands(...)` (`SubprocessChecker`).
  - Cuando `effective_cfg.enabled` es `True`:
    - Resuelve cada entrada con `_resolve_command` (saltando vacías/`N/A`).
    - Construye el comando endurecido (`build_docker_command`):
      - `-v <host_workspace>:<workdir_container>:rw`
      - Si `resolve_git_common_dir(workspace_dir)` devuelve ruta válida y no prohibida: `-v <common_dir>:<common_dir>:ro`.
      - Si `COMPASS_ARTIFACTS_DIR` está en `extra_env` y pasa `is_forbidden_mount_path(...) == False`: `-v <staging_dir>:<artifacts_container_dir>:rw` y `-e COMPASS_ARTIFACTS_DIR=<artifacts_container_dir>`.
      - Resto de `env_passthrough` + `extra_env` filtrando `SECRET_ENV_DENYLIST` y evitando duplicar `COMPASS_ARTIFACTS_DIR` o filtrar `DOCKER_HOST`.
      - Ejecuta `<image> sh -c <resolved_cmd>`.
    - Pasa `env_overrides={"DOCKER_HOST": effective_cfg.docker_host}` al subproceso CLI del host cuando `docker_host` está configurado.
    - Si `outcome.timed_out`, ejecuta `<binary> rm -f <container_name>` best-effort.
    - Construye `CommandCheckResult` y `StageCheckReport` reutilizando `_format_failure_summary`.

### 3.4. `core/orchestrator.py` & `cli.py`
- `_run_checker_commands` detecta mediante `inspect.signature` los parámetros opcionales aceptados por `self._checker.run_commands` (`extra_env`, `verify_docker`) y los envía cuando correspondan.
- `_run_enabled_command_checks` pasa a usar `self._run_checker_commands`.
- `_run_command_stage` asigna `runner="docker_checker" if config.verify_docker.enabled else "subprocess_checker"`.
- `cli.py`: `_build_orchestrator` usa `DockerChecker(default_config=cfg.verify_docker)` y `_render_config_tables` muestra `verify_docker.*`.

### 3.5. `docker/Dockerfile.verify`
- Basado en `ubuntu:24.04` con `ARG TARGETARCH=""`.
- Instala dependencias del sistema + Python 3 (`/opt/verify-venv` con `pytest`, `ruff`, `httpx`, `fastapi`, `uvicorn`, `pyyaml`, `typer`, `rich`) + hook `INSTALL_COMPASS`/`COMPASS_INSTALL_CMD`.
- Instala Node.js 22 multi-arch (`amd64`/`arm64`) y Playwright Chromium en `PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright` cuando `INSTALL_PLAYWRIGHT=true` (+ directorio `/opt/web-node-modules` reutilizable offline).
- Crea usuario no-root configurable (`RUNNER_UID`/`RUNNER_GID`/`RUNNER_USER`), `WORKDIR /workspace`, `USER ${RUNNER_USER}`.

---

## 4. Seams bajo Prueba

- `tests/test_verify_docker_config.py` (`CascadeConfigLoader`, `VerifyDockerConfig`, `DockerRunnerConfig`)
- `tests/test_docker_agent_runner.py` (`DockerAgentRunner` con `binary` y `docker_host`)
- `tests/test_docker_checker.py` (`DockerChecker`, fallback, worktrees, `COMPASS_ARTIFACTS_DIR`, secretos, timeout)
- `tests/test_docker_verify_wiring.py` (`SddPipelineOrchestrator`, `cli._build_orchestrator`, `cli._render_config_tables`)
- `tests/test_dockerfile_verify.py` (validación estática multi-arch, seguridad y cero hardcoding de `docker/Dockerfile.verify`)
