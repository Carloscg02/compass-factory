# 63 · Conectar tus bots a kband (MCP)

Quien usa kband ya tiene un agente personal. Esta spec le abre una puerta estándar para consultar la fábrica, proponer fichas y, si la persona lo permite, lanzarlas. Un nivel por bot y por proyecto. Punto 3 de [`deferred.md`](../../docs/brain/deferred.md).

Cualquiera debe poder configurarlo desde kband, sin tocar código ni archivos. Nada en el código depende de un proveedor. La primera guía es para Muse. Otros bots se añadirán cuando hagan falta.

## Niveles

| Nivel | Puede |
|---|---|
| Sin acceso | Nada. El proyecto no existe para ese bot |
| Consultar | Ver tareas y backlog |
| Proponer | Además, dejar propuestas que una persona acepta o descarta |
| Lanzar | Además, añadir sus propuestas al backlog y lanzar fichas |

«Dirigir» (responder decisiones, aprobar y fusionar) queda para otra entrega.

## Criterios

- CA-1 · new-seam-test · Una persona crea un bot con nombre y niveles. La clave se enseña una vez y solo se guarda su huella.
- CA-2 · new-seam-test · `/mcp` exige la clave de un bot activo, también con `--insecure-dev`. Sin ella, con una mala o con una retirada responde 401. La clave de un bot no sirve en `/api`, ni la de kband en `/mcp`.
- CA-3 · new-seam-test · Cambiar un nivel o retirar un bot se nota en la siguiente llamada.
- CA-4 · new-seam-test · Un cliente MCP normal enumera las herramientas y las usa por Streamable HTTP, sin sesión y con respuestas JSON.
- CA-5 · new-seam-test · Un bot solo ve los proyectos concedidos. Pedir una tarea o ficha de otro responde lo mismo que si no existiera.
- CA-6 · new-seam-test · Lo que sale hacia el bot son títulos, resúmenes, estados, recuentos y el enlace al PR. No salen cambios, registros, errores ni preguntas escritas por un agente. En los títulos y resúmenes se tapan las claves y rutas absolutas que kband reconoce.
- CA-7 · new-seam-test · Con «Proponer», una propuesta espera fuera del backlog. Aceptarla crea una ficha, una sola aunque se repita. Descartarla no crea nada.
- CA-8 · new-seam-test · Repetir un título del mismo proyecto devuelve lo que ya hay, también si se descartó. No gasta tope.
- CA-9 · new-seam-test · Hay un tope diario de propuestas y otro de lanzamientos, por bot y proyecto, que aguantan llamadas simultáneas. Un lanzamiento fallido no gasta.
- CA-10 · new-seam-test · Con «Lanzar», el bot lanza fichas. El encargo nunca queda confirmado, así que no se fusiona solo aunque el proyecto lo permita.
- CA-11 · new-seam-test · Ninguna herramienta aprueba, fusiona, cancela, amplía presupuesto ni cambia niveles.
- CA-12 · new-seam-test · Cada llamada queda anotada con hora, bot, herramienta, proyecto y resultado. kband enseña las últimas.
- CA-13 · visual-check · Bots y propuestas se manejan desde kband a 375 y 1280 px, con sus cuatro estados. La bandeja de propuestas no ocupa sitio mientras carga o si está vacía.
- CA-14 · manual-only · Una guía explica cómo conectar Muse y qué cambiar si hay Cloudflare Access delante.

## Decisiones

- **Las propuestas no son fichas.** Viven en su tabla. Así ninguna parte de kband puede lanzarlas ni exportarlas antes de aceptarlas.
- **Lo que escribe un bot es texto ajeno.** Un bot lee webs y correos. Por eso se enseña entero antes de aceptar, sin caracteres invisibles, y la ficha dice quién la propuso. Puede traer criterios, pero no un bloque `contrato` con decisiones ya tomadas.
- **Los límites están en kband**, no en los permisos de cada bot: basta con decirle que no pregunte.
- **Apagado de fábrica.** Sin bots creados, `/mcp` rechaza todo. No hay ajuste que activar.
- **El día es UTC**, como el presupuesto de llamadas.

## Registro de Cobertura Pendiente

- Muse se probó a mano el 27-12-2026 contra un servidor de juguete, no contra este. Ningún otro bot está probado.
- Clave fija en cabecera. Un bot que exija OAuth no puede conectarse todavía.
