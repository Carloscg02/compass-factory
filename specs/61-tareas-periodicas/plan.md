# Plan · Spec 61

## Decisiones
- **El servicio de chat guarda la tarea y kband la lanza.** El servicio sabe qué toca y es quien escribe `chat.db`. kband tiene el estado de los proyectos y el presupuesto. Un hilo de fondo de `factory serve` pregunta cada 30 segundos.
- **La tarea es una columna del hilo** (`threads.schedule`, JSON): desaparece al borrarlo y no hay que unir tablas.
- **Una vez por hora prevista**: el mensaje lleva `run-<hilo>-<hora>` como `client_id`, y la hora siguiente se guarda en la misma transacción.
- **La hora siguiente se calcula desde ahora**, no desde la prevista: así lo que faltó se hace una vez.
- **Sesión nueva cada vez**, con el historial recortado que ya usa kband. La anterior se borra del agente.
- **El agente sabe la fecha y que no hay nadie delante**: no debe acabar en una pregunta.
- **`423` significa «ahora no»** y se vuelve a intentar. Cualquier otro rechazo se anota como vez perdida. Un fallo del servicio se intenta tres veces: cada intento puede reservar una llamada.

## Archivos
Nuevos: `core/chat_schedule.py` (calendario), `adapters/chat_schedule.py` (quien lanza), `web/src/features/chat/Repeat.tsx`. Cambian el motor, el almacén, el servicio, `chat_state.py`, `chat_proxy.py`, `web_api.py` y las pantallas de hilo nuevo, opciones y lista.
