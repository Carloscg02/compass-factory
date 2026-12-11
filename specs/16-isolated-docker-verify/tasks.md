# Tasks — Spec 16: Aislamiento de Verificación en Contenedor (`16-isolated-docker-verify`)

**Spec**: [spec.md](spec.md) · **Plan**: [plan.md](plan.md)

---

## Reglas de Ejecución para el Builder Subagent
- Seguir estrictamente el ciclo **RED -> GREEN -> REFACTOR** para cada tarea en orden secuencial.
- Registrar en **Prueba Observada:** el fallo real de RED y la salida exacta tras GREEN/REFACTOR.
- Prohibido hardcodear rutas personales (`/home/<usuario>`), IPs o secretos en código, Dockerfiles o tests (Regla 4).
- Prohibido depender de un daemon Docker real en tests unitarios (usar mocks/fakes y `tmp_path`).
- Mantener funciones pequeñas, reutilizar helpers existentes (`docker_runner.py`, `subprocess_checker.py`, `config_loader.py`) sin duplicar lógica.

---

### [x] T1 — Modelos `VerifyDockerConfig` / `DockerRunnerConfig` y Validación en Cascada (`CA-1`, `CA-2`)
- **Seam de Pruebas**: `tests/test_verify_docker_config.py`
- **Archivos Objetivo**:
  - `src/compass_factory/core/models.py` (`VerifyDockerConfig`, `FactoryConfig.verify_docker`, `DockerRunnerConfig.binary`, `DockerRunnerConfig.docker_host`)
  - `src/compass_factory/adapters/config_loader.py` (`_parse_docker`, `_parse_verify_docker`, validaciones compartidas de seguridad y cascada YAML)
- **Pasos TDD**:
  1. **RED**: Crear `tests/test_verify_docker_config.py` cubriendo:
     - Defaults de `FactoryConfig.verify_docker` y `DockerRunnerConfig` (`binary="docker"`, `docker_host=None`).
     - Merge en cascada global -> repo para `verify_docker` y `docker.binary` / `docker.docker_host`.
     - Rechazos con `ConfigLoadError`: `enabled=True` con `image` vacío, `binary` inválido/vacío/con espacios, `docker_host` vacío/no-string, `cpus <= 0` o no finito, `pids_limit < 16`, `cleanup_timeout_sec <= 0`, `shm_size` vacío, `workdir_container` o `artifacts_container_dir` relativos/vacíos, `extra_mounts` con `docker.sock` o `.env`/`.env.*`, `env_passthrough` con secretos de `SECRET_ENV_DENYLIST`, `seccomp_profile` inválido.
     - Ejecutar `.venv/bin/pytest tests/test_verify_docker_config.py` y confirmar FAIL esperado.
  2. **GREEN**: Implementar modelos y parseo/validación en `models.py` y `config_loader.py`.
  3. **REFACTOR**: Extraer helpers compartidos entre `_parse_docker`/`_validate_docker_config` y `_parse_verify_docker`/`_validate_verify_docker_config` para eliminar duplicación. Confirmar PASS y `ruff check`.
- **Prueba Observada**:
  - RED: `.venv/bin/pytest tests/test_verify_docker_config.py` -> `ImportError: cannot import name 'VerifyDockerConfig' from 'compass_factory.core.models'`.
  - GREEN/REFACTOR: `.venv/bin/pytest tests/test_verify_docker_config.py tests/test_docker_config.py` -> `59 passed in 0.14s`; `.venv/bin/ruff check src tests` -> `All checks passed!`.

---

### [x] T2 — Paridad `binary` y `docker_host` en `DockerAgentRunner` (`CA-6`)
- **Seam de Pruebas**: `tests/test_docker_agent_runner.py`
- **Archivos Objetivo**:
  - `src/compass_factory/adapters/docker_runner.py`
