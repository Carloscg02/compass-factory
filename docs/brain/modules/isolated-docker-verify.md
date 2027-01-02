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

## Comprobación previa de Factory

Antes de gastar cuota tras cambiar la imagen, la versión o las dependencias, ejecuta desde el checkout de confianza de Factory `bash scripts/check_factory_verify.sh IMAGEN` con el Docker rootless del operador. Este control de operación es manual y usa HEAD. No incluye cambios locales. Canaliza el archivo de Git a un contenedor efímero sin red, sin credenciales ni montajes. Comprueba la recogida de pytest, un cliente MCP real, Compass y el arranque de Chromium. Si falla, corrige el entorno antes de encolar. Sigue siendo necesario ejecutar la suite de la revisión candidata.

La imagen específica para trabajar sobre Factory requiere Harness, los paquetes web del lockfile y Chromium compatible con Playwright. La receta genérica admite instaladores opcionales. No sustituir a ciegas una imagen ya equipada por la construcción genérica. La spec 80 añade MCP y pytest-xdist a la receta y contrasta la lista con los grupos dev y web. La imagen de verificación y el servicio de kband se actualizan por vías distintas.

Para reproducir la capa probada, partir del identificador inmutable de la imagen equipada del operador. Construir con una etiqueta nueva y contexto vacío. Confirmar primero que su usuario original es compass.

```dockerfile
FROM compass-factory-verify:latest
USER root
RUN /opt/verify-venv/bin/python -m pip install --no-cache-dir 'mcp==2.4.1' 'pytest-xdist>=3.6.0' && /opt/verify-venv/bin/python -m pip check
USER compass
RUN python -c "from mcp.server.mcpserver import Context, MCPServer"
```

Para activar, exigir aprobación de la revisión y de la sustitución de imagen, CI verde y cola libre. Guardar la imagen anterior por ID con una etiqueta de vuelta atrás. Comprobar la candidata por ID contra la revisión autorizada, cambiar la etiqueta de trabajo y verificar de nuevo. Si falla, restaurar la etiqueta anterior y detener los lanzamientos. Una actualización de Git por sí sola deja intacta la imagen. No cambiar topes, configuración ni reservar llamadas durante este control.

### Cuando no se pueden recoger las pruebas

Solo se interrumpe el retorno al constructor si el único comando fallido es pytest con salida 2, todos los errores de recogida coinciden por archivo y paquete en la base aislada y las dependencias figuran en el mismo pyproject.toml sin modificar. El contraste usa los archivos fallidos. Los módulos propios sin declarar, otros fallos y los informes ambiguos mantienen el flujo normal. El recibo nuevo conserva la salida 2, queda fallido y se identifica como entorno en el Hilo y el informe. Para una tarea nueva detenida así, corregir el entorno y reintentar desde la comprobación. La auditoría sigue siendo obligatoria. Los recibos antiguos conservan su interpretación original.

### Ejecución paralela en VPS (Spec 96)

En el VPS ARM ampliado (2 OCPU / 12 GB RAM), `verify` ejecuta la suite en paralelo dejando margen a `kband`, `kband-chat` y Telegram:

- **Configuración efectiva** (`CascadeConfigLoader` como `factory`): `verify_docker.cpus: 1.5` en `/home/factory/factory.yaml` (preservando la edición externa `artifacts.auto_prune_on_complete: True`), `commands.test_cmd: 'PYTHONPATH=src pytest -q -n 2 --dist loadfile'` y `timeouts.command_timeout_sec: 1200` en `/home/factory/repos/compass-factory/factory.yaml`.
- **Backups preservados** (`factory:factory`, `0600`): `/home/factory/factory.yaml.bak-bl-b1fde58679` (global previo) y `/home/factory/compass-factory.factory.yaml.bak-bl-b1fde58679` (repo previo, movido fuera del clon de trabajo para que `scripts/release.py` pueda hacer fast-forward).
- **Mediciones y paridad**: en `sha256:958176ddd4263b10f108552627455be27639e6b363568acf2a97e818e250747e`, `1.0` CPU serie tardó `868.32 s` frente a `561.08 s` (`1.55×`, `189/189` HTTP `200`) con `1.5` CPU y `519.98 s` (`1.67×`, solo `-7.3 %`) con `2.0` CPU (`2722 passed, 103 skipped` en los tres casos). En la imagen activa `sha256:0dc5c505048f...`, la suite limpia dio `2753 passed, 103 skipped` en `545.40 s` (`1200 / 545.40 = 2.200×`).
- **Compatibilidad del motor** ([`base_failure.py`](../../../src/compass_factory/core/base_failure.py), [`criterion_tests.py`](../../../src/compass_factory/core/criterion_tests.py) y [`orchestrator.py`](../../../src/compass_factory/core/orchestrator.py)): `base_command()` conserva `-n` y `--dist <modo>` válidos en el contraste contra base; `ran_every_case(stdout, command="")` rechaza filtros y cortes parciales (en `command` y `PYTEST_ADDOPTS`) antes de acreditar tests parametrizados.
