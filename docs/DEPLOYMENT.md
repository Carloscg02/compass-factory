# Guía de Despliegue en Producción (VPS + Caddy + Cloudflare Access)

> Para actualizar la instalación de kband que ya usa versiones independientes, consultar [CI/CD, comprobaciones y rollback](../deploy/README.md). Esta guía describe el montaje inicial.

> Guía operativa paso a paso para exponer el Control Center PWA (`kband`) en internet de forma segura a **coste 0 €** (salvo el coste del dominio), aislando la app privada en un subdominio dedicado (`app.tu-dominio.com`).

> [!TIP]
> **¿Qué servidor y qué opción de acceso elegir?**
> - **Servidor**: funciona en cualquier Linux con 1–2 GB de RAM (un mini-PC o Raspberry Pi en casa, un VPS económico de ~4 €/mes, o Oracle Cloud *Always Free*).
> - **Opción A — Con dominio propio (esta guía)**: Caddy + Cloudflare Proxy + Cloudflare Zero Trust Access. Ideal si ya tienes un dominio (o usas un subdominio gratuito delegable como `.dpdns.org`) y quieres acceso desde cualquier navegador sin instalar VPN.
> - **Opción B — Sin comprar dominio ni abrir puertos (`Tailscale Serve`, 0 €)**: instala [Tailscale](https://tailscale.com/) en tu servidor y en tu móvil y ejecuta `tailscale serve https / http://127.0.0.1:8787`. Te da una URL privada `https://<maquina>.<tailnet>.ts.net` con certificado válido para instalar la PWA en iOS sin Caddy, sin Cloudflare y sin exponer ningún puerto público.

---

## Arquitectura del perímetro

```text
Móvil / Portátil (HTTPS)
   │
   ▼
Cloudflare Edge (DNS Proxied + SSL Full Strict + Zero Trust Access OTP/Passkey)
   │  (Solo IPs de Cloudflare o mTLS Authenticated Origin Pulls)
   ▼
VPS :443 (Caddy Virtual Hosting + `flush_interval -1` para SSE)
   │  (loopback privado)
   ▼
127.0.0.1:8787 (`factory serve --static-dir web/dist` + cookie HMAC `COMPASS_WEB_TOKEN`)
   ├── /api/*  ──► SQLite WAL (`factory.db`) ◄── `factory worker`
   └── /*      ──► Bundle estático `web/dist/` (sin Node.js en runtime)
```

---

## Paso 1 — Registrar el dominio (o usar uno existente) y configurar DNS en Cloudflare

> [!NOTE]
> Si ya gestionas otro dominio en Cloudflare, puedes saltarte la compra y crear directamente un subdominio temporal ahí (p. ej. `kband.tu-dominio-actual.com`). Cuando quieras migrarlo a un dominio propio en el futuro, solo cambia ese nombre en DNS, Access y `Caddyfile`.

1. Entra en [Cloudflare Dashboard](https://dash.cloudflare.com/) → **Domain Registration → Register Domains**.
2. Busca tu dominio `.com` (Cloudflare cobra precio de coste e incluye privacidad WHOIS) y completa la compra.
3. Una vez activo, entra en tu dominio → **DNS → Records → Add record**:
   - **Type**: `A`
   - **Name**: `app` *(creará `app.tu-dominio.com`; deja el dominio raíz `tu-dominio.com` libre para tu futura web pública en Cloudflare Pages)*
   - **IPv4 address**: `<IP_PUBLICA_DE_TU_VPS>`
   - **Proxy status**: **Proxied** *(nube naranja activada)*
   - **TTL**: `Auto`
4. Ve a **SSL/TLS → Overview** y selecciona **Full (strict)** *(imprescindible para evitar bucles de redirección con Caddy)*.

---

## Paso 2 — Cerrar la puerta con Cloudflare Zero Trust Access (0 €)

Con esto, nadie en internet llega siquiera a ver la pantalla de login de `kband`:

1. En el menú izquierdo de Cloudflare, entra en **Zero Trust** *(si es la primera vez, elige el plan **Free** — hasta 50 usuarios a 0 €)*.
2. Ve a **Settings → Authentication → Login methods** y asegúrate de tener activo **One-time PIN** (código a tu email) o tu proveedor preferido (Google / GitHub).
3. Ve a **Access → Applications → Add an application → Self-hosted**:
   - **Application name**: `kband Control Center`
   - **Session Duration**: `1 week` *(o `1 month` para no reautenticarte a menudo en el móvil)*
   - **Application domain**: Subdomain `app`, Domain `tu-dominio.com`
4. Añade una política (**Add a policy**):
   - **Policy name**: `Solo operador`
   - **Action**: `Allow`
   - **Include → Selector**: `Emails` → escribe tu correo personal.
5. Guarda la aplicación.

> Si vas a conectar un bot como Muse, `/mcp` necesita una excepción. Está en [Conectar Muse](CONECTAR-MUSE.md).

---

## Paso 3 — Instalar, compilar y configurar secretos en la VPS

Conéctate por SSH a tu VPS y prepara el código y el entorno:

```bash
# 1. Clonar o actualizar el repositorio
cd /opt
git clone <URL_DE_TU_REPO> compass-factory   # o `git pull` si ya existe
cd /opt/compass-factory

# 2. Entorno Python con extra web
python3 -m venv .venv
.venv/bin/pip install -e ".[web]"

# 3. Compilar el bundle estático limpio de producción (requiere Node 22+ solo en build)
npm --prefix web ci
npm --prefix web run build
```

> [!TIP]
> Si tu VPS tiene poca RAM (p. ej. 1 GB), puedes ejecutar `npm --prefix web run build` en tu portátil y subir únicamente `web/dist/` con `rsync -az web/dist/ <usuario>@<vps>:/opt/compass-factory/web/dist/`. En runtime **no hace falta Node.js**.

Crea el fichero de entorno con el token maestro (mínimo 16 caracteres):

```bash
sudo mkdir -p /etc/compass-factory
openssl rand -hex 24 | sudo tee /etc/compass-factory/token.tmp >/dev/null
echo "COMPASS_WEB_TOKEN=$(sudo cat /etc/compass-factory/token.tmp)" | sudo tee /etc/compass-factory/env >/dev/null
sudo rm /etc/compass-factory/token.tmp
sudo chmod 600 /etc/compass-factory/env
```

Asegúrate de tener en tu `factory.yaml` (local, fuera de Git) la sección `web:` apuntando a tus repos autorizados:

```yaml
web:
  host: "127.0.0.1"
  port: 8787
  cookie_secure: true
  repos:
    mi-repo: "/ruta/en/vps/mi-repo"
```

---

## Paso 4 — Configurar Caddy en el puerto `443` y blindar el origen

### 4.1 Bloque en `/etc/caddy/Caddyfile`

Añade este bloque a tu `Caddyfile` (basado en [`Caddyfile.example`](Caddyfile.example)):

```caddyfile
app.tu-dominio.com {
    encode zstd gzip

    reverse_proxy 127.0.0.1:8787 {
        flush_interval -1
        header_up Host {host}
        header_up X-Real-IP {remote_host}
        header_up X-Forwarded-Proto {scheme}
    }
}
```

### 4.2 Blindar que nadie se salte Cloudflare atacando tu IP directa

El puerto `8787` **no debe abrirse jamás** en el firewall. Para el puerto `443`, elige una de estas dos opciones:

- **Opción A — Firewall solo a IPs de Cloudflare** *(si todas las apps de tu VPS pasan por Cloudflare)*:
  Restringe las reglas de entrada del puerto `443` en UFW y en el Security List de tu proveedor (p. ej. Oracle Cloud) únicamente a los rangos IPv4/IPv6 publicados en `https://www.cloudflare.com/ips/`.
- **Opción B — mTLS *Authenticated Origin Pulls*** *(ideal si convives en el mismo `443` con otra app pública directa sin Cloudflare)*:
  1. En Cloudflare Dashboard → **SSL/TLS → Origin Server**, activa **Authenticated Origin Pulls**.
  2. Descarga el certificado CA de Cloudflare Origin Pull (`authenticated_origin_pull_ca.pem`) en `/etc/caddy/cloudflare-origin-pull.pem`.
  3. Añade dentro del bloque `app.tu-dominio.com { ... }` en Caddy:
     ```caddyfile
     tls {
         client_auth {
             mode require_and_verify
             trusted_ca_cert_file /etc/caddy/cloudflare-origin-pull.pem
         }
     }
     ```
     Caddy rechazará cualquier conexión directa a tu IP que no venga firmada por Cloudflare, sin afectar al resto de dominios del mismo `Caddyfile`.

Valida y recarga Caddy:

```bash
sudo caddy validate --config /etc/caddy/Caddyfile
sudo systemctl reload caddy
```

---

## Paso 5 — Servicios persistentes con `systemd`

Crea los dos servicios para que el **worker** (ejecución de tareas) y el **servidor web** (PWA + API + SSE) arranquen solos y se reinicien ante fallos.

**1. `/etc/systemd/system/compass-worker.service`**:

```ini
[Unit]
Description=kband Factory Worker
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=ubuntu
WorkingDirectory=/opt/compass-factory
EnvironmentFile=/etc/compass-factory/env
ExecStart=/opt/compass-factory/.venv/bin/factory worker --global-config /opt/compass-factory/factory.yaml
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
```

**2. `/etc/systemd/system/compass-serve.service`**:

```ini
[Unit]
Description=kband Control Center Web/SSE
After=network-online.target compass-worker.service
Wants=network-online.target

[Service]
Type=simple
User=ubuntu
WorkingDirectory=/opt/compass-factory
EnvironmentFile=/etc/compass-factory/env
ExecStart=/opt/compass-factory/.venv/bin/factory serve --global-config /opt/compass-factory/factory.yaml --static-dir /opt/compass-factory/web/dist
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
```

*(Ajusta `User=ubuntu` si tu usuario en la VPS es otro, y añade `--telegram-notify` al worker si lo usas con Telegram).*

Actívalos y comprueba los logs:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now compass-worker compass-serve
sudo systemctl status compass-worker compass-serve
```

---

## Paso 6 — Verificación e instalación PWA en iOS

1. Abre `https://app.tu-dominio.com` desde tu navegador:
   - Debe aparecer primero la puerta de **Cloudflare Access** (OTP a tu email).
   - Tras superarla, verás el login de **`kband`**: introduce el valor de `COMPASS_WEB_TOKEN` guardado en `/etc/compass-factory/env`.
2. Comprueba en *DevTools → Network* que `/api/events` queda abierto como `text/event-stream` (`200`) sin cortes ni buffering, y que si abres `https://app.tu-dominio.com/api/tasks/x/approve` por `GET` devuelve `405` JSON.
3. En **Safari (iPhone / iPad)**:
   - Entra en `https://app.tu-dominio.com`, autentícate y pulsa **Compartir → Añadir a pantalla de inicio**.
   - Verifica que aparece el icono monocromo **`K`** de `kband` y que al abrirlo desde el escritorio de iOS arranca en modo `standalone` sin barra de navegador.

## Codex en Docker ARM64

El adaptador se registra siempre. El selector de kband lee `model_catalog` de la configuración activa del servidor. Editar solo `factory.example.yaml` no actualiza la instalación.

1. Como usuario del worker, descarga el paquete completo `codex-package-aarch64-unknown-linux-musl.tar.gz` de la [versión oficial](https://github.com/openai/codex/releases/tag/rust-v0.177.1). Comprueba el SHA-256 antes de instalarlo.

   ```bash
   set -eu
   file=codex-package-aarch64-unknown-linux-musl.tar.gz
   curl -fLsS "https://github.com/openai/codex/releases/download/rust-v0.177.1/$file" -o "$file"
   echo "0524f51c4a8a70af7d34b233fe637fb766283b6aa9803f73d4d9bbf0d8cde305  $file" | sha256sum -c -
   pkg="$HOME/.local/opt/codex-0.177.1"
   mkdir -p "$pkg"
   tar xzf "$file" -C "$pkg"
   install -dm700 "$HOME/.codex"
   "$pkg/bin/codex" login --device-auth
   "$pkg/bin/codex" login status
   ```

2. Completa el [acceso por dispositivo](https://developers.openai.com/codex/auth/) con la cuenta destinada al worker. La sesión debe ser exclusiva de la fábrica. El directorio necesita escritura para renovarla. Limita la ejecución a repositorios de confianza, pues el contenedor de Codex tiene acceso a esa sesión.
3. Haz una copia del YAML activo. Integra estos campos en los bloques existentes para Docker rootless con usuario interno `0:0`. Adapta el destino de la sesión a la carpeta personal del usuario interno si difiere. Pon también `runner: agy` o `runner: opencode` en los montajes privados de esos proveedores. Los montajes sin filtro se comparten.

   ```yaml
   docker:
     user: "0:0"
     # Solo en configuración global y con Docker rootless verificado.
     codex_rootless_setfcap: true
     extra_mounts:
       - {runner: codex, source: /home/factory/.local/opt/codex-0.177.1/bin/codex, target: /usr/local/bin/codex, read_only: true}
       - {runner: codex, source: /home/factory/.local/opt/codex-0.177.1/bin/codex-code-mode-host, target: /usr/local/bin/codex-code-mode-host, read_only: true}
       - {runner: codex, source: /home/factory/.local/opt/codex-0.177.1/bin/codex-exec-server, target: /usr/local/bin/codex-exec-server, read_only: true}
       - {runner: codex, source: /home/factory/.local/opt/codex-0.177.1/codex-path, target: /usr/local/codex-path, read_only: true}
       - {runner: codex, source: /home/factory/.local/opt/codex-0.177.1/codex-resources, target: /usr/local/codex-resources, read_only: true}
       - {runner: codex, source: /home/factory/.local/opt/codex-0.177.1/codex-package.json, target: /usr/local/codex-package.json, read_only: true}
       - runner: codex
         source: /home/factory/.codex
         target: /root/.codex
         read_only: false
   model_catalog:
     codex: [default, gpt-6-luna, gpt-6-sol]
   ```

   En este VPS Bubblewrap requiere SETFCAP para mapear el usuario interno 0. La opción es voluntaria y permite asignar capacidades a archivos dentro del entorno rootless. Actívala solo si es necesaria y limita el acceso a proyectos de confianza. Verifica una escritura real en un repositorio temporal antes de dar el runner por operativo.

4. Comprueba los modelos disponibles para esa cuenta. El catálogo es explícito y requiere actualización manual. `default` delega la elección al CLI y puede consumir más cuota. Conserva los roles existentes para evitar cambiar el consumo global.
5. Con la cola libre, reinicia los procesos que leen el YAML y comprueba `factory models` con la configuración del servicio. En kband abre Backlog, lanza una tarea de prueba y selecciona `codex` y el modelo en el rol deseado. En Fábrica los ajustes por rol son persistentes. Si falta el selector, actualiza la PWA y comprueba `registered_runners` y `model_catalog.codex` en la respuesta autenticada de `/api/meta`.
6. Para revertir, restaura juntos el código, el YAML y la compilación web anteriores y reinicia los servicios. Una versión antigua puede ignorar el filtro por runner. Revoca la sesión con `codex logout` si retiras la integración.

### Razonamiento por rol

En Fábrica elige el runner Codex y, bajo el modelo, el nivel de razonamiento. En Backlog o Discovery puedes ajustar solo el lanzamiento actual. Automático conserva el valor del CLI. Ligero, Medio, Alto y Muy alto se traducen a `low`, `medium`, `high` y `xhigh`. Por ejemplo, la API guarda `gpt-6-luna@low` y el runner ejecuta `-m gpt-6-luna -c 'model_reasoning_effort="low"'`. El catálogo YAML conserva los nombres de modelo sin sufijo.

Para verificar el acceso usa `codex login status` con el usuario del worker y repite en un contenedor nuevo con los mismos montajes. Una sesión válida se reutiliza mientras el proveedor permita renovarla. Si el navegador confirma y el CLI sigue esperando, comprueba el código de la solicitud activa y el usuario antes de volver a iniciar sesión.
