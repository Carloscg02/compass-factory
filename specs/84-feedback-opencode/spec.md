# 84 · B2. Los mismos avisos de Ruff para OpenCode

Carlos construye con DeepSeek a través de OpenCode. El 31 de diciembre de 2026 pidió ampliar ahí el [piloto de la 82](../82-feedback-temprano/spec.md) antes de medirlo en un encargo real.

- CA-1 · new-seam-test · Sin activación, o en lectura, el comando de OpenCode es idéntico al anterior.
- CA-2 · new-seam-test · Activado, tras `write` o `edit` de un archivo Python con un F821 el modelo lee el aviso en la respuesta de la herramienta. Corregido, silencio. No se modifica el código.
- CA-3 · new-seam-test · Otras herramientas, otros tipos de archivo y rutas fuera del proyecto no se comprueban.
- CA-4 · new-seam-test · Un fallo de la comprobación no interrumpe el turno. Queda en la salida de error sin datos privados.
- CA-5 · new-seam-test · En Docker, sin montajes ni variables nuevas en `docker run` y con la raíz del contenedor. Nada se escribe en el proyecto y se conservan los plugins ya configurados.
- CA-6 · manual-only · OpenCode real en la imagen de la fábrica, sin red ni credenciales, con un modelo simulado. Comparar encendido y apagado.

## Diseño

La activación y la comprobación son las de la 82, ahora en `adapters/ruff_hook.py`. Solo cambia la entrega. OpenCode carga plugins desde archivos, así que un lanzador de la biblioteca estándar escribe el plugin en una carpeta temporal del contenedor, lo declara en `OPENCODE_CONFIG_CONTENT` y se convierte en OpenCode. Se descartó su integración con servidores de lenguaje porque solo muestra al modelo los errores más graves y puede activar otros servidores. No se crea una interfaz común de hooks: dos adaptadores comparten una función.

## Resultado de CA-6

OpenCode 1.19.6, imagen de Harness a031a41. Encendido, el modelo recibió F821 tras `write` y nada tras corregir con `edit`. Apagado, ningún aviso. El turno duró unos 6 segundos en ambos casos con `@opencode-ai/plugin` instalado en la carpeta de configuración, como en la VPS. Sin él y sin red, OpenCode esperó más de un minuto intentando instalarlo.
