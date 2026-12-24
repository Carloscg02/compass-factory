# Plan · Spec 42

- `deploy/chat.sh`: Bash sin dependencias nuevas. Se copia a `/opt/kband-chat`, propiedad de root, con las unidades y los binarios `uv` y `opencode`.
- Cada versión va en `/opt/kband-chat/releases/<commit>` con su propio Python, y `current` apunta a la activa. La marca de versión lista está fuera, donde la cuenta del chat no puede escribir.
- `on` y `off` toman el cerrojo de `scripts/promote.py`.
- Un único cambio en kband: `compass-serve.service.d/70-chat.conf`, que añade el archivo del secreto.
- `kband-chat-repos.timer` trae cada 10 minutos los cambios de los repositorios que lee el agente.
- `tests/test_chat_deploy.py`: servidor simulado en una jaula, con kband y el chat reales.