- **Pasos TDD**:
  1. **RED**: Ampliar `tests/test_docker_agent_runner.py` verificando que:
     - `DockerAgentRunner` usa `config.binary` cuando `docker_binary` es `None`, y respeta `docker_binary` explícito si se pasa.
     - `config.docker_host` se pasa como `env_overrides={"DOCKER_HOST": ...}` a `execute_subprocess` tanto en `run()` como en `_cleanup_container()`, sin añadir `-e DOCKER_HOST=...` dentro del contenedor.
     - Confirmar FAIL esperado.
  2. **GREEN**: Actualizar `DockerAgentRunner` en `docker_runner.py`.
  3. **REFACTOR**: Mantener helper limpio y re-ejecutar `pytest` + `ruff`.
- **Prueba Observada**:
  - RED: `.venv/bin/pytest tests/test_docker_agent_runner.py` -> `FAILED tests/test_docker_agent_runner.py::test_docker_runner_binary_and_docker_host_isolation` (`AssertionError: assert 'docker' == 'podman'`, `1 failed, 6 passed in 0.09s`).
  - GREEN/REFACTOR: `.venv/bin/pytest tests/test_docker_agent_runner.py tests/test_docker_registry_and_cli.py` -> `10 passed in 0.30s`; `.venv/bin/ruff check src tests` -> `All checks passed!`.

---

### [x] T3 — Adaptador `DockerChecker` (`CA-3`, `CA-4`, `CA-5`)
- **Seam de Pruebas**: `tests/test_docker_checker.py`
- **Archivos Objetivo**:
  - `src/compass_factory/adapters/docker_checker.py` *(nuevo)*
- **Pasos TDD**:
  1. **RED**: Crear `tests/test_docker_checker.py` cubriendo:
     - Fallback a `SubprocessChecker` cuando `verify_docker.enabled` es `False`.
     - Override por llamada `run_commands(..., verify_docker=...)` sobre `default_config`.
     - Construcción de comando endurecido: `--rm`, `--name compass-verify-<uuid12>`, `--cap-drop=ALL`, `--security-opt no-new-privileges:true`, `--security-opt seccomp=...` opcional, `--user`, `--memory`, `--cpus`, `--pids-limit`, `--shm-size`, `--network`, `--workdir`, `-v workspace:workdir:rw`, `<image> sh -c <cmd>`.
     - Omisión de comandos `N/A` o vacíos via `_resolve_command`.
     - Soporte `git worktree`: montaje `:ro` de `resolve_git_common_dir(workspace_dir)`.
     - Soporte multimedia Spec 13/14: `COMPASS_ARTIFACTS_DIR` en `extra_env` se monta `<host_staging>:<artifacts_container_dir>:rw` y se reescribe `-e COMPASS_ARTIFACTS_DIR=<artifacts_container_dir>`.
     - Filtrado runtime de `SECRET_ENV_DENYLIST` y montajes prohibidos (`docker.sock`, `.env*`).
     - `docker_host` pasado solo a `execute_subprocess(..., env_overrides=...)` en host (run y `rm -f`), nunca como `-e` en contenedor.
     - Limpieza `<binary> rm -f <container_name>` en timeout y formato de `failure_summary`.
     - Confirmar FAIL esperado.
  2. **GREEN**: Implementar `DockerChecker` reutilizando helpers de `docker_runner.py` y `subprocess_checker.py`.
  3. **REFACTOR**: Revisar cohesión de helpers, docstrings y tipado estricto. Confirmar PASS y `ruff`.
- **Prueba Observada**:
  - RED: `.venv/bin/pytest tests/test_docker_checker.py` -> `ModuleNotFoundError: No module named 'compass_factory.adapters.docker_checker'`.
  - GREEN/REFACTOR: `.venv/bin/pytest tests/test_docker_checker.py tests/test_docker_agent_runner.py` -> `11 passed in 0.08s`; `.venv/bin/ruff check src tests` -> `All checks passed!`.

---

### [x] T4 — Cableado en `SddPipelineOrchestrator` y `cli.py` (`CA-7`)
- **Seam de Pruebas**: `tests/test_docker_verify_wiring.py`
- **Archivos Objetivo**:
  - `src/compass_factory/core/orchestrator.py`
  - `src/compass_factory/cli.py`
