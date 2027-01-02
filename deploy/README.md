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

### Renovar el acceso a GitHub

La entrega, las ramas y las PR usan `GH_TOKEN` de `/home/factory/.env`, un token *fine-grained* que caduca. En [GitHub](https://github.com/settings/personal-access-tokens), «Regenerate token» conserva los permisos y anula el anterior en ese momento. Uno nuevo necesita, en los repositorios de kband, *Contents* y *Pull requests* en escritura y *Actions* en lectura; *Issues* en escritura si se encarga desde issues. Después, desde el ordenador del operador:

```bash
python3 scripts/renew_github_token.py ubuntu@servidor -i ~/.ssh/clave
```

Pide el token sin mostrarlo, prueba en el servidor lo que hace kband con él, dice cuándo caduca y solo lo guarda si todo funciona. No crea ramas ni PR, no reinicia servicios y no toca el temporizador. La entrega lee el token nuevo en su siguiente ciclo; worker, web y Telegram, al reiniciarse, y cada entrega los reinicia. Un ciclo correcto del temporizador no demuestra que el token valga: sin una revisión nueva no lo usa.

## Imagen de verificación con Harness fijado

La revisión desplegada de Factory decide qué commit de `compass-harness` usa la imagen `compass-factory-verify:latest`. La fijación está en `docker/compass-harness.json` del repositorio y la receta fina en `docker/Dockerfile.verify-harness`. Un push a `compass-harness` no cambia nada por sí solo: el cambio llega al actualizar el SHA fijado y entregar esa revisión de Factory.

### Automático frente a manual

- **Automático, con `~/kband/verify-image.json` presente**: en cada `poll`, después de dejar lista la versión y antes de anunciar su SHA, se ejecuta el `scripts/verify_image.py` de esa versión (`prepare`). Si las entradas (SHA fijado, ID de la base y receta fina) ya tienen una imagen validada, se reutiliza sin descargar, construir ni validar. La etiqueta definitiva solo se crea tras superar la comprobación de Factory sin red y la prueba de Harness con el UID/GID reales. Un fallo o interrupción no anuncia el SHA, no detiene servicios y no mueve `latest`; se espera 30 minutos antes de reintentar sin reconstruir la versión de Factory. Al activar una versión, `switch` mueve `latest` mientras el worker está detenido, guarda la activa como `compass-factory-verify:previous` y registra la imagen de cada versión para que el rollback recupere versión e imagen. Los avisos y registros van a `stderr`; `stdout` de `poll` solo contiene el SHA anunciado.
- **Manual**: la primera activación (debajo), actualizar el SHA de Harness, renovar la base, recuperar solo la imagen y desactivar la integración. Parar temporizador y worker antes de cualquier `prepare`/`activate` manual y confirmar que no hay tareas activas ni entrega en curso. `activate` exige el ID de una imagen existente; si el ID no existe o falla el movimiento de `latest`, `latest` sigue apuntando a la imagen anterior. `status` no modifica nada y devuelve `0` si está al día, `3` si hay desfase y `1` si no puede comprobarlo.

Configuración que habilita la integración, como `factory`, modo `0600`:

```json
{
  "docker_host": "unix:///run/user/<uid>/docker.sock",
  "base": "compass-factory-verify-base:latest",
  "image": "compass-factory-verify:latest"
}
```

Las tres claves son obligatorias. Sin el fichero, `release.py` conserva la entrega actual y no ejecuta Docker. Un fichero presente pero inválido detiene la preparación con un error claro. Retirarlo desactiva la integración.

### Primera activación en el servidor (solo con autorización de Carlos)

1. Entregar primero la revisión con la integración deshabilitada (sin `~/kband/verify-image.json`). Comprobar CI, la revisión activa y las tres unidades.
2. Parar el temporizador, esperar a que termine su servicio y confirmar que no hay tareas activas, entrega en curso ni cola pendiente. Detener el worker.

```bash
set -euo pipefail
sudo systemctl stop kband-delivery.timer
deadline=$((SECONDS + 900))
while true; do
  state=$(systemctl show -p ActiveState --value kband-delivery.service)
  case "$state" in
    active|activating|deactivating)
      if (( SECONDS >= deadline )); then
        echo "kband-delivery.service sigue en $state; espera agotada" >&2
        exit 1
      fi
      sleep 1
      ;;
    inactive|failed)
      break
      ;;
    *)
      echo "Estado inesperado: $state" >&2
      exit 1
      ;;
  esac
done
pending_status=0
sudo test -e /var/lib/kband-delivery/pending || pending_status=$?
case "$pending_status" in
  0)
    echo "Hay una entrega pendiente" >&2
    exit 1
    ;;
  1)
    ;;
  *)
    echo "No se pudo comprobar pending (rc=$pending_status)" >&2
    exit 1
    ;;
esac
active_tasks=$(sudo -Hu factory sqlite3 /home/factory/data/factory.db \
  "SELECT status, count(*) FROM tasks WHERE status IN ('RUNNING','QUEUED','AWAITING_APPROVAL','PAUSED_COOLDOWN') GROUP BY status;") || {
  echo "No se pudo consultar la cola de tareas" >&2
  exit 1
}
if [ -n "$active_tasks" ]; then
  echo "Hay tareas activas o en cola; no se detiene el worker:" >&2
  printf '%s\n' "$active_tasks" >&2
  exit 1
fi
sudo systemctl stop compass-worker
```

El bloque anterior aborta si falla alguna orden, si el servicio no sale de `active`/`activating`/`deactivating` antes del límite, si aparece un estado inesperado, si hay una entrega pendiente o si queda cualquier tarea en esos estados; en ese caso no se detiene el worker.

3. Como `factory`, comprobar Docker, Git, `gh`, espacio, acceso al socket y que `verify_docker.image` y `docker_host` coinciden con la futura configuración. Confirmar que `compass check` no usa una ruta ajena a `/opt/verify-venv`.

```bash
uid=$(id -u factory)
export DOCKER_HOST="unix:///run/user/${uid}/docker.sock"
sudo -Hu factory env DOCKER_HOST="$DOCKER_HOST" bash -s <<'EOF'
set -euo pipefail
export PATH="$HOME/.local/bin:$PATH"
docker version
git --version
gh --version
df -h "$HOME"
ls -l "${DOCKER_HOST#unix://}"
docker run --rm --network none --user "$(id -u):$(id -g)" \
  compass-factory-verify:latest bash -ec \
  'command -v compass; /opt/verify-venv/bin/python -c "import compass_harness; print(compass_harness.__file__)"'
EOF
```

4. Anotar el ID, usuario y etiquetas de `latest`; conservarlo como `compass-factory-verify:pre-97` y etiquetarlo como base. No reconstruir Chromium.

```bash
uid=$(id -u factory)
export DOCKER_HOST="unix:///run/user/${uid}/docker.sock"
sudo -Hu factory env DOCKER_HOST="$DOCKER_HOST" bash -s <<'EOF'
set -euo pipefail
export PATH="$HOME/.local/bin:$PATH"
docker image inspect compass-factory-verify:latest \
  --format '{{.Id}} user={{.Config.User}} labels={{json .Config.Labels}}'
docker tag compass-factory-verify:latest compass-factory-verify:pre-97
docker tag compass-factory-verify:latest compass-factory-verify-base:latest
EOF
```

5. Desde `~/kband/current`, preparar dos veces con el mismo resultado (la segunda no debe construir), capturar el ID, activarlo y consultar `status` (debe devolver `0`). Antes, confirmar que el commit de la versión actual está en el clon `~/repos/compass-factory`.

```bash
sudo -Hu factory git -C /home/factory/repos/compass-factory rev-parse HEAD
sudo -Hu factory env DOCKER_HOST="$DOCKER_HOST" bash -c '
  set -euo pipefail
  export PATH="$HOME/.local/bin:$PATH"
  cd /home/factory/kband/current
  revision=$(basename "$(readlink -f /home/factory/kband/current)")
  /home/factory/.venv/bin/python -I scripts/verify_image.py prepare \
    --revision "$revision" --repo /home/factory/repos/compass-factory
'
# Repetir el comando anterior y comprobar que imprime el mismo ID sin línea de build.
image_id=$(sudo -Hu factory env DOCKER_HOST="$DOCKER_HOST" bash -c '
  set -euo pipefail
  export PATH="$HOME/.local/bin:$PATH"
  cd /home/factory/kband/current
  revision=$(basename "$(readlink -f /home/factory/kband/current)")
  /home/factory/.venv/bin/python -I scripts/verify_image.py prepare \
    --revision "$revision" --repo /home/factory/repos/compass-factory
')
sudo -Hu factory env DOCKER_HOST="$DOCKER_HOST" bash -s -- "${image_id}" <<'EOF'
set -euo pipefail
export PATH="$HOME/.local/bin:$PATH"
cd /home/factory/kband/current
image_id=$1
/home/factory/.venv/bin/python -I scripts/verify_image.py activate "$image_id"
/home/factory/.venv/bin/python -I scripts/verify_image.py status
EOF
```

6. Ensayar la vuelta a `pre-97` y el retorno a la imagen validada.

```bash
pre97_id=$(sudo -Hu factory env DOCKER_HOST="$DOCKER_HOST" bash -c '
  set -euo pipefail
  export PATH="$HOME/.local/bin:$PATH"
  docker image inspect compass-factory-verify:pre-97 --format "{{.Id}}"
')
sudo -Hu factory env DOCKER_HOST="$DOCKER_HOST" bash -s -- "$pre97_id" "$image_id" <<'EOF'
set -euo pipefail
export PATH="$HOME/.local/bin:$PATH"
cd /home/factory/kband/current
pre97_id=$1
image_id=$2
active_id() { docker image inspect compass-factory-verify:latest --format '{{.Id}}'; }
test "$(active_id)" = "$image_id"
/home/factory/.venv/bin/python -I scripts/verify_image.py activate "$pre97_id"
test "$(active_id)" = "$pre97_id"
/home/factory/.venv/bin/python -I scripts/verify_image.py status || test $? -eq 3
/home/factory/.venv/bin/python -I scripts/verify_image.py activate "$image_id"
test "$(active_id)" = "$image_id"
/home/factory/.venv/bin/python -I scripts/verify_image.py status
EOF
```

7. Guardar una copia del ayudante instalado, comparar e instalar como root la nueva copia de `release.py` en `/opt/kband-delivery`. No hace falta reemplazar `promote.py` por esta spec.

```bash
sudo cp -a /opt/kband-delivery/release.py /opt/kband-delivery/release.py.pre-97
diff -u /opt/kband-delivery/release.py /home/factory/kband/current/scripts/release.py
sudo install -o root -g root -m 0644 \
  /home/factory/kband/current/scripts/release.py /opt/kband-delivery/release.py
```

8. Crear `~/kband/verify-image.json` como `factory`, modo `0600`, con el socket del usuario real y las tres claves.

```bash
uid=$(id -u factory)
sudo -Hu factory bash -c 'umask 077; cat > /home/factory/kband/verify-image.json' <<JSON
{
  "docker_host": "unix:///run/user/${uid}/docker.sock",
  "base": "compass-factory-verify-base:latest",
  "image": "compass-factory-verify:latest"
}
JSON
sudo chmod 600 /home/factory/kband/verify-image.json
sudo ls -l /home/factory/kband/verify-image.json
```

9. Arrancar worker y temporizador. Revisar el diario, las tres unidades y la siguiente entrega.

```bash
sudo systemctl start compass-worker
sudo systemctl start kband-delivery.timer
sudo systemctl is-active compass-worker compass-serve compass-telegram
sudo systemctl list-timers kband-delivery.timer
sudo journalctl -u kband-delivery.service -n 50 --no-pager
```

**Condiciones de parada**: si `prepare` falla o se agota el tiempo, no se anuncia el SHA y la imagen activa, la anterior y la base quedan intactas; revisar el diario y no arrancar el temporizador hasta aclararlo. Si `status` devuelve `1`, Docker o la base no responden. Si devuelve `3`, hay desfase de entradas o SHA activo. No mover `latest` con el worker en marcha. Un fallo de Docker al avanzar a una versión nueva impide activarla; durante un retorno a una versión que ya sirvió se recupera la versión con un aviso de desfase de imagen.

### Actualizar Harness, base o recuperar

**Actualizar Harness**: cambiar `sha` en `docker/compass-harness.json`, revisar el diff entre commits, pasar CI y entregar Factory. La siguiente entrega construye y valida la imagen nueva; no tocar el SHA sin revisión.

**Actualizar la base**: construir una imagen base nueva con otra etiqueta usando `docker/Dockerfile.verify` (`INSTALL_COMPASS=false`), validarla, parar entregas, conservar la base anterior y mover después la etiqueta `compass-factory-verify-base:latest`. Un cambio de base se aplica en la siguiente entrega o con `prepare` y `activate` manuales; las imágenes derivadas antiguas no se reutilizan porque las entradas incluyen el ID de la base.

**Recuperar versión e imagen**: el rollback normal de `promote.py` recupera versión e imagen, también cuando la versión anterior es previa a esta spec. Para recuperar solo la imagen: parar temporizador y worker, activar el ID anterior con `verify_image.py activate`, consultar `status` y reanudar servicios. Para desactivar la integración: renombrar `~/kband/verify-image.json` (por ejemplo a `verify-image.json.disabled`), y si procede restaurar la copia de `/opt/kband-delivery/release.py.pre-97`. Conservar las imágenes activa, anterior, base y `pre-97` hasta que Carlos autorice retirarlas; la limpieza de imágenes finas antiguas es manual.

## Recuperación

La preparación fallida deja el servicio actual intacto. Durante un cambio, el controlador registra `pending` en `/var/lib/kband-delivery`. Si falla la validación intenta recuperar la versión anterior, verifica su servicio y bloquea ese SHA en `blocked`. Si se interrumpe el proceso, la siguiente ejecución intenta la recuperación pendiente. Revisar el diario y publicar una corrección con otro SHA. Si una interrupción deja un enlace temporal `~/kband/.next-*` antes de reemplazar `current`, el siguiente `switch` lo limpia; también puede retirarse a mano tras confirmar que `current` apunta a la versión esperada.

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

El chat es un servicio aparte para que una entrega de kband no corte respuestas en curso. Sin él, kband no muestra el espacio Chat. **Ninguna entrega lo instala ni lo actualiza**: lo hace el operador con [chat.sh](chat.sh), que no toca el worker, la base de tareas, el proxy ni el firewall.

Copiar a `/opt/kband-chat`, todo propiedad de root: el guion, las tres unidades `kband-chat*` de esta carpeta y los binarios `bin/uv` y `bin/opencode` de la arquitectura del servidor. Si no hay `npm`, copiar también `opencode-config`: la carpeta de configuración de opencode con `@opencode-ai/plugin` ya instalado en la misma versión. Sin ella, opencode lo descarga la primera vez y puede ocupar un núcleo y más de 1 GB durante minutos.

```bash
sudo bash /opt/kband-chat/chat.sh check
```

```bash
sudo bash /opt/kband-chat/chat.sh install <url-de-kband> <commit> <alias>=<url-del-repositorio>
```

```bash
sudo bash /opt/kband-chat/chat.sh on
```

- `check` solo mira. `install` deja el chat en marcha dentro del servidor sin cambiar kband. Repetirlo con otro commit lo actualiza y corta la respuesta en curso; si la versión nueva no arranca, sigue la anterior. Para actualizar también el guion o las unidades hay que copiarlos de nuevo. Si se corta la conexión, la instalación se para y se puede repetir; `Ctrl-C` espera a que acabe la descarga en curso.
- `on` reinicia la web de kband unos segundos, no el worker. Si no arranca con el chat, o si el guion se corta, lo deshace. `off` lo oculta y lo para. Los dos usan el cerrojo de la entrega automática: esperan a la que esté en curso y ninguna empieza mientras tanto.
- `remove` retira el servicio y conserva la cuenta y los datos de `/var/lib/kband-chat`, con los hilos. `remove --with-threads` los borra también. En los dos casos queda lo copiado en `/opt/kband-chat`.

### Codex, Claude y Antigravity en el chat (opcional)

Usan la cuenta y la cuota de quien los conecta. No contestan hasta que se cumplen las tres cosas.

1. **El programa oficial**, sin modificar y para la arquitectura del servidor, propiedad de root. El chat ofrece los que encuentra al arrancar (`sudo systemctl restart kband-chat`):

| Agente | Qué copiar en `/opt/kband-chat/agents/` | Ocupa |
|---|---|---|
| Claude | `claude/claude`, el ejecutable del paquete npm `@anthropic-ai/claude-code-linux-arm64` | 350 MB |
| Antigravity | `agy/agy`, el ejecutable de su instalador | 350 MB |
| Codex | `codex/`, con lo que deja la orden de abajo y un ejecutable `node` 22 o posterior dentro si el servidor no lo tiene | 435 MB |

```bash
npm install --prefix codex --ignore-scripts --cpu=arm64 --os=linux --libc=glibc @agentclientprotocol/codex-acp@2.18.0
```

2. **La cuenta**, una sola vez y desde el móvil: Chat → Hilo nuevo → Tus agentes. kband enseña la página del proveedor; no ve ni guarda la contraseña. Sin navegador, `sudo bash /opt/kband-chat/chat.sh login codex`, o `login claude` para usar una clave de API en vez de la suscripción. Es una cuenta aparte de la que use la fábrica.

3. **Un tope, si se quiere**: sin configurar nada, los mensajes solo gastan de la cuenta de cada agente. `budget.chat_calls`, en la configuración global de kband, pone un máximo al mes y los cuenta junto a las llamadas de la fábrica. El primer mensaje del mes lo fija; para ampliarlo después: `factory budget-grant chat-AAAA-MM --extra N --decision <motivo> --db <factory.db>`.

La cuenta queda en los datos del chat, en la carpeta de su agente (`/var/lib/kband-chat/data/<agente>-home`), que solo ve ese agente. Se quita desde el mismo sitio, con «Desconectar». Los proveedores permiten el uso propio y corriente de su programa ([Claude](https://code.claude.com/docs/en/legal-and-compliance), [Antigravity](https://antigravity.google/terms)): no se debe compartir una cuenta ni ofrecer este acceso a otras personas.

### Cambiar código desde el chat

Se permite en cada hilo («Permiso»). El agente trabaja en una copia de `/var/lib/kband-chat/data/work`, que se borra al descartar los cambios o el hilo; con menos de 2 GB libres no empieza ninguna. Al aceptar, **kband** abre el PR con su propio acceso a GitHub (`gh` y `git` del usuario de `compass-serve`), que necesita poder subir ramas a ese repositorio.

Los agentes encuentran lo que haya instalado en el servidor, más `uv` y `node` si están en `/opt/kband-chat/bin`. Si solo está el `node` de Codex, basta con enlazarlo:

```bash
sudo ln -s ../agents/codex/node /opt/kband-chat/bin/node
```

### Repositorios del chat

- **Cada alias debe ser el mismo que en `web.repos` de kband, o en `telegram.repos` si no existe.** Las URL no admiten credenciales: el agente vería las que hubiera en el repositorio.
- El agente ve todo lo que hay en esos clones. Un temporizador los actualiza cada 10 minutos.
