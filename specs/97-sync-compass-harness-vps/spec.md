# Spec 97 · `compass-harness` fijado y sincronizado en la imagen de verificación

## Necesidad

Cada push a `master` despliega Factory, pero la imagen `compass-factory-verify:latest` del servidor conserva el `compass-harness` con el que se construyó a mano. Hoy no incluye la Spec 12 de Harness, así que `compass check` aplica en `verify` reglas distintas de las del portátil. Además, `compass --version` responde `0.1.0` en todas las revisiones y no permite detectar el desfase.

Tras esta spec, la revisión de Factory desplegada determina qué commit de Harness usa `verify`. Cambiarlo consiste en editar un SHA en este repositorio y seguir la entrega habitual. Volver a una versión anterior de Factory recupera también su imagen.

## Alcance

1. Un fichero versionado fija el repositorio y el commit de Harness.
2. Una receta Docker fina instala solo ese commit sobre una imagen base ya equipada.
3. Un script comprueba, construye, valida y activa la imagen sin repetir trabajo.
4. `scripts/release.py` usa ese script cuando el operador lo habilita en el servidor.
5. `deploy/README.md` explica la activación, la comprobación y la vuelta atrás.

Un push a `compass-harness` no cambia nada por sí solo. El cambio llega cuando se actualiza el SHA fijado y se entrega esa revisión de Factory.

## Términos

- **Base**: `compass-factory-verify-base:latest`, con sistema, Node, Chromium, `/opt/verify-venv` y dependencias web. La mantiene el operador.
- **Imagen activa**: `compass-factory-verify:latest`, la que usa `DockerChecker`.
- **Candidata**: imagen construida que aún no ha superado la validación.
- **Entradas**: SHA de Harness, ID de la base y contenido de la receta fina. Su SHA-256 identifica una imagen validada.

## Criterios de aceptación

### Fijación y origen

- CA-1 · new-seam-test · `docker/compass-harness.json` contiene exactamente `repository` y `sha`. Solo se acepta una URL `https://github.com/<propietario>/<repo>.git` sin credenciales y un SHA de 40 hexadecimales en minúscula. Un SHA corto, `main`, mayúsculas, espacios, saltos de línea, metacaracteres de shell, opciones que empiezan por `-`, claves ausentes o sobrantes y JSON inválido terminan con error antes de ejecutar `git` o `docker`.
- CA-2 · new-seam-test · El código se obtiene por el SHA exacto y se comprueba que el commit recibido coincide antes de empaquetarlo. Si el SHA no existe o no coincide, no se invoca `docker build`. Mover `main` en el origen no cambia el contenido instalado.
- CA-3 · new-seam-test · Con un valor centinela en `GH_TOKEN` y `GITHUB_TOKEN`, ese valor no aparece en argumentos de ningún proceso, entorno de `docker`, contexto de build, receta, etiquetas, salida, errores ni ficheros restantes. Solo pueden recibirlo en su entorno el propio `verify_image.py` y su subproceso de descarga. Sin token, la descarga de un repositorio público sigue funcionando.

### Construcción y validación

- CA-4 · new-seam-test · La receta fina parte de la base indicada, instala Harness en `/opt/verify-venv` reemplazando la instalación previa aunque la versión sea idéntica, no resuelve dependencias nuevas, comprueba la coherencia del entorno y termina con el mismo usuario no root de la base. No instala sistema, Node, Chromium ni paquetes web, y no declara argumentos ni variables para secretos.
- CA-5 · new-seam-test · Si existe una imagen validada con las mismas entradas y la etiqueta `compass.harness.sha` esperada, `prepare` devuelve su ID sin descargar, construir ni validar de nuevo. Dos ejecuciones seguidas producen un solo build.
- CA-6 · new-seam-test · Cambiar el SHA, el ID de la base o la receta produce un build nuevo. Se rechaza una base ausente, con usuario root o vacío, o con etiquetas de imagen derivada de esta spec. Se comprueba que las capas de la candidata empiezan por las de la base inspeccionada.
- CA-7 · new-seam-test · La candidata solo recibe su etiqueta definitiva después de superar, sin red, la comprobación existente de Factory para la revisión solicitada y una prueba de Harness con el UID y GID reales del proceso. Esta última confirma que `compass` y su módulo proceden de `/opt/verify-venv` y que `compass init --apply` seguido de `compass check` funciona en un directorio temporal.
- CA-8 · new-seam-test · Un fallo o tiempo agotado en descarga, build, inspección o validación devuelve error y deja iguales la imagen activa, la anterior y la base. Una ejecución interrumpida antes de validar nunca se reconoce después como imagen lista. La limpieza solo retira la etiqueta de la candidata propia.
- CA-9 · new-seam-test · `scripts/check_factory_verify.sh IMAGEN` conserva su comportamiento sobre `HEAD`. Un segundo argumento opcional selecciona un commit del clon sin cambiar su rama ni su árbol de trabajo. El proceso interior tiene un límite de tiempo propio.

