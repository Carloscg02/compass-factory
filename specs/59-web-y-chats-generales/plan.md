# Plan · Spec 59

## Decisiones
- **El buscador es el de cada agente.** opencode: `webfetch` y `websearch` permitidos y `OPENCODE_ENABLE_EXA=1`, que activa Exa sin clave para cualquier modelo. Claude: `WebFetch,WebSearch` en `--tools` y `--allowed-tools`. Codex: `web_search = live` en `CODEX_CONFIG`. Antigravity: `read_url(*)` permitido y `execute_url(*)` prohibido.
- **La red no cambia**: ya salían a la web por `chat_net.py`, que cierra el servidor y su red interna.
- **Un hilo sin proyecto lleva `repo` vacío** (`GENERAL`). No hay que migrar la base. El agente ve `data/blank`, una carpeta vacía en solo lectura.
- **kband no manda el estado de los proyectos** a esos hilos: gastaría contexto y es lo que se quiere mantener aparte.
- **Los avisos al agente van una vez por sesión**, antes de todo lo demás.
- `meta.general` dice si el servicio lo admite. Sin él, la pantalla no lo ofrece.

## Archivos
`core/chat.py`, `chat_agents.py`, `chat_installed.py`, `claude_acp.py`, `chat_service.py`, `chat_state.py`; web `NewThread.tsx`, `ThreadView.tsx`, `ThreadOptions.tsx`, `ThreadList.tsx`, `ChatView.tsx`, `types.ts`.
