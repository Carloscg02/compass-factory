# Spec 08: Aislamiento Fuerte por Turno con `DockerAgentRunner` (`08-docker-agent-runner`)

**Estado**: Implementado y Auditado (APPROVED)  
**Fase**: Fase 3 — Seguridad Operativa, Paralelismo Seguro y Extensibilidad Abierta (primer bloque de la Fase 3 según `docs/PRODUCT_INTENT.md`, Decisión 9).  
**Base de Diseño**: `docs/RESEARCH_NOTES.md` (benchmarks ARM64 con `ubuntu:24.04`, usuario no-root `uid=1000`, patrón de volúmenes controlados) y `docs/brain/architecture.md` (Reglas 1–7).

---

## 1. Alcance Funcional

Implementar aislamiento fuerte por turno de ejecución de agentes CLI mediante un adaptador genérico basado en el patrón **Decorator** (`DockerAgentRunner`), controlado declarativamente desde `factory.yaml` (`docker.enabled`). Cada turno agéntico que se ejecute con Docker habilitado correrá en un contenedor efímero endurecido (`--rm`), sin privilegios elevados, con recursos acotados, sin acceso a secretos de control del orquestador ni al socket de Docker del host, y con soporte transparente para `git worktree`.

El alcance incluye:

1. **Configuración tipada y validación estricta (`docker` en `FactoryConfig`)**:
   - Nuevos modelos de dominio inmutables (`DockerMountSpec`, `DockerRunnerConfig`) acoplados a `FactoryConfig.docker`.
   - Carga en cascada y validación de invariantes de seguridad desde `factory.yaml` en `CascadeConfigLoader`.
   - Fallback nativo retrocompatible cuando `docker.enabled` es `false` (comportamiento por defecto).

2. **Contrato genérico de runners CLI (`CliAgentRunnerProtocol`) y `DockerAgentRunner`**:
   - Estandarización del puerto/contrato de runners CLI existentes (`AgyCliRunner`, `OpenCodeCliRunner`) exponiendo públicamente `parse_stdout(stdout: str) -> ParsedCliPayload` y `default_cooldown_sec` junto a `name`, `build_command(request)` y `run(request)`.
   - Garantía arquitectónica (Regla 7 — Extensibilidad Abierta): `DockerAgentRunner` envuelve cualquier implementación de `CliAgentRunnerProtocol` sin acoplarse a proveedores específicos, habilitando aislamiento automático para runners futuros (p. ej. Claude Code, Codex CLI) sin reescribir la capa Docker.
   - Ejecución en contenedor efímero por turno con nombre determinista/trazable (`--name compass-turn-<uuid12>`), montaje `:ro` real para turnos `read_only=True` y `:rw` para implementación, resolución del directorio común Git (`resolve_git_common_dir`) para que `git status` / `git diff` funcionen dentro de un `git worktree`, filtrado estricto de variables sensibles/secretos, y limpieza forzada (`docker rm -f`) si el subproceso agota el timeout.

3. **Integración en `RunnerRegistry` y `cli.py`**:
   - Envoltura condicional de runners en `build_default_runner_registry(..., docker_config=...)` cuando `docker_config.enabled` es `True`.
   - Conexión desde `_build_orchestrator`, `telegram_command` y visualización operativa en `_render_config_tables`.

4. **Imagen base reproducible multi-arquitectura (`docker/Dockerfile.runner`)**:
   - Definición declarativa de imagen compatible con `linux/arm64` y `linux/amd64` basada en `ubuntu:24.04`, con Python 3.12+, `git`, `pytest`, `ruff`, usuario no-root configurable y soporte para runtimes CLI (`agy`, `opencode`), libre de secretos y libre de rutas o credenciales personales (Regla 4).

---

## 2. Fuera de Alcance (Non-Goals)

Queda explícitamente fuera de esta Spec 08:

