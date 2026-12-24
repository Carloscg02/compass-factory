# Plan · Spec 51

## Reparto
| Pieza | Qué hace | Archivo |
|---|---|---|
| Almacén | Buscar, renombrar, borrar; sesiones pendientes de borrar; contador de revisiones | `adapters/sqlite_chat_store.py` |
| Motor | Quién puede borrarse, avisar a las pantallas, limpiar sesiones con calma | `core/chat.py` |
| Agente | Orden de opencode para borrar una sesión, en la misma jaula y sin repositorio | `adapters/chat_agents.py` |
| Servicio y reenvío | Tres rutas | `adapters/chat_service.py`, `adapters/chat_proxy.py` |
| Pantallas | Buscador en la lista y hoja con las opciones del hilo | `ThreadList.tsx`, `ThreadOptions.tsx` |

## Rutas
| Ruta | Qué hace |
|---|---|
| `POST /api/chat/search` `{text}` | Hasta 50 hilos con `match: [antes, acierto, después]` o nulo. Es POST para que el texto no acabe en el registro de accesos |
| `PATCH /api/chat/threads/{id}` `{title}` | Renombra |
| `DELETE /api/chat/threads/{id}` | Borra; 409 si está respondiendo |

## Decisiones
- **Búsqueda sin índice**: se recorren los mensajes en otra conexión de solo lectura y en otro hilo de ejecución. Un índice costaría en cada fragmento de respuesta. Se mide con 10 MB.
- **`counter`**: la revisión más alta que tenía un hilo borrado se guarda. Sin eso, tras reiniciar se repetirían números y una pantalla dormida se saltaría mensajes.
- **`leftovers`**: sesiones del agente que ya no usa ningún hilo. No se empieza a borrar ninguna con respuestas en marcha, y lo que falle espera al siguiente arranque u otro borrado: cada intento cuesta segundo y medio y un proceso entero.
- **`secure_delete` siempre; recorte del WAL al borrar**, sin esperar a quien lee: si no puede, se repite. Una base anterior se compacta una vez al abrirla; necesita tanto espacio libre como ocupa.
- **Aviso `deleted`** por el canal en vivo; quien no estaba conectado lo descubre al reconectar.

## Seams
Motor con agente simulado; los dos servidores reales; jaula real sin modelo; navegador contra ambos.
