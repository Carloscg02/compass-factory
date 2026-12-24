# Entrega de kband en el VPS

Esta instalación sustituye la propuesta inicial de SSH y copia sobre el directorio activo de la [Spec 21](../specs/21-cicd-automatico-github-actions-vps/spec.md). Los scripts de ese ensayo quedan como referencia de laboratorio. No ejecutar `deploy_vps.sh` en la instalación con versiones separadas.

## Responsabilidades

1. [GitHub Actions](../.github/workflows/deploy.yml) prueba Python y la web en PR y en cada push a `master`. Solo para un push publica `kband-ui-<sha>` con el paquete, la revisión y su SHA-256. El indicador verde de Actions confirma la compilación. La activación se comprueba en el VPS.
2. [El temporizador](kband-delivery.timer) revisa `origin/master` aproximadamente cada dos minutos. [El controlador](../scripts/promote.py) serializa las operaciones y ejecuta [el ayudante](../scripts/release.py) como `factory`. Este exige que la ejecución de ese repositorio, workflow, evento, rama y SHA haya terminado con éxito. Un push posterior puede dejar sin desplegar una revisión intermedia.
3. En `~/kband/releases/<sha>` prepara los fuentes del commit, verifica el paquete, registra los hashes de los ficheros web y crea un entorno Python propio con uv. No hace falta Node en el servidor. Las dependencias Python se resuelven al instalar. Fijarlas con un lockfile sigue pendiente.
4. Si hay tareas RUNNING aplaza la entrega. Al detener el worker permite acabar una tarea recién adquirida y vuelve a comprobar cola y SHA. Guarda una copia SQLite validada en `~/kband/snapshots`, cambia atómicamente `~/kband/current` y reinicia web y Telegram. La PWA puede desconectarse unos segundos.
5. Comprueba las unidades por separado, salud, revisión, HTML y contenido de los archivos web servidos por el backend local. Adelanta el clon de trabajo solo si está limpio en master y admite avance rápido, y refresca de forma idempotente y no fatal el backlog SQLite con `factory backlog import --repo ~/repos/compass-factory --db ~/data/factory.db` (respetando tareas activas o sesiones `IN_DISCOVERY` activas). Reactiva el worker y comprueba otra vez. Una rama distinta o cambios locales dejan el clon intacto y generan un aviso. El acceso público y el uso de una sesión real requieren verificación adicional.

## Instalación y mantenimiento

El operador instala copias revisadas de los dos scripts en `/opt/kband-delivery`, propiedad de root, los dos ficheros de unidad en `/etc/systemd/system` y [worker-drain.conf](worker-drain.conf) en `compass-worker.service.d/60-drain.conf`. Los cambios de estos archivos en Git necesitan instalación explícita. Ningún push reemplaza el controlador del sistema. Conservar el Python 3.12 de `/home/factory/.venv` usado por el ayudante. La consulta de Actions utiliza gh y el entorno de servicio ya existente. Mantener el acceso a Git, gh y uv del usuario de servicio.

Configurar en `/etc/kband-delivery.conf` la variable `KBAND_BASE_URL` con el origen HTTP local que realmente escucha, sin sufijo de ruta. Crear una versión inicial `legacy` con `.ready`, `.venv` y `web/dist` apuntando a la instalación previa. El ejecutable `~/.local/bin/factory` apunta a `~/kband/current/.venv/bin/factory` y el servicio web usa `~/kband/current/web/dist`. Usar rutas absolutas en systemd. La base, la configuración, los worktrees y los verificadores viven fuera de las versiones.

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now kband-delivery.timer
sudo systemctl list-timers kband-delivery.timer
sudo journalctl -u kband-delivery.service -n 40 --no-pager
readlink /home/factory/kband/current
git -C /home/factory/repos/compass-factory rev-parse HEAD
```

Para comprobar un despliegue comparar el SHA de `/revision.txt` con el commit de GitHub, revisar `/api/health` y verificar las tres unidades. Revisar espacio periódicamente. La limpieza de versiones, preparaciones incompletas y snapshots es manual. Conservar al menos la versión activa, la anterior, cualquier transición pendiente y los respaldos necesarios.

## Recuperación

La preparación fallida deja el servicio actual intacto. Durante un cambio, el controlador registra `pending` en `/var/lib/kband-delivery`. Si falla la validación intenta recuperar la versión anterior, verifica su servicio y bloquea ese SHA en `blocked`. Si se interrumpe el proceso, la siguiente ejecución intenta la recuperación pendiente. Revisar el diario y publicar una corrección con otro SHA.

Para volver manualmente una versión, comprobar antes que no hay tareas activas ni una entrega en curso y que `previous` es la versión deseada. Pausar el temporizador también evita una nueva entrega mientras se investiga.

```bash
sudo systemctl stop kband-delivery.timer
sudo systemctl is-active kband-delivery.service
sudo cat /var/lib/kband-delivery/previous
sudo bash -c 'set -a; . /etc/kband-delivery.conf; /usr/bin/python3 -I /opt/kband-delivery/promote.py rollback'
sudo journalctl -u kband-delivery.service -n 25 --no-pager
```

El rollback revierte el programa y la web. El clon de trabajo, las tareas y los datos posteriores se conservan. Una migración incompatible exige un plan aparte antes del push. Restaurar SQLite manualmente puede perder escrituras. Tras verificar la recuperación, reanudar con `sudo systemctl start kband-delivery.timer`.

## Chat (opcional)

El chat es un servicio aparte para que una entrega de kband no corte respuestas en curso. Sin él, kband no muestra el espacio Chat. **Ninguna entrega lo instala ni lo actualiza**: es una acción explícita del operador.

1. Instalar `bwrap` y opencode, y crear el usuario de sistema `kbandchat`, sin acceso a los datos de `factory`.
2. Instalar el paquete con el extra `web` en `/opt/kband-chat/venv`, legible por ese usuario.
3. Clonar en `/var/lib/kband-chat/repos` los repositorios que podrá leer. Usar clones limpios: el agente ve todo lo que haya dentro, incluidos los archivos ignorados por Git. Mantenerlos al día es tarea del operador. Cada alias debe ser el mismo que en `web.repos` de kband.
4. Generar un token (`openssl rand -hex 32`) y guardarlo como `COMPASS_CHAT_TOKEN` en `/etc/kband-chat.env`.
5. Revisar e instalar [kband-chat.service](kband-chat.service).
6. Dar a `compass-serve` el mismo `COMPASS_CHAT_TOKEN` y `COMPASS_CHAT_URL=http://127.0.0.1:8788`, y reiniciarlo.

opencode descarga un paquete propio la primera vez y puede ocupar un núcleo y más de 1 GB durante minutos. El servicio lo prepara antes de arrancar si hay `npm`. Si no lo hay, avisa en el diario: copiar entonces la carpeta `opencode-config` desde un equipo con la misma versión.

Para retirarlo, quitar las dos variables de `compass-serve`, reiniciarlo y deshabilitar `kband-chat`. Los hilos están en `/var/lib/kband-chat/data/chat.db`.
