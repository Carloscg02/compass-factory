# Plan 97 · Imagen fina con `compass-harness` fijado

Base `eee1f11`, rama `feat/97-sync-compass-harness-vps`.

## Alineación

- **Arquitectura**: es una operación de entrega y vive en `scripts/`, `docker/` y `deploy/`. No cambia `src/`, los puertos ni `DockerChecker`, que sigue usando una etiqueta configurada.
- **ADR Gate**: compatible con [ADR 0001 a 0004](../../docs/brain/decisions/index.md). Se mantiene el acoplamiento por CLI con Harness del ADR 0002. No hace falta un ADR nuevo.
- **Contexto operativo**: no existe `docs/brain/operations/index.md`. Los datos del servidor proceden de `deploy/README.md`, el relevo y el encargo. El usuario de la imagen, sus etiquetas, el espacio libre, el constructor de Docker y la ruta de `docker` deben comprobarse antes de activar.
- **Interfaz**: sin cambios visibles.

## Hechos que condicionan el diseño

| Hecho comprobado | Consecuencia |
|---|---|
| `compass-harness` responde hoy como repositorio **público** y permite descargar el commit sin credenciales | El token no es necesario. Se admite por si el repositorio pasa a ser privado |
| Harness declara siempre la versión `0.1.0` | Se compara el SHA, nunca la versión, y se instala con `--force-reinstall` |
| Una versión en `releases/<sha>` no contiene `.git` | `check_factory_verify.sh` debe ejecutarse desde el clon y recibir la revisión |
| `promote.py` interpreta todo el `stdout` de `poll` como el SHA candidato | Los avisos y registros de construcción van a `stderr` |
| `poll` recibe `.env` y tiene 900 s. Las demás acciones pasan por `sudo` sin ese entorno | La imagen se construye en `poll` y la configuración de Docker se lee de un fichero |
| El worker sigue activo durante `poll` y está detenido durante `switch` | `poll` construye y valida, `switch` activa |
| Una tarea lanza varios contenedores usando la misma etiqueta | La etiqueta activa no debe moverse mientras trabaja el worker |

Commit inicial propuesto: `a3a0cdd474b78080746d5d4a1e10da7d2e99f3fe`, que es el `main` actual e incluye la Spec 12. El Builder confirma que sigue siendo el commit deseado, sin sustituirlo por otro más reciente sin revisión.

## Ficheros

| Fichero | Cambio |
|---|---|
| `docker/compass-harness.json` | Nuevo. `repository` y `sha` |
| `docker/Dockerfile.verify-harness` | Nuevo. Capa fina |
| `scripts/verify_image.py` | Nuevo. `prepare`, `activate` y `status`, solo con biblioteca estándar |
| `scripts/check_factory_verify.sh` | Revisión opcional y límite de tiempo interior |
| `scripts/release.py` | Integración habilitada por configuración |
| `deploy/README.md` | Activación, actualización y recuperación |
| `tests/test_verify_image.py` | Nuevo. Fijación, origen, build, validación y activación |
| `tests/test_dockerfile_verify_harness.py` | Nuevo. Contrato estático |
| `tests/test_release_controller.py` | Entrega con y sin imagen |

`docker/Dockerfile.verify` queda intacto. Con `INSTALL_COMPASS=false`, su valor actual, sirve para construir una base nueva. Los argumentos `INSTALL_COMPASS` y `COMPASS_INSTALL_CMD` siguen disponibles para instalaciones manuales.

## Receta fina

```dockerfile
ARG BASE_IMAGE=compass-factory-verify-base:latest
FROM ${BASE_IMAGE}
ARG RUNNER_USER=compass
USER root
ADD compass-harness.tar /tmp/compass-harness/
RUN /opt/verify-venv/bin/python -m pip install --no-cache-dir --no-deps --force-reinstall /tmp/compass-harness \
    && rm -rf /tmp/compass-harness \
    && /opt/verify-venv/bin/python -m pip check \
    && /opt/verify-venv/bin/compass --help >/dev/null
USER ${RUNNER_USER}
```

- `--no-deps` protege `pytest`, `ruff`, `fastapi` y `mcp`. Si Harness añade una dependencia que falta, `pip check` detiene el build y hay que actualizar la base de forma deliberada.
- El build necesita red para que `pip` obtenga `setuptools`, que Harness no fija. El commit es reproducible, pero la imagen no es idéntica bit a bit. La etiqueta identifica entradas, no promete igualdad binaria.
- El tar de `git archive` conserva permisos legibles aunque la entrega use `UMask=0077`. `ADD` lo extrae dentro de la imagen y evita extraer en el host.
- La receta evita funciones exclusivas de BuildKit, porque no consta qué constructor usa el servidor.

## Seguridad del token

Se descarga en el host, **antes** del build:

1. Crear un repositorio Git temporal y ejecutar `git fetch --depth 1 <repository> <sha>`.
2. Exigir que `git rev-parse FETCH_HEAD` sea exactamente el SHA.
3. Crear con `git archive` un contexto que solo contiene `compass-harness.tar`.
4. Ejecutar Docker con un entorno reconstruido que no incluye tokens.

