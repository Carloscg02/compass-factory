# Plan · Spec 59

## Decisiones
- **El buscador es el de cada agente.** opencode: `webfetch` y `websearch` permitidos y `OPENCODE_ENABLE_EXA=1`, que activa Exa sin clave para cualquier modelo. Claude: `WebFetch,WebSearch` en `--tools` y `--allowed-tools`. Codex: `web_search = live` en `CODEX_CONFIG`. Antigravity: `read_url(*)` permitido y `execute_url(*)` prohibido.
- **La red no cambia**: ya salían a la web por `chat_net.py`, que cierra el servidor y su red interna.
- **Un hilo sin proyecto lleva `repo` vacío** (`GENERAL`). No hay que migrar la base. El agente ve `data/blank`, una carpeta vacía en solo lectura.
- **kband no manda el estado de los proyectos** a esos hilos: gastaría contexto y es lo que se quiere mantener aparte.
- **Los avisos al agente van cada vez que arranca su proceso**, antes de todo lo demás. Una sola vez por sesión dejaría fuera los hilos que ya existían.
- **Otra carpeta personal para los hilos sin proyecto**: `data/general/<agente>`. La cuenta se comparte como en las copias de trabajo (`chat_account.share`). Al borrar un hilo, el agente olvida la sesión en las dos carpetas, porque no se guarda en cuál estaba.
- **`OPENCODE_SERVER_PASSWORD` aleatoria en cada arranque.** Prohibir direcciones sería más débil: la misma se puede escribir de muchas formas.
- `meta.general` dice si el servicio lo admite. Sin él, la pantalla no lo ofrece.

## Archivos
`core/chat.py`, `chat_agents.py`, `chat_installed.py`, `claude_acp.py`, `chat_service.py`, `chat_state.py`; web `NewThread.tsx`, `ThreadView.tsx`, `ThreadOptions.tsx`, `ThreadList.tsx`, `ChatView.tsx`, `types.ts`.
