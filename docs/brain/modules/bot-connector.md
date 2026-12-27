# Conector de bots (MCP)

Un agente personal consulta la fábrica, propone fichas o las lanza desde `/mcp`. [Spec 63](../../../specs/63-conector-mcp/spec.md) y [guía de Muse](../../CONECTAR-MUSE.md).

| Pieza | Qué hace |
|---|---|
| `core/bots.py` | `BotDesk`: niveles, topes y qué texto sale. Toda regla está aquí |
| `ports/bot_store.py` y `adapters/sqlite_bots.py` | Bots, huellas de clave, propuestas, lanzamientos y llamadas, en la base de la fábrica |
| `adapters/mcp_door.py` | Comprueba la clave antes de leer nada y ofrece las seis herramientas |
| `adapters/bots_api.py` | `/api/bots` y `/api/bot-proposals`, para la persona |
| `BotsPanel.tsx` y `BotProposals.tsx` | Ajustes en Fábrica y bandeja en Backlog |

- Un bot nunca confirma el contrato del encargo. Por eso lo que lanza [no se fusiona solo](order-contract.md).
- Aprobar y fusionar no existen como herramientas. Añadirlas («Dirigir») pide otra spec y revisar `merge_governance.py`.
- Para admitir otro bot basta con probarlo y escribir su guía, salvo que exija OAuth.
- El servidor del SDK se crea en cada arranque de la aplicación: no se puede encender dos veces.
