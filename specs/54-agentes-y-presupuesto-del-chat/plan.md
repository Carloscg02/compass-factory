# Plan · Spec 54

## Recorrido de un mensaje de pago
1. kband pregunta al servicio de chat qué agentes son de pago.
2. Reserva una llamada en `factory.db` y la manda con el mensaje (`charge`).
3. El servicio la guarda con el mensaje y con el final de la respuesta, junto a los tokens.
4. Antes de la siguiente reserva, kband recoge esos tokens y cierra las que estaban abiertas.

Si el servicio rechaza el mensaje, o contesta que ya lo tenía, la reserva se retira: nadie preguntó al agente con ella. Si no contesta, se queda. También se cobra un mensaje que el servicio aceptó y el agente rechazó después, por ejemplo por una cuenta que ya no vale.

## Decisiones
- **La cuenta del chat es un encargo por mes** (`chat-2026-12`) con `chat_calls` de tope. Así usa las tablas de la 3.5b sin cambiarlas y ninguna conversación puede dejar sin llamadas a la fábrica más allá de esa parte. Como en los encargos, el tope del mes queda fijado con la primera reserva: subirlo después exige `factory budget-grant chat-2026-12`.
- **Reserva kband, no el servicio**: el servicio no ve `factory.db`, y separarlo es una decisión del ADR 0004.
- **Los gratuitos no cuentan**: con 30 llamadas al mes, contarlos pararía la fábrica por conversaciones que no cuestan nada.
- **Los paquetes se instalan aparte** en una carpeta de root (`agents/codex`, `agents/claude`), que la jaula ve en solo lectura.
- **Codex borra con `codex delete`**: el borrado de ACP solo archiva la conversación.
- **Si el agente no acepta su modelo, no contesta**: seguir con otro podría salir más caro sin que nadie lo sepa.
- **Modelo por defecto, el más barato**: `haiku` y `gpt-6-luna`. Se cambia al arrancar el servicio.

## Archivos compartidos con los bloques 3 y 4
`core/models.py` y `adapters/config_loader.py` (un campo), `adapters/sqlite_budget.py` (dos métodos nuevos) y `cli.py` (opciones de `chat-serve`, `chat-login` y la cuenta del chat en `budget-grant`).
