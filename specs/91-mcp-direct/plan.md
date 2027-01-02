# Plan 91 · `BotLevel.DIRECT` («Dirigir») en `/mcp`

## Alineación Arquitectónica y ADR Gate
- **ADR-0001 (Hexagonal + TID251):** La lógica pura de HITL (`core/mcp_hitl.py`), gobernanza de merge (`core/merge_governance.py`) y permisos/operaciones de operador (`core/bots.py`) vive en `core/` sin importar de `adapters/`. El cableado concreto con `TaskGuard`, `Orchestrator`, `BacklogService`, `ArtifactStore` y `NotifierPort` se inyecta desde `adapters/web_api.py`.
- **ADR-0002 (Motor intacto):** No se toca `orchestrator.py`, `discovery.py`, `verification.py`, `retry.py` ni runners.
- **ADR-0003 (PWA y tokens):** `BotsPanel.tsx` reutiliza los primitivos existentes y tokens de `docs/brain/design.md`.
- **Decisión ADR:** No requiere ADR nuevo.

## Referencia de contrato validado (solo lectura)
- `/home/carlos/kband-antigravity/src/compass_factory/t3_bridge/hitl.py`
- `/home/carlos/kband-antigravity/src/compass_factory/t3_bridge/server.py`
- `/home/carlos/kband-antigravity/tests/test_t3_mcp_bridge.py`

## Diseño por módulos

### 1. `src/compass_factory/core/mcp_hitl.py` (nuevo, puro, sin I/O)
- Promover `HitlMode` (`HYBRID` por defecto, `OUT_OF_BAND`, `INLINE`), `HitlError`, `HitlTicket` (con `bot_id: str` y `out_of_band_required: bool`), y `HitlGate`.
- Reglas de seguridad adicionales sobre el prototipo:
  - `prepare(...)` recibe `bot_id: str`. Si `requires_out_of_band(merge=merge, risk_level=risk_level)` es `True`:
    - Si `on_code` es `None`, lanza `HitlError` (fail-closed) y no almacena ni emite ticket.
    - Si `on_code(ticket, code)` lanza excepción, el ticket no queda utilizable (se elimina/no se guarda) y propaga `HitlError` (fail-closed).
    - `inline_code` es `None`.
  - Si `requires_out_of_band(...)` es `False`: devuelve `(ticket, code)` inline (y opcionalmente notifica si se desea, pero no falla si `on_code` es `None`).
  - `verify(ticket_id, code, *, expected_action, bot_id, option=None)` comprueba también `ticket.bot_id == bot_id`, TTL, `consumed`, máximo 3 intentos (`hmac.compare_digest`), y rango de `option` en `decide`.

### 2. `src/compass_factory/core/merge_governance.py`
- En `is_valid_human_actor(actor)`: aceptar explícitamente `channel == "mcp" and principal == "operator+hitl"`.
- Cualquier otro actor `mcp:*` (p. ej. `mcp:bot`, `mcp:operator`, `mcp:muse`) sigue rechazado.

### 3. `src/compass_factory/core/bots.py`
- Añadir `BotLevel.DIRECT = "direct"` al final de `BotLevel` (así `DIRECT.allows(LAUNCH/PROPOSE/READ)` es `True` y ningún otro nivel permite `DIRECT`).
- Añadir `Bot.has_direct(self) -> bool`: `any(g.level == BotLevel.DIRECT for g in self.grants)`.
- Definir un contrato de callbacks inyectables (`OperatorCallbacks` dataclass o protocolo ligero en `core/bots.py`, sin importar `adapters/`) para que `BotDesk` (o un colaborador `OperatorDesk` accesible desde `BotDesk`) ejecute las 18 operaciones de operador respetando siempre:
  - Autenticación por `bot_id` + rate limit (`CALLS_PER_MINUTE`) + registro de auditoría en `bot_calls` (`ok` / `refused` / `error`).
  - Aislamiento por proyecto: una clave `direct` solo opera sobre proyectos donde tenga `grant.level == BotLevel.DIRECT` (y para consultas agregadas como `factory_status`, `list_projects`, `list_backlog`, `list_proposals`, `list_tasks`, filtra resultados estrictamente a los proyectos donde el bot tiene `DIRECT`).
  - `update_backlog_item`: acepta `title`, `summary`, `details_md`, `priority`, `status` (`OPEN`/`IN_DISCOVERY`/`QUEUED`/`DONE`/`ARCHIVED`).
  - `prepare_approval` / `confirm_approval` y `prepare_decision` / `confirm_decision` integrados con `HitlGate`:
    - `confirm_approval` con `merge=True` exige `ticket.out_of_band_required is True` antes de aprobar con `approved_by="mcp:operator+hitl"`.
    - `confirm_approval` con `merge=False` aprueba con `approved_by="mcp:operator"` (o `"mcp:operator+hitl"` si fue OOB, pero `merge=False` no requiere actor humano de merge; usar `"mcp:operator+hitl"` cuando `out_of_band_required` y `"mcp:operator"` o `"mcp:operator+hitl"` en general — usar `"mcp:operator+hitl"` para mantener trazabilidad uniforme si pasa `merge_governance` en ambos casos, siempre exigiendo `out_of_band_required=True` cuando `merge=True`).

