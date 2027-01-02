# Conector de bots y operador (MCP)

Un único servidor `/mcp` (Streamable HTTP) atiende tanto a agentes personales externos como al operador desde T3 Code, separando permisos por clave y por proyecto. [Spec 63](../../../specs/63-conector-mcp/spec.md) (`read`/`propose`/`launch`), [Spec 91](../../../specs/91-mcp-direct/spec.md) (`direct` / «Dirigir») y [guía de Muse](../../CONECTAR-MUSE.md).

| Pieza | Qué hace |
|---|---|
| `core/bots.py` | `BotDesk`: niveles (`read`, `propose`, `launch`, `direct`), topes, aislamiento por proyecto/ruta física y auditoría en `bot_calls` |
| `core/mcp_hitl.py` | `HitlGate`: tickets de un solo uso con TTL, 3 intentos y modo `hybrid` por defecto (OOB obligatorio y fail-closed para `merge=True` o `high_risk`) |
| `core/merge_governance.py` | Acepta el actor humano `mcp:operator+hitl` y rechaza cualquier otro `mcp:*` |
| `ports/bot_store.py` y `adapters/sqlite_bots.py` | Bots, huellas de clave, propuestas, lanzamientos y llamadas, en la base de la fábrica |
| `adapters/mcp_door.py` | Comprueba la clave antes de leer nada y despacha al catálogo Spec 63 (6 tools) o al catálogo operador `direct` (18 tools + recurso `ui://kband/status`) |
| `adapters/bots_api.py`, `adapters/web_api.py` y `cli.py` | `/api/bots`, `/api/bot-proposals`, cableado de `OperatorCallbacks`, revalidación bajo `TaskGuard` y entrega OOB por Telegram desde `serve` (excluido de `events.jsonl`) |
| `BotsPanel.tsx` y `BotProposals.tsx` | Ajustes en Fábrica (incl. «Dirigir» con aviso de privacidad de código/diffs) y bandeja en Backlog |

- Las claves `read`/`propose`/`launch` nunca ven ni pueden invocar herramientas de operador ni `ui://kband/status`; cualquier intento queda rechazado y auditado en `bot_calls`.
- Un bot sin `direct` nunca confirma el contrato del encargo ni fusiona ([contrato](order-contract.md)).
- En `direct`, las confirmaciones críticas (`confirm_approval` y `confirm_decision`) revalidan atómicamente estado, etapa, revisión, PR, riesgo y decisión pendiente bajo `TaskGuard`; `merge=True` y `high_risk` exigen entrega OOB efectiva (falla cerrado si falta canal).
- Los servidores del SDK se crean en cada arranque de la aplicación: no se pueden encender dos veces.
