# Tasks — Spec 08: `DockerAgentRunner` (`08-docker-agent-runner`)

**Estado**: Implementado y Auditado (APPROVED)  
**Spec**: [spec.md](spec.md) · **Plan**: [plan.md](plan.md)

---

## Reglas de Ejecución para el Builder Subagent
- Seguir estrictamente el ciclo **RED -> GREEN -> REFACTOR** para cada tarea en orden secuencial.
- No dar una tarea por terminada hasta observar el fallo inicial en RED y el verde completo en GREEN/REFACTOR, registrando el resultado real en `Prueba Observada:`.
- Prohibido hardcodear rutas personales o secretos (Regla 4) y prohibido depender de un daemon Docker real en tests unitarios.

---

### [x] Tarea 1 — Modelos `DockerRunnerConfig`/`DockerMountSpec` y Validación en `CascadeConfigLoader` (`CA-1`)
- **Estado**: `[x]` Completada
- **Seam de Pruebas**: `tests/test_docker_config.py`
- **Archivos Objetivo**:
  - `src/compass_factory/core/models.py` (`DockerMountSpec`, `DockerRunnerConfig`, `FactoryConfig.docker`)
  - `src/compass_factory/adapters/config_loader.py` (carga YAML y `_validate_docker_config`)
- **Pasos TDD**:
  1. **RED**: Crear `tests/test_docker_config.py` cubriendo:
     - Defaults de `FactoryConfig.docker` (`enabled=False`, `network="bridge"`, `memory_limit="2g"`, `cpus=1.0`, `pids_limit=256`, `workdir_container="/workspace"`, `remove_container=True`, `cleanup_timeout_sec=5`).
     - Carga válida con `extra_mounts` y `env_passthrough`.
     - Rechazos con `ConfigLoadError`: `cpus <= 0`, `pids_limit < 16`, `cleanup_timeout_sec <= 0`, `image` vacío cuando `enabled=True`, rutas inválidas/relativas en `extra_mounts`, montajes con `docker.sock` o `.env`, y `env_passthrough` con secretos en denylist (`COMPASS_TELEGRAM_BOT_TOKEN`, `TELEGRAM_BOT_TOKEN`, `GH_TOKEN`, `GITHUB_TOKEN`).
     - Ejecutar `.venv/bin/pytest tests/test_docker_config.py` y confirmar FAIL esperado.
  2. **GREEN**: Implementar `DockerMountSpec`, `DockerRunnerConfig`, `FactoryConfig.docker` y el parsing/validación en `config_loader.py`. Confirmar PASS en `tests/test_docker_config.py`.
  3. **REFACTOR**: Revisar helper de validación para evitar condicionales duplicados y re-ejecutar `pytest` + `ruff`.
- **Prueba Observada**: `RED: ImportError cannot import name 'DockerMountSpec' from 'compass_factory.core.models' (exit 2). GREEN/REFACTOR: .venv/bin/pytest tests/test_docker_config.py -> 24 passed in 0.16s; .venv/bin/ruff check src tests -> All checks passed!`

---

### [x] Tarea 2 — `CliAgentRunnerProtocol`, `DockerAgentRunner`, Worktrees Git y Limpieza en Timeout (`CA-2`, `CA-3`)
- **Estado**: `[x]` Completada
- **Seam de Pruebas**: `tests/test_docker_agent_runner.py`
- **Archivos Objetivo**:
  - `src/compass_factory/adapters/runner_common.py` (`CliAgentRunnerProtocol` + helper reutilizable de conversión a `RunResult` si aplica)
  - `src/compass_factory/adapters/agy_runner.py` (`default_cooldown_sec`, `parse_stdout`)
  - `src/compass_factory/adapters/opencode_runner.py` (`default_cooldown_sec`, `parse_stdout`)
  - `src/compass_factory/adapters/docker_runner.py` (`resolve_git_common_dir`, `DockerAgentRunner`)
- **Pasos TDD**:
  1. **RED**: Crear `tests/test_docker_agent_runner.py` cubriendo:
     - Cumplimiento `isinstance(..., CliAgentRunnerProtocol)` para `AgyCliRunner`, `OpenCodeCliRunner` y un runner fake genérico de un futuro proveedor (Regla 7).
     - Generación exacta del comando `docker run`: `--rm`, `--name compass-turn-<uuid12>`, `--cap-drop=ALL`, `--security-opt no-new-privileges:true`, `--memory`, `--cpus`, `--pids-limit`, `--network`, `--user`, `--workdir`, reescritura de `workspace_dir` a `workdir_container` para `inner.build_command`.
     - Montajes `:ro` en `read_only=True` y `:rw` en `read_only=False`.
     - `resolve_git_common_dir`: worktree real simulado (`.git` archivo con `gitdir:` + `commondir` o patrón `worktrees/`) monta common `.git` fuera del workspace respetando `:ro`/`:rw`; repo estándar con `.git/` directorio no añade montaje extra.
     - Bloqueo runtime de denylist de secretos (`COMPASS_TELEGRAM_BOT_TOKEN`, `TELEGRAM_BOT_TOKEN`, `GH_TOKEN`, `GITHUB_TOKEN`) y de montajes prohibidos (`docker.sock`, `.env`).
     - Timeout (`timed_out=True`) ejecuta `docker rm -f <container_name>` best-effort y retorna `RunStatus.TIMEOUT`; parseo correcto en `COMPLETED`, `COOLDOWN` y `FAILED`.
     - Ejecutar `.venv/bin/pytest tests/test_docker_agent_runner.py` y confirmar FAIL esperado.
  2. **GREEN**: Estandarizar `CliAgentRunnerProtocol` en `runner_common.py`, exponer `default_cooldown_sec` y `parse_stdout` en `AgyCliRunner` y `OpenCodeCliRunner`, e implementar `docker_runner.py`. Confirmar PASS en `tests/test_docker_agent_runner.py`.
  3. **REFACTOR**: Unificar la conversión `SubprocessOutcome + ParsedCliPayload -> RunResult` entre `run_cli_command` y `DockerAgentRunner` sin duplicación y confirmar `pytest` en verde.
