# Módulo Vertical: `prespec-discovery-session` (`Spec 06`)

> **Spec de referencia**: [`specs/06-prespec-discovery-session/spec.md`](../../../specs/06-prespec-discovery-session/spec.md)  
> **Estado**: Implementado, verificado (`140 passed` totales) y auditado (`VERDICT: APPROVED`).

---

## 1. Capacidad Funcional
Sesión conversacional Pre-Spec (Fase 0 de Discovery multi-turno en Telegram) persistida en `factory.db` SQLite WAL: el operador inicia una conversación sobre un alias autorizado (`/new <alias> <idea>` o `/discover`), conversa en modo `read_only=True` con el rol `discovery` (fallback automático a `spec_writer`) inspeccionando el repositorio y `docs/brain/` (incluyendo detección temprana de impactos en ADRs/arquitectura), poda automáticamente sesiones cerradas de más de `30` días, y al confirmar (`🚀 Lanzar`, `⏸️ Lanzar + pausa Spec`, `/confirm`) inyecta `context_brief` en `spec`/`build` (y opcionalmente `pause_after_spec` por tarea).

---

## 2. Corte Vertical (Dominio → Puertos → Adaptadores → CLI)

1. **Dominio puro (`src/compass_factory/core/`)**:
   - [`models.py`](../../../src/compass_factory/core/models.py): añade `DiscoveryStatus` (`ACTIVE`, `CONFIRMED`, `DISCARDED`), `DiscoveryTurn`, `DiscoverySessionRecord`, y los campos opcionales `context_brief: str | None = None` y `pause_after_spec: bool = False` en `TaskRecord`.
   - [`discovery.py`](../../../src/compass_factory/core/discovery.py): `DiscoveryService`, `build_discovery_prompt` (chequeo de `docs/brain/decisions/index.md` y `architecture.md`) y `parse_discovery_response` (extracción de `---DISCOVERY_BRIEF--- ... ---END_DISCOVERY_BRIEF---` con fallback determinista), resolución `discovery -> spec_writer`, `read_only=True` con restauración de snapshot, poda automática (`retention_days=30`), sesión única `ACTIVE` por `chat_id` y síntesis de `context_brief`/`title` en `confirm_session`.
   - [`orchestrator.py`](../../../src/compass_factory/core/orchestrator.py): extiende `enqueue_task` con `context_brief` y `pause_after_spec`, inyecta `Agreed Pre-Spec Discovery Brief:` en `build_stage_prompt` (`spec` y `build`) y evalúa pausa por tarea en `_execute_stage_loop`.
   - [`telegram_bot.py`](../../../src/compass_factory/core/telegram_bot.py): añade comandos `/new`, `/discover`, `/confirm [--pause-after-spec]`, `/discard`, unifica `_resolve_repo_target` anti-*path-traversal*, teclado inline de 2 filas (`disc_launch:`, `disc_launch_pause:`, `disc_discard:`) con validación `session.chat_id == update.chat_id`, y enrutamiento de texto libre (`/` -> `_pending_feedback` -> sesión Discovery `ACTIVE`).
2. **Puertos (`src/compass_factory/ports/`)**:
   - [`discovery_store.py`](../../../src/compass_factory/ports/discovery_store.py): `DiscoveryStorePort` (`Protocol`) con CRUD transaccional y `prune_discovery_sessions`.
   - [`task_store.py`](../../../src/compass_factory/ports/task_store.py): añade kwargs opcionales `context_brief` y `pause_after_spec` en `create_task`.
3. **Adaptadores (`src/compass_factory/adapters/`)**:
   - [`sqlite_store.py`](../../../src/compass_factory/adapters/sqlite_store.py): migración idempotente `PRAGMA table_info(tasks)` para `context_brief` y `pause_after_spec`, tabla `discovery_sessions` + índice `idx_discovery_sessions_chat_status`, `DiscoverySessionNotFoundError`, implementación completa de `DiscoveryStorePort` bajo `BEGIN IMMEDIATE` y poda selectiva sobre sesiones `CONFIRMED`/`DISCARDED`.
4. **Adaptador de entrada CLI (`src/compass_factory/cli.py`)**:
   - [`cli.py`](../../../src/compass_factory/cli.py): instancia y cablea `DiscoveryService` en `factory telegram` y muestra `pause_after_spec` / `context_brief` en `_render_task_detail` (`factory status <task_id>`).

---

