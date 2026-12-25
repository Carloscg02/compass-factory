# Plan · Spec 55

## Decisiones
- **El inicio de sesión lo hace el programa de cada proveedor**, dentro de su jaula y con una carpeta vacía por repositorio. kband solo lee de su salida el enlace y el código, y le pasa lo que pegue la persona. No guarda ni ve la credencial.
- **Claude, sin adaptador**: `claude_acp.py` traduce entre ACP y `claude -p`. Un proceso por mensaje, sin memoria ocupada entre medias. Arranca con `--restricted` y solo `Read`, `Grep` y `Glob`: no puede abrir una terminal ni leer fuera del repositorio.
- **Antigravity, por ACP** (`agy acp`), con reglas que deniegan terminal, escritura y MCP. Las carpetas `.agents` y `.gemini` del repositorio se tapan: si no, ejecuta los ganchos y servidores que traigan.
- **La clave de API de Claude sigue** con `deploy/chat.sh login claude`. Conectar la suscripción la sustituye.
- **Cada mensaje sigue contando** en `budget.chat_calls`, aunque lo pague la suscripción.

## Archivos
`adapters/chat_agents.py` (jaula y opencode), `adapters/chat_installed.py` (Codex, Claude y Antigravity), `adapters/claude_acp.py`, `adapters/chat_login.py`, `chat_service.py`, `chat_proxy.py`; web `Accounts.tsx`.
