# 84 · B2. Los mismos avisos de Ruff para OpenCode, visibles en el Hilo

Carlos construye con DeepSeek a través de OpenCode. El 31 de diciembre de 2026 pidió ampliar ahí el [piloto de la 82](../82-feedback-temprano/spec.md) antes de medirlo en un encargo real. Para poder medirlo pidió además registrar en el Hilo cuándo se comprueba, qué se detecta y si desaparece, sin influir en ninguna decisión.

- CA-1 · new-seam-test · Sin activación, o en lectura, el comando de OpenCode es idéntico al anterior.
- CA-2 · new-seam-test · Activado, tras `write` o `edit` de un archivo Python con un F821 el modelo lee el aviso en la respuesta de la herramienta. Corregido, silencio. No se modifica el código.
- CA-3 · new-seam-test · Otras herramientas, otros tipos de archivo y rutas fuera del proyecto no se comprueban.
- CA-4 · new-seam-test · Un fallo de la comprobación no interrumpe el turno. Queda en la salida de error sin datos privados.
- CA-5 · new-seam-test · En Docker, sin montajes ni variables nuevas en `docker run` y con la raíz del contenedor. Nada se escribe en el proyecto y se conservan los plugins ya configurados.
- CA-6 · manual-only · OpenCode real en la imagen de la fábrica, sin red ni credenciales, con un modelo simulado. Comparar encendido y apagado.
- CA-7 · new-seam-test · Claude y OpenCode dejan los mismos eventos, sin añadir llamadas ni texto a la respuesta del agente.
- CA-8 · new-seam-test · El Hilo muestra por turno las comprobaciones y los defectos. Cada defecto se cuenta una vez y solo figura como desaparecido si falta en una comprobación completa posterior del mismo archivo. Si no, queda por confirmar.
- CA-9 · new-seam-test · Un fallo al preparar, emitir, leer o guardar eventos no interrumpe al agente. Con eventos, sin ellos o ilegibles, Verify, los intentos, las llamadas y el resultado son los mismos.
- CA-10 · new-seam-test · Un aviso cuyo texto parece un error de cuota no pausa la tarea. Un error real del proveedor que cita la marca sí se detecta.

## Diseño

La activación y la comprobación son las de la 82, ahora en `adapters/ruff_hook.py`. Solo cambia la entrega. OpenCode carga plugins desde archivos, así que un lanzador de la biblioteca estándar escribe el plugin en una carpeta temporal del contenedor, lo declara en `OPENCODE_CONFIG_CONTENT` y se convierte en OpenCode. Se descartó su integración con servidores de lenguaje porque solo muestra al modelo los errores más graves y puede activar otros servidores. No se crea una interfaz común de hooks: dos adaptadores comparten una función.

El registro viaja por la salida de error del agente, que ya llega a Factory en local y en Docker, incluso si el turno agota su tiempo. Se descartaron un archivo compartido, que exigía otro montaje, y extraerlo del formato de cada proveedor, que ataba el registro a ellos. La comprobación escribe sin esperar: si nadie lee, el evento se pierde. Con el piloto activo, los eventos válidos se apartan antes de buscar errores de cuota. Cualquier otra línea se deja intacta, aunque cite la marca. No se siguen los defectos línea a línea ni se atribuye la corrección al aviso.

## Resultado de los ensayos

OpenCode 1.19.6, imagen de Harness a031a41. Encendido, el modelo recibió F821 tras `write` y nada tras corregir con `edit`. Apagado, ningún aviso. El turno duró unos 6 segundos en ambos casos con `@opencode-ai/plugin` instalado en la carpeta de configuración, como en la VPS. Sin él y sin red, OpenCode esperó más de un minuto intentando instalarlo.

Con el registro, y tras corregir la auditoría, el mismo ensayo pasó por el código de Factory y su contenedor con OpenCode y con Claude Code 2.1.358. En ambos: 2 comprobaciones, 1 defecto, desaparecido en la segunda. Apagado, ningún evento. Ningún archivo añadido al proyecto. El modelo era simulado: esto valida el transporte, no que un modelo real corrija.
