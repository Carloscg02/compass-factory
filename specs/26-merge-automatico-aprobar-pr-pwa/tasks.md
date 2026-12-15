# Tasks — Spec 26: Merge Automático al Aprobar PR (`26-merge-automatico-aprobar-pr-pwa`)

**Spec**: [spec.md](spec.md) · **Plan**: [plan.md](plan.md)  
**Ciclo obligatorio**: `RED -> GREEN -> REFACTOR` + **Prueba Observada** en consola por tarea.

---

- [x] **T1 — Configuración, `GhPrDelivery`, `approve_task` y sincronización de backlog (`CA-1`, `CA-2`, `CA-3`)**
  - **Seam de Pruebas**: `tests/test_human_approval_merge.py`
  - **Archivos Objetivo**: `src/compass_factory/core/models.py`, `src/compass_factory/adapters/config_loader.py`, `src/compass_factory/adapters/gh_pr_delivery.py`, `src/compass_factory/core/orchestrator.py`, `src/compass_factory/core/backlog.py`
  - **Pasos TDD**:
    1. **RED**: Escribir tests para `DeliveryConfig.merge_on_human_approval`, cascada YAML, merge directo (`pr_merged`) y fallback a `--auto` (`pr_auto_merge_enabled`) ante checks requeridos pendientes sin falsear errores reales, `approve_task(..., merge=True|False|None)` respetando `pause_after_spec` sin fusionar checkpoints intermedios, registro en `step_runs` y `BacklogService.sync_task_status`.
    2. **GREEN / REFACTOR**: Implementar en `models.py`, `config_loader.py`, `gh_pr_delivery.py`, `orchestrator.py` y `backlog.py`.
  - **Prueba Observada**: `.venv/bin/pytest tests/test_human_approval_merge.py tests/test_pr_delivery_and_config.py tests/test_backlog_store_and_service.py -v && .venv/bin/ruff check src tests` -> `29 passed in 0.54s`, `All checks passed!`.

- [x] **T2 — CLI, REST API y Telegram (`CA-4`)**
  - **Seam de Pruebas**: `tests/test_human_approval_merge.py`
  - **Archivos Objetivo**: `src/compass_factory/cli.py`, `src/compass_factory/adapters/web_api.py`, `src/compass_factory/adapters/notifiers.py`, `src/compass_factory/core/telegram_bot.py`
  - **Pasos TDD**:
    1. **RED**: Añadir tests de integración para `factory approve --merge/--no-merge`, `POST /api/tasks/{id}/approve` con `merge` y sync inmediato del backlog a `DONE`, botones `approve_merge:` / `approve:` en `TelegramNotifier` solo en aprobaciones finales/PR, y manejo en `TelegramBotService` (`/approve --merge`, `/approve_merge`, callback `approve_merge:`).
    2. **GREEN / REFACTOR**: Cablear CLI, FastAPI y Telegram manteniendo retrocompatibilidad de llamadas previas sin parámetro `merge`.
  - **Prueba Observada**: `.venv/bin/pytest tests/test_human_approval_merge.py tests/test_web_api_auth_and_rest.py tests/test_web_api_backlog.py tests/test_telegram_bot_and_cli.py tests/test_telegram_client_and_notifiers.py tests/test_telegram_decision_buttons.py -v && .venv/bin/ruff check src tests` -> `32 passed in 9.01s`, `All checks passed!`.

- [x] **T3 — Controles en PWA `kband` cumpliendo UI Design Gate (`CA-5`)**
  - **Seam de Pruebas**: `web/tests/unit/AttentionBlock.test.tsx`, `web/tests/e2e/attention.spec.ts`, `web/tests/e2e/task-detail.spec.ts`
  - **Archivos Objetivo**: `web/src/api/endpoints.ts`, `web/src/hooks/useTasks.ts`, `web/src/features/attention/AttentionBlock.tsx`
  - **Pasos TDD**:
    1. **RED**: Crear `AttentionBlock.test.tsx` verificando `Aprobar y mergear` (`merge: true`) y `Solo aprobar` (`merge: false`) en `risk_gate`/PR, botón único `Aprobar` en `pause_after_spec`, e invalidación de `queryKeys.backlogRoot`.
    2. **GREEN / REFACTOR**: Actualizar `endpoints.ts`, `useTasks.ts`, `AttentionBlock.tsx` y E2E (`attention.spec.ts`, `task-detail.spec.ts`) verificando tokens, typecheck, Vitest, build y Playwright (`375x812` y `1280x800`).
  - **Prueba Observada**: `npm --prefix web run check:tokens && npm --prefix web run typecheck && npm --prefix web test && npm --prefix web run build && npm --prefix web run test:e2e -- tests/e2e/attention.spec.ts tests/e2e/task-detail.spec.ts` -> `0 violations` (`79` files), `tsc -b --noEmit` limpio, `17` archivos Vitest (`69 passed`), build OK y `16 passed (26.6s)` en Playwright (`mobile` `375x812` y `desktop` `1280x800`).

- [x] **T4 — Verificación global y puerta de calidad (`CA-6`)**
  - **Seam de Pruebas**: Suites completas `pytest`, `ruff check src tests`, `web` checks + E2E y `compass check`
  - **Pasos**: Ejecutar todas las verificaciones Python y frontend tras la auditoría y registrar salida real observada.
  - **Prueba Observada**: `.venv/bin/pytest -q --tb=short && .venv/bin/ruff check src tests && npm --prefix web run check:tokens && npm --prefix web run typecheck && npm --prefix web run lint && npm --prefix web test && npm --prefix web run build` -> `614 passed, 1 warning in 64.57s`, `All checks passed!`, `0 violations` (`79` files), `tsc` limpio, `eslint` limpio, Vitest `17` archivos (`69 passed`), build OK; Playwright `npm --prefix web run test:e2e -- tests/e2e/attention.spec.ts tests/e2e/task-detail.spec.ts --workers=4` -> `16 passed (22.3s)` (`mobile` `375x812` y `desktop` `1280x800`); `compass check` -> `COMPASS_CHECK_PASSED` (`131` tareas).
