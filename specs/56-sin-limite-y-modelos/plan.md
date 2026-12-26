# Plan · Spec 56

## Decisiones
- **`budget.chat_calls` vacío o 0 significa sin tope.** `chat_budget.py` manda entonces una reserva inventada, sin tocar `factory.db`: el servicio sigue rechazando mensajes que no pasen por kband.
- **Las opciones las anuncia cada agente** (`configOptions` de ACP, categorías `model` y `thought_level`). No hay listas escritas a mano, salvo la de Claude, cuyo programa no habla ACP: `claude_acp.py` anuncia sus alias y pasa `--model` y `--effort`.
- **Se preguntan abriendo una sesión vacía** en una carpeta vacía, que se borra. Se guardan en memoria hasta que cambie la cuenta o pase una hora.
- **La elección se guarda en el hilo** (columna `options`). Se aplica antes de cada mensaje si ha cambiado. El modo de solo lectura se fija siempre después y no se puede elegir.
- **Por defecto, lo del proveedor**: se quitan los modelos bajos fijados. `--model agente=modelo` del servicio sigue mandando como valor por defecto del operador.

## Archivos
`chat_budget.py`, `core/chat.py`, `chat_installed.py`, `claude_acp.py`, `sqlite_chat_store.py`, `chat_service.py`, `chat_state.py`, `chat_cards.py`, `chat_proxy.py`; web `Choices.tsx`, `NewThread.tsx`, `ThreadView.tsx`.
