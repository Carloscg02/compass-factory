# Módulo Vertical: `docker-agent-runner` (`Spec 08`)

> **Spec de referencia**: [`specs/08-docker-agent-runner/spec.md`](../../../specs/08-docker-agent-runner/spec.md)  
> **Estado**: Implementado, verificado (`197 passed` totales, validado en vivo sobre VPS ARM64) y auditado (`VERDICT: APPROVED`).

---

## 1. Capacidad Funcional
Aislamiento fuerte por turno de ejecución de agentes CLI mediante el patrón **Decorator** (`DockerAgentRunner`), activado declarativamente desde `factory.yaml` (`docker.enabled: true`) con fallback nativo retrocompatible cuando `docker.enabled: false`. Cada turno se ejecuta en un contenedor efímero (`--rm`, `--name compass-turn-<uuid12>`) sin privilegios elevados (`--cap-drop=ALL`, `--security-opt no-new-privileges:true`, `--user`), con límites de recursos (`--memory`, `--cpus`, `--pids-limit`), montaje `:ro` real para turnos de solo lectura y `:rw` para implementación, soporte transparente de `git worktree` (`resolve_git_common_dir`), filtrado *defense-in-depth* contra secretos y sockets prohibidos (`docker.sock`, `.env`), limpieza forzada `docker rm -f` ante timeout, y compatibilidad genérica con cualquier runner futuro que implemente `CliAgentRunnerProtocol` (**Regla 7**).

---

## 2. Corte Vertical (Dominio → Adaptadores → CLI → Imagen)

1. **Dominio puro (`src/compass_factory/core/`)**:
   - [`models.py`](../../../src/compass_factory/core/models.py): añade `DockerMountSpec`, `DockerRunnerConfig` (incluyendo `seccomp_profile: str | None = None`) y `FactoryConfig.docker`.
2. **Adaptadores (`src/compass_factory/adapters/`)**:
   - [`config_loader.py`](../../../src/compass_factory/adapters/config_loader.py): `_parse_docker` en cascada y `_validate_docker_config` (`cpus > 0`, `pids_limit >= 16`, `cleanup_timeout_sec > 0`, `image` obligatorio si `enabled=True`, rechazo de `docker.sock`, `.env`/`.env.*`, variables secretas en denylist y validación de `seccomp_profile`).
   - [`runner_common.py`](../../../src/compass_factory/adapters/runner_common.py): define `@runtime_checkable class CliAgentRunnerProtocol(Protocol)` y unifica la conversión de resultados mediante `normalize_subprocess_outcome`.
   - [`agy_runner.py`](../../../src/compass_factory/adapters/agy_runner.py) y [`opencode_runner.py`](../../../src/compass_factory/adapters/opencode_runner.py): exponen `default_cooldown_sec` y `parse_stdout`.
   - [`docker_runner.py`](../../../src/compass_factory/adapters/docker_runner.py): implementa `SECRET_ENV_DENYLIST`, `is_forbidden_mount_path`, `is_valid_seccomp_profile`, `resolve_git_common_dir` y `DockerAgentRunner` (incluyendo `--security-opt seccomp=...` opcional, reescritura `workspace_dir -> workdir_container` y limpieza `docker rm -f` en timeout).
   - [`runner_factory.py`](../../../src/compass_factory/adapters/runner_factory.py): `build_default_runner_registry(..., docker_config=..., docker_binary=...)` envuelve runners cuando `docker_config.enabled` es `True`.
3. **CLI (`src/compass_factory/cli.py`)**:
   - [`cli.py`](../../../src/compass_factory/cli.py): propaga `cfg.docker` en `_build_orchestrator` y `telegram_command`, y renderiza el estado `docker.*` en `_render_config_tables`.
4. **Imagen Multi-Arch (`docker/`)**:
   - [`Dockerfile.runner`](../../../docker/Dockerfile.runner): `FROM ubuntu:24.04` (compatible con `docker build` legacy y `buildx`, `ARG TARGETARCH=""`), Python 3.12+ en venv `/opt/compass-venv`, `git`, `pytest`, `ruff`, usuario no-root configurable (`RUNNER_UID`/`RUNNER_GID`/`RUNNER_USER`) con directorios XDG pre-creados (`.local/share`, `.local/state`, `.config`, `.cache`), `WORKDIR /workspace` y hooks parametrizados para `opencode` y `agy`.

---

## 3. Suite de Pruebas (`tests/`)
- `tests/test_docker_config.py` (29 casos: defaults, cascada YAML, `seccomp_profile` y rechazos de seguridad en `CascadeConfigLoader`).
- `tests/test_docker_agent_runner.py` (6 casos: `CliAgentRunnerProtocol` con `AgyCliRunner`/`OpenCodeCliRunner`/runner futuro genérico, hardening flags, `seccomp_profile`, `:ro`/`:rw`, worktree `commondir`, denylist en runtime y `docker rm -f` en timeout).
- `tests/test_docker_registry_and_cli.py` (3 casos: fallback nativo, wrapping condicional y propagación en `_build_orchestrator`/`telegram_command`/`_render_config_tables`).
- `tests/test_dockerfile_runner.py` (1 caso: validación estática multi-arch, no-root y ausencia de secretos/hardcoding en `docker/Dockerfile.runner`).

## Spec 20 · Codex en Docker rootless
El paquete completo ARM64 incluye los ejecutables auxiliares que requiere Codex. Ver [instalación y montajes](../../DEPLOYMENT.md#codex-en-docker-arm64). Con `docker.codex_rootless_setfcap` global y usuario interno `0:0`, DockerAgentRunner verifica `name=rootless` mediante docker info antes de añadir SETFCAP al contenedor de Codex. Si no puede confirmarlo devuelve error 125. Los demás runners y DockerChecker conservan sus permisos anteriores. Cobertura en test_docker_config y test_docker_agent_runner.

## Comprobación previa del entorno Docker

Con `docker.enabled: true`, [`runner_factory.py`](../../../src/compass_factory/adapters/runner_factory.py) envuelve cada runner en una subclase de `DockerAgentRunner` que responde a `check_available` ([puerto opcional](worktree-and-agent-runners.md#comprobación-previa-de-agentes)).

1. Consulta `docker info` en el daemon configurado (`docker_host` y entorno del host). Si el daemon no responde en 10 s, la tarea no se inicia.
2. Arranca el ejecutable del agente con `--help` en un contenedor efímero `compass-preflight-<uuid12>`, con los mismos endurecimientos que un turno y un directorio temporal montado sin escritura. Si no responde en 10 s, lo elimina con `docker rm -f`.

No envía prompt ni modelo, así que no consume llamadas. Al ser subclases, las comprobaciones `isinstance` sobre `DockerAgentRunner` y su `inner` siguen siendo válidas. Pruebas en `tests/test_agent_preflight.py` con un ejecutable `docker` simulado.
