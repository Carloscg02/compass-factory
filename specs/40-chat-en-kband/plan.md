# Plan · Spec 40

```
PWA ──/api/chat/*──▶ factory serve ──127.0.0.1 + token──▶ factory chat-serve ──stdio (ACP)──▶ agente en bwrap
     (sesión kband)   chat_proxy.py                        chat_service.py + core/chat.py
```

| Pieza | Archivo | Responsabilidad |
|---|---|---|
| Puertos | `ports/chat.py` | Contratos del almacén y del proceso del agente |
| Motor | `core/chat.py` | Turnos, límites, cancelación, reanudación, difusión. Sin red ni SQLite |
| Almacén | `adapters/sqlite_chat_store.py` | Hilos, mensajes y la revisión global; base propia, no `factory.db` |
| Agente | `adapters/acp_process.py`, `adapters/chat_agents.py` | Cliente ACP y jaula `bwrap` de solo lectura |
| Servicio | `adapters/chat_service.py` | API y flujo SSE, token obligatorio, solo local |
| Entrada | `adapters/chat_proxy.py` | Reenvío autenticado desde kband |
| Pantalla | `web/src/features/chat/` | Lista, hilo, caja de texto; tipos propios |

## Decisiones
- **Reanudar por revisión.** Cada cambio toma el siguiente número global. El cliente pide "todo lo posterior a N" y recibe elementos completos: no hay registro de eventos que podar y repetir una respuesta es inocuo.
- **Hilo y primer mensaje se crean juntos**, para que un fallo de red no deje hilos vacíos.
- **La identidad de la sesión del agente se guarda al mandarle el primer mensaje**, no al abrirla. Si no, cancelar antes dejaría el hilo apuntando a una sesión sin memoria.
- **Configuración por entorno** (`COMPASS_CHAT_URL`, `COMPASS_CHAT_TOKEN`), sin tocar `config_loader.py` ni `models.py`, que otra rama está cambiando.
- **`httpx` pasa al extra `web`**: `scripts/release.py` lo instala en cada despliegue.

## Convivencia con otras ramas
Archivos compartidos con cambios mínimos: `web_api.py` (un campo y un `include_router`), `cli.py` (una orden nueva y la lectura del entorno), `router.tsx`, `spaces.ts`, `AppShell.tsx`, `pyproject.toml`. No se toca ninguno de los que cambia `codex/36-presupuesto-por-encargo`.
