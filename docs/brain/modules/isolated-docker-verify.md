# Módulo Vertical: `isolated-docker-verify` (`Spec 16`)

> **Spec de referencia**: [`specs/16-isolated-docker-verify/spec.md`](../../../specs/16-isolated-docker-verify/spec.md)  
> **Estado**: Implementado, verificado (`401 passed` totales) y auditado (`VERDICT: APPROVED`).

---

## 1. Capacidad Funcional
Aislamiento real de dependencias y ejecución para la etapa determinista `verify` / `check` (`test_cmd`, `lint_cmd`, `e2e_cmd`, `compass check` y re-checks post-conflicto de `git_sync`) mediante el adaptador `DockerChecker`, configurable globalmente y por repositorio desde `factory.yaml` (`verify_docker:`):

1. **Configuración Declarativa `VerifyDockerConfig` y Soporte `binary` / `docker_host`**:
   - [`models.py`](../../../src/compass_factory/core/models.py): `VerifyDockerConfig` en `FactoryConfig.verify_docker` (`enabled=False`, `network="none"`, `shm_size="512m"`, `artifacts_container_dir="/compass-artifacts"`, `binary="docker"`, `docker_host=None`, etc.) y extensión `binary` / `docker_host` en `DockerRunnerConfig`.
   - [`config_loader.py`](../../../src/compass_factory/adapters/config_loader.py): parseo en cascada y validación compartida (*defense in depth*) contra montajes `docker.sock`/`.env*`, secretos en `SECRET_ENV_DENYLIST`, `seccomp_profile` inválidos y valores fuera de rango.
2. **Adaptador `DockerChecker` (Strategy / Decorator sobre `SubprocessChecker`)**:
   - [`docker_checker.py`](../../../src/compass_factory/adapters/docker_checker.py): implementa `DeterministicCheckerPort` delegando en `SubprocessChecker` cuando `enabled=False`, y soporta override por llamada (`verify_docker=...`) para un `FactoryWorker` multi-repo.
   - Contenedores efímeros endurecidos (`--rm`, `--name compass-verify-<uuid12>`, `--cap-drop=ALL`, `--security-opt no-new-privileges:true`, `--shm-size`, `--network`, `--memory`, `--cpus`, `--pids-limit`, `--user`), montaje `:ro` del `commondir` en `git worktree` y limpieza best-effort `<binary> rm -f` en timeout.
   - Aislamiento de `DOCKER_HOST` en el subproceso host (nunca expuesto dentro del contenedor con `-e`), habilitando Docker Rootless dedicado (`unix:///run/user/<uid>/docker.sock`) sin pertenecer al grupo `docker` raíz.
3. **Compatibilidad Multimedia Spec 13/14 (`COMPASS_ARTIFACTS_DIR`)**:
   - Cuando `extra_env` incluye `COMPASS_ARTIFACTS_DIR` apuntando al directorio `.staging` del host, `DockerChecker` lo monta como `<host_staging>:<artifacts_container_dir>:rw` y reescribe `-e COMPASS_ARTIFACTS_DIR=<artifacts_container_dir>` para que `LocalArtifactStore` recolecte screenshots y vídeos sin cambios.
4. **Paridad `DockerAgentRunner`, Orquestador, CLI e Imagen Multi-Arch**:
   - [`docker_runner.py`](../../../src/compass_factory/adapters/docker_runner.py) y [`runner_factory.py`](../../../src/compass_factory/adapters/runner_factory.py): respetan `DockerRunnerConfig.binary` y `docker_host`.
   - [`orchestrator.py`](../../../src/compass_factory/core/orchestrator.py): `_run_checker_commands` propaga `verify_docker=config.verify_docker` (también en `_run_enabled_command_checks`) con guarda `inspect.signature`; `_run_command_stage` registra `runner="docker_checker"` o `"subprocess_checker"`.
   - [`cli.py`](../../../src/compass_factory/cli.py): `_build_orchestrator` cablea `DockerChecker(default_config=cfg.verify_docker)` y `_render_config_tables` expone `verify_docker.*`.
   - [`docker/Dockerfile.verify`](../../../docker/Dockerfile.verify): imagen multi-arch (`ubuntu:24.04`, `TARGETARCH` `amd64`/`arm64`) no-root con Python 3.12 (`/opt/verify-venv`: `pytest`, `ruff`, `httpx`, `fastapi`, `uvicorn`, `pyyaml`, `typer`, `rich`, hook `COMPASS_INSTALL_CMD`), Node.js 22 y Playwright Chromium (`PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright`).

---

## 2. Suite de Pruebas (`tests/`)
- `tests/test_verify_docker_config.py` (defaults, cascada global/repo y 28 rechazos de seguridad/esquema en `CascadeConfigLoader`).
- `tests/test_docker_agent_runner.py` (paridad `binary` y aislamiento de `DOCKER_HOST` en `DockerAgentRunner`).
- `tests/test_docker_checker.py` (fallback nativo, override multi-repo, flags de endurecimiento, `--shm-size`, worktrees `:ro`, `COMPASS_ARTIFACTS_DIR`, denylist de secretos/montajes, `DOCKER_HOST`, limpieza `rm -f` en timeout y formato de fallos).
- `tests/test_docker_verify_wiring.py` (`SddPipelineOrchestrator`, `cli._build_orchestrator` y `_render_config_tables`).
- `tests/test_dockerfile_verify.py` (contrato estático multi-arch, usuario no-root y cero hardcoding personal en `docker/Dockerfile.verify`).