### Activación y entrega

- CA-10 · new-seam-test · `activate` exige un ID de imagen existente, guarda la activa como `compass-factory-verify:previous` y después mueve `latest`. Si esa última operación falla, `latest` sigue apuntando a la imagen anterior. Activar la imagen ya activa no altera etiquetas.
- CA-11 · new-seam-test · `status` no modifica nada. Informa del SHA fijado, el SHA activo y si coinciden las entradas. Devuelve 0 si está al día, 3 si hay desfase y 1 si no puede comprobarlo.
- CA-12 · new-seam-test · Sin `~/kband/verify-image.json`, `release.py` conserva la entrega actual y no ejecuta `docker`. Con configuración válida, entrega a sus subprocesos de Docker solo el `DOCKER_HOST` configurado. Una configuración presente pero inválida detiene la preparación con un mensaje claro.
- CA-13 · new-seam-test · Con la integración habilitada, `poll` prepara la imagen después de preparar la versión y antes de anunciar el SHA. Mientras no esté lista, no lo anuncia, no detiene servicios y no cambia versión ni imagen activa. Tras un fallo o interrupción espera 30 minutos antes de repetir y no reconstruye la versión de Factory. Los avisos salen por `stderr`; `stdout` solo contiene el SHA anunciado.
- CA-14 · new-seam-test · `switch` activa la imagen asociada a la versión mientras el worker está detenido. Si la observación posterior falla, el retorno recupera la versión y la imagen anteriores, también cuando la anterior es previa a esta spec.
- CA-15 · new-seam-test · Si Docker no responde durante un retorno a una versión que ya sirvió, la versión y los servicios se recuperan igualmente y queda un aviso del desfase de imagen. Un fallo de Docker al avanzar impide activar la versión nueva.
- CA-16 · existing-test · `docker/Dockerfile.verify`, `docker/Dockerfile.runner` y `scripts/promote.py` siguen cumpliendo sus pruebas actuales sin cambios en esos ficheros. Siguen pasando la selección por CI, los hashes web, el aplazamiento con tareas activas y el bloqueo tras rollback.

### Servidor

- CA-17 · manual-only · Con autorización de Carlos, la construcción real en el servidor conserva la base, supera la validación sin red y activa el SHA fijado. Una segunda preparación no construye. Se ensaya la vuelta a la imagen anterior y el retorno a la nueva.
- CA-18 · manual-only · Una entrega posterior prepara o reutiliza la imagen de forma automática y una tarea real autorizada ejecuta `compass check` con el SHA de Harness esperado.

## Costuras

- Carga del fichero de fijación con datos válidos y hostiles.
- CLI de `scripts/verify_image.py` con un ejecutable `docker` falso que conserva imágenes y etiquetas en disco, y repositorios Git temporales reales.
- `scripts/check_factory_verify.sh` con un repositorio temporal y el mismo `docker` falso.
- `scripts/release.py` y `scripts/promote.py` a través de los helpers del test de controlador existente.
- Contrato estático de la receta fina, como en las recetas actuales.

Las pruebas automáticas no usan Docker real, servidor, red externa ni Chromium.

## Fuera de alcance

- Ejecutar cambios en el servidor, hacer push o desplegar durante la implementación.
- Seguir ramas de Harness o actualizar el SHA sin una revisión de Factory.
- Actualizar la base por cambios en Python, MCP, Node, Chromium o `package-lock.json`.
- Sincronizar `docker/Dockerfile.runner`, la CLI `compass` del host o el chat. Motivos en [plan.md](plan.md#dockerfilerunner-queda-fuera).
- Publicar Harness en PyPI, usar un registro de imágenes o borrar versiones antiguas automáticamente.
- Cambios de CPU de la Spec 96 y protección de controles de la Spec 95.

## Registro de Cobertura Pendiente

- CA-17 es `manual-only` porque Docker no está instalado en el equipo de desarrollo y la base equipada solo existe en el servidor. El `docker` falso comprueba decisiones, orden y recuperación, no que la receta compile ni los permisos reales de Docker rootless.
- CA-18 es `manual-only` porque requiere una entrega autorizada y una tarea real.
- Los demás criterios tienen cobertura automática local, nueva o existente.