- Sincronización previa automática con remoto (`git fetch origin`), cola de dependencias entre tareas (`depends_on_task_id`), auto-rebase ante conflictos de PR o comando de limpieza `factory prune` (corresponden a **Spec 09**).
- Motor declarativo genérico de workflows/metodologías ni soporte para proveedores adicionales (`claude`, `codex`) como adaptadores concretos (corresponden a specs posteriores de la Fase 3).
- Loop de validación con Playwright/Chromium y captura multimedia por Telegram (corresponde a **Spec 11**).
- Despliegue operativo directo sobre el VPS real (instalación de Docker Engine en el host, systemd, build/push de imagen en servidor remoto): se ejecutará como rollout operativo posterior tras aprobar e integrar Spec 08, nunca dentro de los tests unitarios ni en el código fuente.
- Contenedores daemon persistentes o reutilizados entre múltiples turnos (cada turno debe nacer limpio y morir al terminar).

---

## 3. Criterios de Aceptación (`CA-1` a `CA-5`)

### `CA-1` — Configuración `docker` y Validación de Seguridad en Carga
- **Dado** un `factory.yaml` válido sin sección `docker` o con `docker.enabled: false`, **cuando** `load_factory_config(...)` construye `FactoryConfig`, **entonces** `cfg.docker.enabled` es `False` con valores por defecto seguros (`network="bridge"`, `memory_limit="2g"`, `cpus=1.0`, `pids_limit=256`, `workdir_container="/workspace"`, `remove_container=True`, `cleanup_timeout_sec=5`).
- **Dado** un `factory.yaml` inválido en `docker`, **cuando** intenta establecer `cpus <= 0`, `pids_limit < 16`, `cleanup_timeout_sec <= 0`, `image` vacío con `enabled: true`, `extra_mounts` con rutas vacías/relativas inválidas, cualquier montaje que referencie `docker.sock`, o `env_passthrough` que incluya variables de control/secretos en denylist (`COMPASS_TELEGRAM_BOT_TOKEN`, `TELEGRAM_BOT_TOKEN`, `GH_TOKEN`, `GITHUB_TOKEN`) o archivos `.env`, **entonces** `CascadeConfigLoader` lanza `ConfigLoadError` descriptivo en tiempo de carga.

### `CA-2` — Contrato Genérico `CliAgentRunnerProtocol` y Patrón Decorator
- **Dado** `AgyCliRunner` y `OpenCodeCliRunner`, **cuando** se inspeccionan contra `CliAgentRunnerProtocol`, **entonces** ambos implementan `name`, `default_cooldown_sec`, `build_command(request)`, `parse_stdout(stdout)` y `run(request)` conservando exactamente su comportamiento nativo existente.
- **Dado** cualquier runner que cumpla `CliAgentRunnerProtocol` (real o stub genérico de un futuro proveedor) envuelto por `DockerAgentRunner`, **cuando** se invoca `run(request)`, **entonces** `DockerAgentRunner` reescribe `workspace_dir` al directorio dentro del contenedor (`workdir_container`), delega en `inner.build_command(...)` para construir el comando del agente interno, interpreta el resultado con `inner.parse_stdout(...)` y `detect_cooldown(...)`, y devuelve un `RunResult` homogéneo (`COMPLETED`, `COOLDOWN`, `TIMEOUT`, `FAILED`).

### `CA-3` — Aislamiento Fuerte por Turno, Worktrees Git, Filtrado de Secretos y Limpieza en Timeout
- **Dado** un turno ejecutado mediante `DockerAgentRunner`, **cuando** se construye el subproceso `docker run`, **entonces** incluye obligatoriamente:
  - `--rm` (cuando `remove_container=True`) y `--name compass-turn-<uuid12>`.
  - Endurecimiento de privilegios: `--cap-drop=ALL`, `--security-opt no-new-privileges:true`, `--user <uid>:<gid>` (explícito en config o UID/GID del proceso actual).
  - Límites de recursos y red: `--memory <memory_limit>`, `--cpus <cpus>`, `--pids-limit <pids_limit>`, `--network <network>`, `--workdir <workdir_container>`.
  - Montaje de `request.workspace_dir` en `<workdir_container>:ro` cuando `request.read_only=True` y `<workdir_container>:rw` cuando `request.read_only=False`.