El proceso de descarga usa `GIT_TERMINAL_PROMPT=0`, `GIT_CONFIG_NOSYSTEM=1`, `GIT_CONFIG_GLOBAL=/dev/null` y el ayudante `!gh auth git-credential`, vaciando antes cualquier otro. Git solo solicita credenciales si el origen las exige, así que la descarga pública actual no envía el token. La misma vía sirve para un repositorio privado si el token tiene lectura de *Contents*.

El token nunca llega a URL, argumentos, `ARG`, `ENV`, contexto, capas o historial. Se prefiere a un secreto de BuildKit porque el daemon no llega a conocerlo y funciona con ambos constructores. Los comandos usan listas de argumentos, sin `shell=True`. Solo se admite `unix://` en `docker_host`.

## `scripts/verify_image.py`

La raíz es el directorio de la versión que contiene el script, de modo que fijación y receta proceden del mismo commit. Lee `DOCKER_HOST` de su entorno y admite nombres de base e imagen activa por argumento.

```text
verify_image.py prepare --revision <sha> --repo <clon> [--base REF] [--image REF]
verify_image.py activate <sha256:id> [--image REF]
verify_image.py status [--base REF] [--image REF]
```

### Preparar

1. Validar la fijación e inspeccionar la base: ID, usuario, capas y etiquetas. Rechazar una base que ya sea una imagen fina para no acumular capas.
2. Calcular `inputs = sha256(SHA + ID de base + bytes de la receta)` con separadores inequívocos.
3. Buscar `compass-factory-verify:harness-<sha12>-<inputs12>`. Si existe y coinciden las etiquetas completas `compass.verify.inputs` y `compass.harness.sha`, imprimir su ID y terminar.
4. Descargar el código y construir con `--pull=false` como `compass-factory-verify:candidate-<inputs12>`. Pasar explícitamente ambas etiquetas y el usuario de la base.
5. Comprobar usuario, etiquetas y que las capas empiezan por las de la base. Esto detecta una base cambiada durante el build.
6. Por ID de imagen, ejecutar `check_factory_verify.sh <id> <revision>` desde el clon. Ejecutar después la prueba de Harness con `--network none`, capacidades retiradas, límites de recursos y `--user <uid>:<gid>`.
7. Crear la etiqueta definitiva, retirar la etiqueta candidata e imprimir el ID. Solo el ID va a `stdout`.

La etiqueta definitiva acredita que hubo validación. Una candidata de un proceso interrumpido no cuenta. Ante un fallo se retira solo esa etiqueta, sin `-f` ni poda, y nunca se toca la imagen activa.

Incluir la base y la receta en la comparación amplía la regla inicial de mirar solo el SHA. Evita dar por actual una imagen construida sobre una base antigua. Con entradas iguales se mantiene la garantía pedida: cero builds.

Límites: 60 s para descargar, 240 s para construir, 300 s para la comprobación de Factory, 60 s para la de Harness y 15 s por operación corta de Docker. En las comprobaciones, `timeout` se ejecuta también **dentro** del contenedor, porque matar el cliente puede dejarlo activo. El subproceso exterior recibe un margen de 15 s.

### Activar

Inspeccionar el destino y la activa. Si son iguales, terminar. Si difieren, etiquetar primero la activa como `compass-factory-verify:previous` y mover después `latest`. Se admite un ID sin etiquetas de Harness para poder volver a la imagen antigua. El uso manual exige worker detenido y cola libre.

## Comprobación de Factory

`check_factory_verify.sh IMAGEN [REVISION]` resuelve `${2:-HEAD}^{commit}` y conserva `git archive`, el contenedor sin red y las comprobaciones actuales. El interior pasa a `timeout -k 5 300 bash -ec`. La revisión candidata ya está en el clon porque `prepare()` de `release.py` ejecuta `git fetch`.

La Spec 96 puede ajustar los recursos de verificación en paralelo. Antes de integrar, comparar este script y `deploy/README.md` con esa rama y conservar ambos cambios.

## Integración en `release.py`

`BASE / "verify-image.json"` habilita la función:

```json
{
  "docker_host": "unix:///run/user/<uid>/docker.sock",
  "base": "compass-factory-verify-base:latest",
  "image": "compass-factory-verify:latest"
}
```

Las tres claves son obligatorias. Si no existe el fichero, todo funciona como hoy. Si existe pero la base o Docker no están disponibles, falla solo la preparación y el servicio actual sigue intacto. Retirar el fichero desactiva la integración.

`run()` recibe un parámetro opcional para `DOCKER_HOST`; las llamadas actuales no cambian. La versión nueva se ejecuta como `factory`, el mismo límite de confianza con el que ya se instala su entorno Python tras pasar CI.

### En `poll`

`prepare(sha, run_id)` termina y escribe `.ready`. Después `prepare_image(sha)`:

