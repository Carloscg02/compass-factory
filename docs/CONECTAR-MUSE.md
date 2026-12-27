# Conectar Muse a kband

Muse puede consultar tu fábrica, proponerte fichas y, si se lo permites, lanzarlas. Tú apruebas y fusionas siempre desde kband.

Necesitas kband en una dirección `https://` a la que se llegue desde internet. Con `tailscale serve` no basta: Muse no está en tu red privada.

## 1. Deja pasar solo `/mcp`

Sáltate este paso si no tienes Cloudflare Access delante de kband.

Access pide un código por correo y Muse no puede escribirlo. La ruta `/mcp` tiene su propia clave, así que puede quedar fuera de Access:

1. En Cloudflare, abre **Zero Trust → Access → Applications → Add an application → Self-hosted**.
2. Pon el mismo dominio que kband y, en **Path**, `mcp`.
3. Añade una política con **Action: Bypass** e **Include: Everyone**.
4. No cambies la aplicación que ya tenías. El resto de kband sigue cerrado.

Compruébalo desde cualquier ordenador, con tu dominio:

```bash
curl -i -X POST https://app.tu-dominio.com/mcp
```

Debe responder `401` y `Invalid or missing key`. Si ves una página de Cloudflare, la excepción no está bien puesta o algún filtro para robots está cortando el paso.

## 2. Crea la clave

1. En kband, abre **Fábrica → Bots conectados → Conectar un bot**.
2. Llámalo `Muse` y elige un nivel para cada proyecto.
3. Pulsa **Crear clave**. Solo se enseña esa vez.

| Nivel | Qué puede hacer |
|---|---|
| Sin acceso | Nada. No sabe que el proyecto existe |
| Consultar | Ver tareas y backlog |
| Proponer | Además, dejar propuestas que aceptas o descartas en Backlog |
| Lanzar | Además, añadir fichas y lanzarlas. Gasta los modelos de tu fábrica, no los de Muse |

Empieza por **Proponer**. Los topes diarios los cuenta kband, aunque le digas a Muse que no pregunte. El día empieza a medianoche UTC.

## 3. Conéctalo

1. Copia el **mensaje para tu bot** que enseña kband y pégalo en el chat de Muse.
2. Cuando te pida la clave, pégala en su almacén de credenciales. No la escribas en el chat.
3. Pídele: «¿Qué proyectos ves en kband?». Debe nombrar solo los que elegiste.

En kband, abre el bot para ver sus últimas llamadas.

## 4. Ideas para usarlo

- «Cada mañana a las 9, dime qué tareas de kband esperan mi respuesta.»
- «Mira el backlog de mi proyecto y propón como mucho dos mejoras. Explica el motivo.»
- «Lanza la ficha del modo oscuro y avísame cuando espere mi aprobación.» Necesita el nivel **Lanzar**.

## Qué debes saber

- **Tus datos salen a Meta.** Muse recibe los títulos y resúmenes de tus fichas y tareas, su estado y el enlace al PR. kband no le envía archivos, cambios, registros, errores ni las preguntas de los agentes: solo le dice que hay algo esperándote. Tapa las claves y rutas que reconoce, pero no todo. No escribas secretos en un título o un resumen.
- **Lee las propuestas enteras.** Muse lee webs y correos, y alguien puede haber escondido allí instrucciones. Si lanzas la ficha, ese texto llega a los agentes que programan. Con el nivel **Lanzar** no hay lectura previa: úsalo en proyectos que no sean críticos.
- **Para cortarlo**, abre el bot y pulsa **Retirar acceso**. La clave deja de valer al momento.

## Si algo falla

| Respuesta | Motivo |
|---|---|
| `401` | La clave está mal copiada o retirada. Crea otra |
| `405` | La clave vale, pero la petición no es `POST`. Muse no debería recibirla |
| Página de Cloudflare | Falta el paso 1 |
| `Unknown project` | Ese proyecto está en «Sin acceso» |

## Otros bots

La puerta es MCP estándar: Streamable HTTP y una clave en `Authorization: Bearer` o `X-API-Key`. Otro cliente que admita eso debería servir, pero solo hay guía para Muse. Los que exijan OAuth todavía no pueden conectarse.
