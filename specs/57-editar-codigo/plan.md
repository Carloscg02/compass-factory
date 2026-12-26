# Plan · Spec 57

## Decisiones
- **El permiso es del hilo** (`threads.work`): vacío, solo lee; si no, la copia, su punto de partida y su PR. No se puede quitar: basta con otro hilo.
- **Copia completa e independiente** (`chat_work.py`), sin archivos compartidos con el repositorio. Al lado se guarda el punto de partida, que el agente no ve.
- **Los cambios se calculan en una jaula sin red**, con un índice y una configuración de git nuevos: git ejecuta programas que encuentra en la carpeta que lee.
- **Aceptar es abrir un PR** (`chat_deliver.py`), porque así pasa por la CI y la fusión sigue siendo de la persona. Lo hace kband, que tiene el acceso a GitHub; el servicio de chat no lo tiene. El árbol se monta en git, sin escribir archivos ni ejecutar nada.
- **Carpeta personal por copia**, con la cuenta como único punto común (`chat_account.py`), de la que solo vuelven los códigos renovados. En una compartida, un complemento dejado por un hilo que escribe se ejecutaría en los de solo lectura.
- **El agente termina con cada respuesta** cuando trabaja. Cuesta un arranque por mensaje y evita que algo siga escribiendo sin nadie delante.
- **Actualizar el PR suma, no sustituye**: solo se lleva lo nuevo desde la propuesta anterior. El servidor tiene git 2.34, sin `merge-tree --write-tree`, así que la unión a tres bandas se hace con `read-tree` y `merge-file`, sin escribir en la carpeta de la fábrica.
- **La huella de lo visto** (`mark`) viaja al aceptar.
- **Red por un único punto** (`chat_net.py`): la jaula ya no comparte red con el servidor. Fuera hay un proxy `CONNECT` que solo llega a la web pública. Un agente que ejecuta órdenes podría, si no, hablar con kband y con el propio chat.
- **Más tiempo al trabajar**: 60 minutos por respuesta y 15 sin decir nada, porque unas pruebas tardan y callan.

## Archivos
Nuevos: `chat_net.py`, `chat_account.py`, `chat_work.py`, `chat_deliver.py`; web `ChangesSheet.tsx`, `WorkField.tsx`. Cambian `core/chat.py`, `chat_agents.py`, `chat_installed.py`, `claude_acp.py`, `sqlite_chat_store.py`, `chat_service.py`, `chat_proxy.py`, `chat_state.py`.

De la fábrica, lo mínimo: `gh_pr_delivery.py` (consulta `state`), `web_api.py` (registrar la ruta) y `parseUnifiedDiff.ts` con `DiffFile.tsx` (nombres con espacios, enlaces y ejecutables).

De paso: `Composer.tsx` usaba un mismo botón para «Enviar» y «Detener», y pulsar justo cuando empezaba una respuesta la cortaba.