1. Omite el paso si falta la configuración o la versión no contiene fijación y script.
2. Si `.image-attempt` tiene menos de 30 minutos, avisa por `stderr` y no anuncia el SHA.
3. Escribe `.image-attempt` **antes** de empezar. Así también se espera tras un corte de systemd.
4. Ejecuta el script de esa versión con `sys.executable -I`, `REPO`, `DOCKER_HOST`, el token que ya recibe `poll` y un máximo de 750 s. El script solo reenvía el token a la descarga. Guarda el ID en `.verify-image.json` y elimina el marcador.

Un fallo de imagen aplaza Factory. Es deliberado: desplegarla con un Harness distinto del fijado volvería a ocultar el desfase. `.ready` permite reintentar sin descargar ni instalar de nuevo la versión. Si systemd agota los 900 s totales, un ciclo posterior continúa desde ahí.

### En `switch`

El registro de cada versión contiene `{"image": "sha256:…", "served": false}` y se escribe de forma atómica. Con la integración habilitada:

1. Si el destino difiere de la versión actual, registrar en esta el ID activo con `served: true`. Así también se puede volver a versiones anteriores a la spec.
2. Si el destino tiene registro, guardar la etiqueta `previous` y mover `latest`.
3. Cambiar `current` como hoy y marcar el destino con `served: true`.

Si el destino aún no ha servido, un fallo de Docker o configuración detiene el avance antes de cambiar `current`. Si ya sirvió, es un retorno: avisar por `stderr` y recuperar la versión aunque no se pueda mover la imagen. Un destino sin registro conserva la imagen activa.

`release.py` hace esas operaciones de etiquetas directamente. No puede depender del script de una versión antigua que quizá no lo tenga. `promote.py` no cambia: ya detiene el worker antes de `switch` y usa `switch` al restaurar. El rollback manual sigue el mismo camino.

## `Dockerfile.runner` queda fuera

- Instala en `/opt/compass-venv`, mientras que `verify` usa `/opt/verify-venv`. La capa fina no es intercambiable.
- `DockerRunnerConfig.enabled` es `False` por defecto y usa otra imagen, `compass-factory-runner:latest`. Su contenido no interviene en `DockerChecker`.
- `compass check` se ejecuta como comando determinista de `verify`; ahí se produce el desfase descrito.
- Incluir las CLI de agentes en la validación añadiría proveedores, credenciales y otra imagen base.

Si se habilita el runner en Docker, su sincronización necesita una decisión propia. Puede reutilizar el fichero de fijación.

## Entrega en el servidor

Documentar en `deploy/README.md` comandos completos y ejecutar solo con autorización. Un push a `master` despliega Factory, pero no instala el `release.py` del sistema ni crea la configuración.

1. Entregar primero la revisión con la integración deshabilitada. Comprobar CI y revisión activa.
2. Parar `kband-delivery.timer`, esperar a que termine su servicio y confirmar que no hay tareas activas ni en cola. Detener el worker.
3. Como `factory`, comprobar `docker`, `git`, `gh`, espacio y acceso al socket. Confirmar que `verify_docker.image` y `docker_host` coinciden con la futura configuración. Comprobar que `compass check` no usa una ruta ajena a `/opt/verify-venv`.
4. Anotar el ID, usuario y etiquetas de `latest`. Conservarlo como `compass-factory-verify:pre-97` y etiquetarlo como `compass-factory-verify-base:latest`. No reconstruir Chromium.
5. Ejecutar `prepare` desde `~/kband/current`, repetirlo para confirmar que no construye, activar el ID obtenido y consultar `status`.
6. Volver a `pre-97` con `activate`, comprobarlo y activar de nuevo la imagen validada.
7. Guardar una copia del ayudante instalado. Comparar e instalar como root la nueva copia de `release.py` en `/opt/kband-delivery`. No hace falta reemplazar `promote.py` por esta spec.
8. Crear `~/kband/verify-image.json` como `factory`, modo `0600`, con el socket del usuario real.
9. Arrancar worker y temporizador. Revisar el diario, las tres unidades y la siguiente entrega.

**Actualizar Harness después**: cambiar `sha`, revisar el diff entre commits, pasar CI y entregar Factory. **Actualizar la base**: construir con otra etiqueta, validarla, parar entregas, conservar la base anterior y mover su etiqueta. Un cambio de base se aplica en la siguiente entrega o con `prepare` y `activate` manuales.

**Recuperar**: el rollback normal recupera versión e imagen. Para recuperar solo la imagen, parar temporizador y worker y activar el ID anterior. Para desactivar la integración, renombrar su configuración y, si procede, restaurar la copia de `release.py`. Conservar las imágenes activa, anterior, base y `pre-97` hasta que Carlos autorice retirarlas.

## Riesgos aceptados

- El build y su validación comparten CPU con el worker en `poll`. Solo ocurre cuando cambian las entradas. Medir la primera ejecución.
- Una dependencia nueva de Factory o web sigue necesitando una base nueva. Reutilizar una imagen validada no vuelve a probarla con cada revisión.
- Las imágenes finas antiguas ocupan poco, pero se acumulan. La limpieza sigue siendo manual.

La alternativa de montar un venv del host se descarta por el recorrido completo de ficheros antes de cada contenedor, los permisos de `UMask=0077`, la incompatibilidad de rutas de Python y la pérdida de las herramientas de `/opt/verify-venv`.