### 4. `src/compass_factory/adapters/notifiers.py`
- Añadir formateo limpio en `TelegramNotifier` (y `ConsoleNotifier` si aplica) para `event_type == "mcp_hitl_code"`, mostrando el código efímero, la acción (`approve`/`decide`), `task_id`, `stage`, `merge` y TTL en segundos.

### 5. `src/compass_factory/adapters/mcp_door.py`
- Mantener `build_mcp_server(desk)` intacto para bots Spec 63 (`read`/`propose`/`launch`).
- Añadir `build_direct_mcp_server(desk)` que expone las 18 herramientas de operador, `_meta={"ui": {"resourceUri": "ui://kband/status"}}` en `factory_status`, y el recurso `@server.resource("ui://kband/status", mime_type="text/html;profile=mcp-app")` con HTML escapado y `--muted-foreground` (filtrando por los proyectos `direct` del bot autenticado usando `ctx: Context` o el estado de request).
  - Nota sobre el recurso MCP y el contexto de request: verificar cómo el SDK `mcp` (`MCPServer`) pasa `Context` a `@server.resource(...)` o usar un `contextvars.ContextVar[str | None]` establecido por `McpDoor.__call__` con `bot.bot_id` para que tanto tools como resources puedan leer el `bot_id` autenticado de forma segura y aislada por coroutine.
- En `McpDoor.running()`: iniciar ambos servidores (`_bot_app` y `_direct_app`) con `AsyncExitStack` (o `async with` anidados) y en `McpDoor.__call__` despachar a `_direct_app` si `bot.has_direct()` y a `_bot_app` en caso contrario.

### 6. `src/compass_factory/adapters/web_api.py` y `adapters/bots_api.py`
- Cablear `OperatorCallbacks` y `HitlGate(mode=HitlMode.HYBRID, on_code=...)` en `create_web_app`, usando `ctx.notifier` como sink OOB (solo si existe un notificador configurado que no sea `NullNotifier` o según configuración: en `create_web_app`, si `ctx.notifier` está presente y es real / no `NullNotifier`, enviar `NotificationEvent(event_type="mcp_hitl_code", ...)`; permitir inyección/override en tests).
- Verificar `bots_api.py`: `BotLevel` ya se valida automáticamente; asegurar que `daily_proposals`/`daily_launches` no fallen al crear/editar un grant `direct`.

### 7. Frontend (`web/src/api/types.ts` y `web/src/features/factory/BotsPanel.tsx`)
- Añadir `"direct"` a `BotLevel` en `web/src/api/types.ts`.
- En `BotsPanel.tsx`:
  - Añadir `{ value: "direct", label: "Dirigir" }` a `LEVELS`.
  - Añadir hint en `LEVEL_HINT`: `"Control operativo total en este proyecto: backlog, tareas, diffs, decisiones y aprobaciones (con confirmación extra al fusionar)."`
  - Ocultar los selectores de límites diarios cuando `grant.level === "direct"` (solo mostrar para `propose` y `launch`).
  - Actualizar el texto informativo del pie del sheet cuando exista algún grant `direct` para que sea veraz (no decir "Ningún bot puede aprobar ni fusionar" si la clave tiene `Dirigir`).

## Estrategia de verificación
1. `pytest tests/test_mcp_direct.py tests/test_mcp_bots.py tests/test_architecture_lint.py`
2. `ruff check src/ tests/`
3. `npm --prefix web run typecheck && npm --prefix web run lint && npm --prefix web run check:tokens && npm --prefix web run test`
4. Auditoría independiente en contexto limpio (Codex `gpt-6.3-astra`, `reasoningEffort: "medium"`).
