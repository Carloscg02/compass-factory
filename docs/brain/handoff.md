# Handoff del Proyecto: `compass-factory`

- **Estado Actual**: **Spec 16 (`16-isolated-docker-verify`) COMPLETADA y AUDITADA (`VERDICT: APPROVED`)**. `pytest`: `401 passed`, `ruff check`: OK, `compass check`: OK.
- **Ultima Tarea**: Implementación de verificación aislada en contenedores efímeros (`DockerChecker` + `VerifyDockerConfig` + `docker/Dockerfile.verify` multi-arch Python/Node 22/Playwright) y soporte `binary`/`docker_host` en `DockerAgentRunner` y `DockerChecker`:
  - `DockerChecker` (`adapters/docker_checker.py`) implementa `DeterministicCheckerPort` como Strategy/Decorator sobre `SubprocessChecker`, con override por repo, `--cap-drop=ALL`, `--network none`, `--shm-size`, montaje `:ro` de worktree `commondir`, limpieza `rm -f` en timeout y reescritura `COMPASS_ARTIFACTS_DIR` compatible con Spec 13/14.
  - `DOCKER_HOST` se inyecta únicamente en el subproceso host (nunca en `-e` dentro del contenedor) para aislar Docker Rootless bajo `factory` en la VPS ARM64.
- **Siguiente Paso**:
  1. Validar en vivo la ejecución de una tarea completa sobre `compass-factory` en la VPS ARM64 con `verify_docker` + Docker Rootless dedicado.
  2. Ejecutar el **rename mecánico del paquete Python (`compass-factory` → `kband-factory` / `kband`)** alineado con la PWA `kband`.
  3. Rebuild limpio de `web/dist` (`npm --prefix web run build`) sin `_kitchen` cuando toque tocar `web/`.
- **Hallazgos Menores No Bloqueantes de Auditoría**: `[NIT]` consolidar `_cleanup_container` entre `DockerAgentRunner`/`DockerChecker` y validar path absoluto runtime en `artifacts_container_dir`.
- **Bloqueos Activos**: Ninguno.
