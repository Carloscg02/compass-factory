# Plan · Spec 21 · CI/CD automático en GitHub Actions hacia la VPS

> Diseño histórico del ensayo. La [entrega vigente](../../deploy/README.md) sustituye la copia por SSH por versiones independientes que el VPS descarga y valida. Las PR ejecutan pruebas sin publicar.

## Alineación de arquitectura y ADR Gate
- **Alineación**: El despliegue automatizado mantiene intactos el motor de `compass-factory`, la PWA (`web/dist`), el servicio systemd y el proxy en la VPS (`docs/brain/architecture.md`).
- **ADR Gate**: Cumple [ADR 0003](../../docs/brain/decisions/0003-control-center-pwa-and-multimedia-evidence.md) compilando `web/dist` en el runner de GitHub Actions (sin requerir Node.js en la VPS) y sincronizando código + artefacto estático hacia `/home/factory/src/compass-factory` separado del clon de trabajo `/home/factory/repos/compass-factory`.

## Costuras públicas bajo prueba (Seams)
1. **Manifiesto de GitHub Actions (`.github/workflows/deploy.yml`)**:
   - Captura disparador (`push` a `master`, sin `pull_request`), `concurrency`, orden de pasos, ausencia de `continue-on-error`/`if: always()` en el build y uso exclusivo de secretos/identidad SSH verificada.
   - No ejecuta runners reales de GitHub Actions.
2. **Script de publicación local (`scripts/deploy_vps.sh`)**:
   - Captura compuerta `web/dist/index.html` previa a red, exclusiones de `rsync`, preservación de estado local de VPS, opciones SSH (`StrictHostKeyChecking=yes`) y detención inmediata ante fallo de `rsync`.
   - Fronteras `ssh` y `rsync` remotas simuladas con shims en `PATH` y directorios temporales.
3. **Script remoto en VPS (`scripts/vps_remote_deploy.sh`)**:
   - Captura propiedad de archivos (`chown`/`find`), sincronización condicional de dependencias (`uv pip install` por hash de `pyproject.toml` con reintento tras fallo), `git pull --ff-only` con detección de árbol sucio incluyendo `--untracked-files=normal` aunque `status.showUntrackedFiles=no`, elevación `sudo -n systemctl` incluso con permisos limitados en `sudoers`, y verificación de salud HTTP (`/api/health`) exigiendo código de salida `0` de `curl`, HTTP `200` y JSON `{"status":"ok"}` dentro del timeout.
   - Fronteras `uv`, `systemctl`, `sudo` y `curl` simuladas con shims o servidores TCP/HTTP locales en `127.0.0.1` según el caso.

## Ensayo aislado

La dirección de salud se declara por instalación mediante DEPLOY_HEALTH_URL. El despliegue de prueba usa directorios propios, DEPLOY_STATE_DIR, DEPLOY_SERVICES y DEPLOY_SYSTEMD_SCOPE=user para reiniciar exclusivamente unidades de usuario. DEPLOY_AS_OWNER=1 delega la escritura y ejecución al propietario cuando la cuenta SSH es distinta y ya dispone de autorización. El SHA del evento se publica en web/dist/revision.txt para comparar la revisión servida con la esperada.