## 3. Suite de Pruebas (`tests/`)
- `tests/test_discovery_store_and_migrations.py` (migración retrocompatible desde esquema Spec 05, CRUD `DiscoveryStorePort`, guardias de transición y poda > 30 días preservando `ACTIVE`).
- `tests/test_orchestrator_context_and_pause.py` (inyección de `context_brief` en `spec`/`build` y pausa/reanudación por tarea con `pause_after_spec=True`).
- `tests/test_discovery_service.py` (fallback `discovery -> spec_writer`, `read_only=True` + reversión de escrituras ilegales por snapshot, poda automática en `start_session`, extracción de brief y resiliencia ante errores/`COOLDOWN`).
- `tests/test_telegram_discovery_and_cli.py` (`/new`, `/discover`, `/confirm`, `/discard`, anti-*path-traversal*, prioridad `_pending_feedback` > Discovery, callbacks `disc_*` con propiedad de `chat_id`, `factory telegram --once --json` contra `ThreadingHTTPServer` y `factory status`).

---

## 4. Contexto vivo read-only (`factory.db` + `git log`)
Ampliado en [`task-3267b81ade`](../../../odd/tasks/task-3267b81ade.md) con **0 llamadas LLM adicionales** para evitar que `DiscoveryService` asuma prosa desfasada de `docs/brain/handoff.md`:

- **Lectura Git acotada**: `RecentCommitsResult` (`core/models.py`) y `WorktreeManagerPort.list_recent_commits` (`ports/worktree_manager.py`, implementado en `adapters/git_worktree.py`) obtienen los últimos commits read-only de `origin/<default_branch>` (o `HEAD`).
- **Consultas filtradas en `factory.db`**: `TaskStorePort.list_tasks(..., repo_path=..., order_by_updated=...)` y `BacklogStorePort.list_backlog_items(..., order_by_updated=...)` (`adapters/sqlite_store.py`) filtran por repositorio antes de limitar y ordenan por `updated_at DESC`.
- **Inyección en `build_discovery_prompt`**: `DiscoveryService._build_live_context_block` compone un bloque compacto `live_context` con presupuestos independientes para commits recientes, tareas y backlog (sin truncamientos cruzados), instruyendo a priorizar estos hechos vivos sobre prosa potencialmente obsoleta de `handoff.md` y sin equiparar `COMPLETED` con merge cuando falte confirmación en `git log`.
- **Cobertura**: `tests/test_consolidate_and_discovery_context.py` y `tests/test_discovery_service.py`.

---

## 5. Vínculo atómico, fases y poda segura (`Spec 33` / `3.2a`)
Ampliado en [`specs/33-vinculo-discovery-tarea-backlog/spec.md`](../../../specs/33-vinculo-discovery-tarea-backlog/spec.md):
- **Composición compartida y caché**: `compose_discovery_task_brief` (puro) y `DiscoveryService.compose_session_task_brief` unifican el brief de ficha/fase padre + conversación para `confirm_session` y `BacklogService.launch_item`; `_session_ops_bundles` se conserva hasta confirmar `enqueue_task`.
- **Idempotencia atómica y fases**: `confirm_session` devuelve la misma tarea si la sesión ya está `CONFIRMED` y verifica propiedad exclusiva (sin reutilizar tarea ajena ni devolver `404` ante ficha borrada), rechaza `PHASE` (`ValueError` / HTTP `400`) y delega la creación + vínculo + transición de sesión a una única transacción `BEGIN IMMEDIATE` en `SqliteTaskStore.create_task`.
- **API y UI**: `_serialize_session` añade `backlog_item_kind` (lookup en lote `list_backlog_items(include_archived=True)` en el listado, sin N+1 ni escrituras en `GET`). `SessionChat.tsx` oculta `"Lanzar a fábrica"` en sesiones de fase y muestra `"Sesión confirmada sin tarea asociada."` cuando falta `created_task_id`; `useDiscardDiscoverySession` invalida `backlogRoot`.
- **Poda segura (`prune_discovery_sessions`)**: conserva sesiones `CONFIRMED`/`DISCARDED` antiguas si su tarea no está `COMPLETED` o si existe ficha aún sin enlazar (`repair-link`), limpia `backlog_items.discovery_session_id` al borrar y restablece `IN_DISCOVERY -> OPEN` cuando `task_id IS NULL` o la tarea previa está `CANCELLED`.

## Una frase en Discovery · spec 80

Describe qué debería cambiar para ti. Por ejemplo, «Quiero distinguir en el Hilo qué intentos fallaron por el entorno». Discovery propone resultado, criterios, pruebas y alcance. Solo debe preguntarte por decisiones de producto. El texto enviado al agente y el contexto de la tarea evitan repetir la idea inicial como primer turno. Se conserva el historial original.

Si solo vuelve texto, la conversación de kband avisa cuando la sesión carece de un borrador de contrato válido. Una respuesta vacía tampoco anuncia éxito. La hoja de lanzamiento muestra qué falta. Puedes completar la propuesta en el mismo hilo o elegir expresamente el [modo asistido](order-contract.md). Que el modelo diga «listo» nunca sustituye a la revisión del contrato. Una sesión CONFIRMED significa que se creó la tarea. Consulta el contrato congelado para saber si se confirmó el alcance.
