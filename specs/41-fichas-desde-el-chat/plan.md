# Plan · Spec 41

## Reparto
| Pieza | Sabe de | Archivo |
|---|---|---|
| Servicio de chat | hilos, asuntos (`about`/`created`) y propuestas | `core/chat.py`, `core/chat_draft.py`, `adapters/sqlite_chat_store.py`, `adapters/chat_service.py` |
| kband | backlog; une ambos | `adapters/chat_cards.py` |
| Backlog | texto con revisión de contenido | `core/backlog.py`, `core/backlog_link.py`, `adapters/sqlite_store.py` |

## Datos
- `thread_items(thread_id, item_id, relation, title, context)`: una fila `about` como mucho por hilo. El contexto se guarda para repetirlo si el agente pierde la sesión; no sale al navegador.
- Mensaje de tipo `draft`: el texto del agente y, si está completo, `data.card` con los campos. `data.saved` al guardarse.
- `content_rev`: huella de título, resumen, detalles y prioridad. No cambia con el estado, así que lanzar no crea conflictos falsos.
- El identificador de una ficha creada se deriva del de su propuesta: la clave primaria impide duplicarla.

## Rutas de kband
| Ruta | Qué hace |
|---|---|
| `GET /api/chat/cards/{item}/threads` | Hilos de una ficha |
| `POST /api/chat/cards/{item}/threads` | Hilo nuevo sobre la ficha |
| `POST /api/chat/threads/{id}/drafts` | Pide una propuesta (`create` o `update`) |
| `POST /api/chat/threads/{id}/drafts/{draft}/save` | Guarda lo revisado y lo anota en el hilo |

El reenvío genérico no cambia: el navegador no puede escribir contexto ni marcar propuestas.

## Orden al guardar
1. kband lee la propuesta del servicio. 2. Escribe en el backlog. 3. Lo anota en el hilo. Si falla el paso 3, repetir no duplica y completa la anotación.

## Convivencia con la spec 36 (otra sesión)
Cambia `sqlite_store.py`, `discovery.py` y `types.ts`. Aquí solo se añaden unas líneas en zonas de esos archivos que aquella no toca.

## Seams
Motor con agente simulado; servicio HTTP; los dos servidores reales unidos; navegador contra ambos.
