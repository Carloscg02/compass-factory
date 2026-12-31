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