- **Prueba Observada**: `RED: ModuleNotFoundError No module named 'compass_factory.adapters.docker_runner' (exit 2). GREEN/REFACTOR: .venv/bin/pytest tests/test_docker_agent_runner.py tests/test_docker_config.py tests/test_agy_runner.py tests/test_opencode_runner.py tests/test_runner_registry.py -> 48 passed in 3.57s (test_docker_agent_runner.py: 5 passed); .venv/bin/ruff check src tests -> All checks passed!`

---

### [x] Tarea 3 — Cableado en `RunnerRegistry` y `cli.py` + Fallback Nativo (`CA-4`)
- **Estado**: `[x]` Completada
- **Seam de Pruebas**: `tests/test_docker_registry_and_cli.py`
- **Archivos Objetivo**:
  - `src/compass_factory/adapters/runner_factory.py` (`build_default_runner_registry(..., docker_config=...)`)
  - `src/compass_factory/cli.py` (`_build_orchestrator`, `telegram_command`, `_render_config_tables`)
- **Pasos TDD**:
  1. **RED**: Crear `tests/test_docker_registry_and_cli.py` cubriendo:
     - `build_default_runner_registry` con `docker_config=None` y `enabled=False` registra runners nativos (`AgyCliRunner`, `OpenCodeCliRunner`).
     - Con `docker_config.enabled=True`, envuelve `"agy"` y `"opencode"` con `DockerAgentRunner`.
     - `_build_orchestrator` y `telegram_command` propagan `cfg.docker` hacia `build_default_runner_registry`.
     - `_render_config_tables` muestra estado e información operativa Docker sin exponer secretos ni rutas personales.
     - Confirmar FAIL esperado en `.venv/bin/pytest tests/test_docker_registry_and_cli.py`.
  2. **GREEN**: Actualizar `runner_factory.py` y `cli.py`. Confirmar PASS en `tests/test_docker_registry_and_cli.py`.
  3. **REFACTOR**: Revisar firmas y defaults retrocompatibles para no romper tests existentes de CLI/orquestador.
- **Prueba Observada**: `RED: .venv/bin/pytest tests/test_docker_registry_and_cli.py -> 3 failed (TypeError unexpected keyword 'docker_config', AssertionError AgyCliRunner vs DockerAgentRunner, AssertionError 'docker.enabled' missing). GREEN/REFACTOR: .venv/bin/pytest tests/test_docker_registry_and_cli.py tests/test_cli_commands.py tests/test_opencode_runner.py -> 10 passed in 1.43s; .venv/bin/ruff check src tests -> All checks passed!`

---

### [x] Tarea 4 — Imagen Multi-Arch `docker/Dockerfile.runner` y Validación Estática (`CA-5`)
- **Estado**: `[x]` Completada
- **Seam de Pruebas**: `tests/test_dockerfile_runner.py`
- **Archivos Objetivo**:
  - `docker/Dockerfile.runner` *(nuevo)*
- **Pasos TDD**:
  1. **RED**: Crear `tests/test_dockerfile_runner.py` validando la presencia de `docker/Dockerfile.runner` y sus invariantes: `FROM ... ubuntu:24.04`, soporte multi-arch (`TARGETPLATFORM`/`TARGETARCH`), instalación de `python3`, `git`, `pytest`, `ruff`, usuario no-root (`USER`), `WORKDIR /workspace`, parametrización limpia de runtimes CLI (`agy`, `opencode`), y ausencia total de `.env`, tokens o rutas personales. Confirmar FAIL esperado.
  2. **GREEN**: Crear `docker/Dockerfile.runner` limpio, reproducible y compatible con `linux/arm64` y `linux/amd64`. Confirmar PASS en `tests/test_dockerfile_runner.py`.
  3. **REFACTOR**: Ejecutar verificación integral de la spec: `.venv/bin/pytest` y `.venv/bin/ruff check src tests`.
- **Prueba Observada**: `RED: .venv/bin/pytest tests/test_dockerfile_runner.py -> 1 failed (AssertionError: docker/Dockerfile.runner must exist). GREEN: .venv/bin/pytest tests/test_dockerfile_runner.py -> 1 passed in 0.01s. VERIFICACION FINAL: .venv/bin/pytest -> 191 passed in 14.36s; .venv/bin/ruff check src tests -> All checks passed!`
