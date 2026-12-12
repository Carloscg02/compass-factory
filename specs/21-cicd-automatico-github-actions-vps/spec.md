# 21 · CI/CD automático en GitHub Actions hacia la VPS

> Diseño histórico del ensayo. La [entrega vigente](../../deploy/README.md) sustituye la copia por SSH por versiones independientes que el VPS descarga y valida. Las PR ejecutan pruebas sin publicar.

Tarea `task-e5c1b3b7a6` · [Backlog](../../docs/brain/backlog.md) · [ADR 0003](../../docs/brain/decisions/0003-control-center-pwa-and-multimedia-evidence.md)

## Objetivo y alcance

Cada actualización de `master` debe publicar el código Python y la PWA de la misma revisión. La VPS sirve los estáticos sin Node.js. El directorio de ejecución y el clon que la fábrica usa para trabajar son independientes. La automatización se limita al despliegue y conserva el motor, la interfaz y el proxy actuales.

## Criterios de aceptación

1. **CA-1 · Disparador y compilación.** Un `push` a `master`, incluido el resultado de un merge, activa el workflow. Las demás ramas y la apertura de PR quedan excluidas. El runner ejecuta `npm --prefix web ci && npm --prefix web run build` sobre el SHA del evento. Si falla o falta `web/dist/index.html`, la VPS queda intacta. Los despliegues a la misma VPS no se solapan.
2. **CA-2 · Publicación.** Sincronizar los fuentes de ese SHA y el `web/dist/` recién generado en `/home/factory/src/compass-factory`, propiedad de `factory`. Incluir el bundle aunque Git lo ignore. Excluir `.git`, `node_modules` y entornos locales. Preservar configuración, secretos, SQLite, artefactos y worktrees de la VPS.
3. **CA-3 · Dependencias.** Comparar el contenido de `pyproject.toml` con el de la última instalación satisfactoria. Si cambió o falta referencia, ejecutar tras la copia `uv pip install --python /home/factory/.venv/bin/python -e "/home/factory/src/compass-factory[web]"`. Con contenido idéntico, omitir la instalación. Si falla, el siguiente intento debe repetirla aunque ya se haya copiado el fichero.
4. **CA-4 · Clon de trabajo.** En `/home/factory/repos/compass-factory`, ejecutar `git pull --ff-only origin master` solo en `master` con el árbol limpio, incluidos índice y archivos sin seguimiento. Si hay cambios o está en otra rama, informar de la omisión y continuar sin alterar el clon. Si el pull falla, detener el despliegue sin forzar la actualización.
5. **CA-5 · Reinicio y salud.** Tras los pasos anteriores, reiniciar `compass-serve.service`, `compass-worker.service` y `compass-telegram.service`. Exigir las tres unidades activas y comprobar desde la VPS que la ruta de salud configurada en `DEPLOY_HEALTH_URL` devuelve HTTP 200 y JSON `{"status":"ok"}` dentro de un plazo acotado.
6. **CA-6 · Fallos y trazabilidad.** Usar acceso SSH con identidad del servidor verificada y credenciales externas al repositorio. Registrar SHA, etapa y resultado sin exponer secretos. Ante un error, marcar la ejecución como fallida y detener los pasos posteriores. La omisión prevista en CA-4 es válida.

## Puntos de verificación

- **Workflow y sistema de archivos.** Comprobar filtros de eventos, fallo de compilación, contenido publicado y conservación de datos con directorios temporales.
- **Git y procesos externos.** Usar repositorios temporales reales para avance rápido, cambios locales y divergencia. Simular las fronteras SSH, `uv`, systemd y HTTP para verificar orden, reinstalación tras fallo, servicios inactivos y agotamiento del plazo de salud sin acceder a producción.
