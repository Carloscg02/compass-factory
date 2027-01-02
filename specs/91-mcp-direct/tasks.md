# Tasks 91 · `BotLevel.DIRECT` («Dirigir») en `/mcp`

- [x] **T1 · HITL puro (`core/mcp_hitl.py`) y Gobernanza (`core/merge_governance.py`)**
  - Crear `src/compass_factory/core/mcp_hitl.py` con `HitlMode`, `HitlError`, `HitlTicket` (con `bot_id`, `out_of_band_required` y `decision_fingerprint`) y `HitlGate` (modo por defecto `HYBRID`, fail-closed sin `on_code` o si `on_code` falla cuando `out_of_band` es obligatorio, TTL, 3 intentos, binding a `bot_id`).
  - Actualizar `is_valid_human_actor` en `src/compass_factory/core/merge_governance.py` para aceptar `mcp:operator+hitl` y seguir rechazando cualquier otro `mcp:*`.
  - Tests unitarios en `tests/test_mcp_direct.py` (RED -> GREEN).
  - Prueba Observada: `pytest tests/test_mcp_direct.py tests/test_human_approval_merge.py` PASS (`mcp:operator+hitl` aceptado, otros `mcp:*` rechazados, `HitlGate` hybrid/OOB/inline/TTL/3 intentos/fail-closed verificados).

- [x] **T2 · Dominio `BotLevel.DIRECT` y operaciones de operador (`core/bots.py`, `adapters/notifiers.py`)**
  - Añadir `BotLevel.DIRECT = "direct"`, `Bot.has_direct()`, `OperatorCallbacks` y métodos de operador en `core/bots.py` con aislamiento estricto por proyecto y ruta física (`grant.level == BotLevel.DIRECT` + `Path(repo_path).resolve()`), rate limit, auditoría `bot_calls` e integración `HitlGate`.
  - Formatear `event_type == "mcp_hitl_code"` en `src/compass_factory/adapters/notifiers.py`, excluirlo de `JsonlFileNotifier` y añadir `resolve_oob_notifiers`.
  - Verificar que `core/` no importa de `adapters/` (`tests/test_architecture_lint.py`).
  - Prueba Observada: `pytest tests/test_mcp_direct.py tests/test_architecture_lint.py` y `ruff check src/ tests/` PASS (`TID251` sin infracciones, aislamiento de proyectos y alias reasignados verificado).

- [x] **T3 · Servidor `/mcp` unificado (`adapters/mcp_door.py`) y cableado (`adapters/web_api.py`, `adapters/bots_api.py`, `cli.py`)**
  - Añadir `build_direct_mcp_server(desk)` con las 18 herramientas de operador, `_meta.ui.resourceUri = "ui://kband/status"` en `factory_status`, y recurso `ui://kband/status` (`text/html;profile=mcp-app`, HTML escapado, `--muted-foreground`, auditado en `bot_calls`).
  - Actualizar `McpDoor` para despachar claves `direct` al servidor de operador y mantener claves `read`/`propose`/`launch` en el servidor Spec 63 sin cambios.
  - Cablear `OperatorCallbacks`, revalidación atómica bajo `TaskGuard`, `HitlGate` y Telegram OOB en `adapters/web_api.py` y `cli.py`.
  - Prueba Observada: `pytest tests/test_mcp_direct.py tests/test_mcp_bots.py` PASS (Streamable HTTP end-to-end para CA-1..CA-6, OOB fail-closed, deriva de estado y no-regresión Spec 63).

- [x] **T4 · Frontend `BotsPanel` (`web/src/api/types.ts`, `web/src/features/factory/BotsPanel.tsx`)**
  - Añadir `"direct"` a `BotLevel` y «Dirigir» en `BotsPanel.tsx`, ocultando límites diarios para `direct` y actualizando el aviso de privacidad cuando hay grant `direct`.
  - Añadir/actualizar tests unitarios de `BotsPanel` en `web/tests/unit/bots.test.tsx`.
  - Prueba Observada: `npm --prefix web run typecheck && npm --prefix web run lint && npm --prefix web run check:tokens && npm --prefix web run test` PASS (`124 file(s) scanned, 0 violations`, `355 passed`).

- [x] **T5 · Verificación integral y Auditoría independiente**
  - Ejecutar `pytest`, `ruff check`, `compass check` y suite `web/`.
  - Lanzar Auditor independiente (Codex `gpt-6.3-astra` medium, read-only) para emitir veredicto formal `APPROVED`.
  - Prueba Observada: Auditor independiente (Codex `gpt-6.3-astra`, `medium`, read-only) emitió `APPROVED` tras verificar `pytest` (83 passed), `ruff check` (All checks passed), `compass check` (COMPASS_CHECK_PASSED), `web/` (`typecheck`, `lint`, `check:tokens` 0 violations, Vitest 355/355) y aislamiento de rama respecto a `origin/master` (`4030762`).