- **Dado** un `request.workspace_dir` que es un `git worktree` (su entrada `.git` es un fichero con `gitdir: ...` apuntando al repositorio principal), **cuando** `DockerAgentRunner` prepara los montajes, **entonces** `resolve_git_common_dir(request.workspace_dir)` localiza el directorio `.git` común del repositorio padre y lo monta en la misma ruta absoluta dentro del contenedor (`:ro` si `read_only=True`, `:rw` si `read_only=False`), sin exponer otros worktrees hermanos ni archivos `.env` ni `docker.sock`.
- **Dado** un entorno del proceso padre que contiene `COMPASS_TELEGRAM_BOT_TOKEN`, `TELEGRAM_BOT_TOKEN`, `GH_TOKEN` o `GITHUB_TOKEN`, **cuando** `DockerAgentRunner` construye los flags `-e` para el contenedor, **entonces** bloquea todas las variables de la denylist aunque existan en `os.environ` o intenten colarse, filtrando también montajes prohibidos (`docker.sock`, `.env`).
- **Dado** que `execute_subprocess` devuelve `timed_out=True`, **cuando** `DockerAgentRunner.run` procesa el fallo por timeout, **entonces** invoca una limpieza best-effort `docker rm -f <container_name>` acotada por `cleanup_timeout_sec` y retorna `RunResult(status=RunStatus.TIMEOUT, ...)` sin propagar excepciones de limpieza ni dejar contenedores huérfanos.

### `CA-4` — Cableado en `RunnerRegistry` y `cli.py`
- **Dado** `build_default_runner_registry(..., docker_config=cfg.docker)`:
  - Si `docker_config is None` o `docker_config.enabled is False`, registra `AgyCliRunner` y `OpenCodeCliRunner` nativos.
  - Si `docker_config.enabled is True`, registra cada runner envuelto en `DockerAgentRunner`, preservando sus claves (`"agy"`, `"opencode"`).
- **Dado** el arranque de `Orchestrator` (`_build_orchestrator`) o del daemon Telegram (`telegram_command`) en `src/compass_factory/cli.py`, **cuando** se construye el registro de runners, **entonces** propaga `cfg.docker`, y `_render_config_tables` muestra la configuración efectiva de `docker` (estado habilitado/nativo, imagen, red y límites) sin filtrar secretos ni hardcodear rutas personales.

### `CA-5` — Imagen Reproducible `docker/Dockerfile.runner`
- **Dado** `docker/Dockerfile.runner`, **cuando** se valida su estructura estática (sin requerir daemon Docker en tests unitarios), **entonces** define base `ubuntu:24.04`, instalación de Python 3.12+, `git`, `pytest` y `ruff`, configuración de usuario no-root (`USER` no-root / `UID` configurable), directorio de trabajo `/workspace`, compatibilidad multi-arch (`TARGETARCH`), ausencia total de secretos/tokens/rutas personales (`Zero Personal Hardcoding`) y soporte de instalación reproducible de runtimes CLI (`agy`, `opencode`).

---

## 4. Identificación Preliminar de Seams

Cada bloque vertical se diseña alrededor de seams públicos verificables mediante mocks/fakes deterministas (sin depender de un daemon Docker real en la suite unitaria, preservando velocidad y portabilidad):

1. **Seam 1 — Esquema y Validación de Configuración Docker (`tests/test_docker_config.py`)**:
   - `DockerMountSpec`, `DockerRunnerConfig`, `FactoryConfig.docker` y `CascadeConfigLoader` (`load_factory_config`).
2. **Seam 2 — Protocolo CLI y Decorador `DockerAgentRunner` (`tests/test_docker_agent_runner.py`)**:
   - `CliAgentRunnerProtocol` en `AgyCliRunner` / `OpenCodeCliRunner`, resolución de worktrees (`resolve_git_common_dir`), construcción de comando `docker run`, denylist de secretos/sockets, montaje `:ro` vs `:rw`, y limpieza `docker rm -f` tras timeout.
3. **Seam 3 — Fábrica de Runners y Cableado CLI (`tests/test_docker_registry_and_cli.py`)**:
   - `build_default_runner_registry(..., docker_config=...)`, `_build_orchestrator`, `telegram_command` y `_render_config_tables` en `src/compass_factory/cli.py`.
4. **Seam 4 — Contrato Estático de `docker/Dockerfile.runner` (`tests/test_dockerfile_runner.py`)**:
   - Verificación estructural de `docker/Dockerfile.runner` (base `ubuntu:24.04`, usuario no-root, herramientas Python/test/lint, ausencia de `.env`/tokens/hardcoding personal).
