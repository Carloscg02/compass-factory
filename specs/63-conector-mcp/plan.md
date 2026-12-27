# Plan · 63

- **Núcleo** · `core/bots.py`: niveles, topes, comparación de títulos y `BotDesk`, la única puerta que usan MCP y la API. Sin I/O propia.
- **Almacén** · `ports/bot_store.py` y `adapters/sqlite_bots.py`, en la misma `factory.db`, con tablas nuevas. Topes y duplicados se comprueban en la misma transacción que escribe.
- **Puerta** · `adapters/mcp_door.py`: comprueba la clave antes de leer el cuerpo y deja el bot en el `scope`. Los protocolos MCP los resuelve el SDK oficial (`mcp`, en el extra `web`). Alternativa descartada: escribir JSON-RPC a mano, porque cada bot habla una versión distinta.
- **API** · `adapters/bots_api.py`: `/api/bots` y `/api/bot-proposals`, con la sesión de kband.
- **Web** · sección «Bots conectados» en Fábrica y «Propuestas de bots» en Backlog.
- **ADR** · Encaja en 0001 y 0003. No hace falta otra: la puerta es un adaptador de entrada más.
- **Costuras** · cliente MCP real contra la aplicación, API REST y almacén SQLite real.