- **Pasos TDD**:
  1. **RED**: Crear `tests/test_docker_verify_wiring.py` verificando:
     - `_run_checker_commands` pasa `verify_docker=config.verify_docker` cuando el checker lo soporta, sin romper checkers legacy/fakes que solo acepten `(workspace_dir, commands, command_config, timeout_sec[, extra_env])`.
     - `_run_enabled_command_checks` (re-checks de `git_sync`) propaga también `verify_docker` a través de `_run_checker_commands`.
     - `_run_command_stage` registra `StepRunInput.runner == "docker_checker"` si `config.verify_docker.enabled` es `True` y `"subprocess_checker"` si es `False`.
     - `cli._build_orchestrator` instancia `DockerChecker(default_config=cfg.verify_docker)`.
     - `cli._render_config_tables` muestra `verify_docker.*` sin secretos ni rutas personales.
     - Confirmar FAIL esperado.
  2. **GREEN**: Implementar cambios en `orchestrator.py` y `cli.py`.
  3. **REFACTOR**: Confirmar PASS en los tests nuevos y en toda la suite previa de orquestador/CLI.
- **Prueba Observada**:
  - RED: `.venv/bin/pytest tests/test_docker_verify_wiring.py` -> `2 failed in 0.12s` (`AssertionError: assert None == VerifyDockerConfig(...)` y `isinstance(SubprocessChecker(), DockerChecker)`).
  - GREEN/REFACTOR: `.venv/bin/pytest tests/test_docker_verify_wiring.py tests/test_orchestrator*.py tests/test_cli*.py tests/test_docker_registry_and_cli.py` -> `55 passed in 6.83s`; `.venv/bin/ruff check src tests` -> `All checks passed!`.

---

### [x] T5 — Imagen Multi-Arch `docker/Dockerfile.verify` y Validación Estática (`CA-8`)
- **Seam de Pruebas**: `tests/test_dockerfile_verify.py`
- **Archivos Objetivo**:
  - `docker/Dockerfile.verify` *(nuevo)*
- **Pasos TDD**:
  1. **RED**: Crear `tests/test_dockerfile_verify.py` validando:
     - Existencia de `docker/Dockerfile.verify`, base `ubuntu:24.04`, soporte `TARGETARCH`.
     - Venv Python `/opt/verify-venv` con `pytest`, `ruff`, `httpx`, `fastapi`, `uvicorn`, `pyyaml`, `typer`, `rich` y hooks `INSTALL_COMPASS`/`COMPASS_INSTALL_CMD`.
     - Instalación parametrizada de Node 22 + Playwright Chromium (`PLAYWRIGHT_BROWSERS_PATH`, `INSTALL_PLAYWRIGHT`).
     - Usuario no-root (`RUNNER_UID`/`RUNNER_GID`/`RUNNER_USER`), `WORKDIR /workspace`, último `USER` no-root.
     - Ausencia total de `/home/<user>`, `.env`, `docker.sock` y tokens secretos.
     - Confirmar FAIL esperado.
  2. **GREEN**: Crear `docker/Dockerfile.verify` compatible con `linux/amd64` y `linux/arm64`.
  3. **REFACTOR**: Revisar limpieza de capas `apt` / `npm` / `pip` y confirmar PASS.
- **Prueba Observada**:
  - RED: `.venv/bin/pytest tests/test_dockerfile_verify.py` -> `AssertionError: docker/Dockerfile.verify must exist` (`1 failed in 0.03s`).
  - GREEN/REFACTOR: `.venv/bin/pytest tests/test_dockerfile_verify.py tests/test_dockerfile_runner.py` -> `2 passed in 0.02s`; `.venv/bin/ruff check src tests` -> `All checks passed!`.

---

### [x] T6 — Verificación Integral Local (`CA-9`)
- **Comandos**:
  - `.venv/bin/pytest`
  - `.venv/bin/ruff check src tests`
  - `.venv/bin/compass check` (si `compass` está disponible en `.venv/bin` o PATH; si no, verificar equivalente)
- **Prueba Observada**:
  - `.venv/bin/pytest` -> `401 passed, 1 warning in 30.86s` (exit code 0).
  - `.venv/bin/ruff check src tests` -> `All checks passed!` (exit code 0).
  - `compass check` -> `=== COMPASS_CHECK_PASSED ===` (`Archivos del Cerebro: 5/5 presentes`, `Enlaces simbolicos: 5 activos, 0 rotos`, exit code 0).
