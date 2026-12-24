# Plan · Spec 50

## Reparto
| Pieza | Qué hace | Archivo |
|---|---|---|
| Texto del estado | Funciones puras: de registros de kband a texto acotado | `core/project_state.py` |
| Entrada desde kband | Reúne los datos, añade el estado a cada mensaje y abre hilos sobre tareas | `adapters/chat_state.py` |
| Fichas | Sus hilos nuevos también llevan el estado | `adapters/chat_cards.py` |
| Motor | Decide si el agente ya lo conoce y lo pone antes de la pregunta | `core/chat.py` |
| Almacén | Hilos sobre tareas; última nota de estado | `adapters/sqlite_chat_store.py` |

`web_api.py` solo monta el router. El reenvío genérico deja de aceptar `POST threads` y `messages`: ahora pasan por kband.

## Datos
- Mensaje al servicio: `state = {text, at, unread}`; `unread` dice que no se pudo leer. `text` se compara por huella, junto con la sesión del agente; `at` es la hora para la persona y el agente, y no cuenta como cambio.
- Nota `state` en el hilo: `{reason, at, seen}`, con `unread` si no se pudo leer. `seen` es la huella y solo se escribe si el turno terminó bien; así un turno roto, o un reinicio a mitad, hace que se repita.
- `thread_items.kind` (`card` por defecto, `task`): migración con `ALTER TABLE` si falta la columna. `about` es `{item_id, title}` o `{task_id, title}`.

## Rutas de kband
| Ruta | Qué hace |
|---|---|
| `POST /api/chat/threads`, `POST /api/chat/threads/{id}/messages` | Igual que antes, con el estado |
| `GET` y `POST /api/chat/tasks/{task}/threads` | Hilos de una tarea |

El cuerpo admite `time_zone`, la del navegador, para escribir las horas como las ve la persona. Una zona desconocida es UTC.

## Convivencia con los bloques 3 y 4
Solo lectura de `TaskRecord`, `StepRunRecord`, `diagnose_retry`, `list_audit_reports` y `balance`. En pantallas de tarea, una línea en `ThreadTab.tsx`.

## Seams
Texto puro; motor con agente simulado; los dos servidores reales unidos; navegador contra ambos.
