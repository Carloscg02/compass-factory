# Spec 26 — Merge Automático en GitHub al Aprobar PR desde PWA, Telegram y CLI (`26-merge-automatico-aprobar-pr-pwa`)

> **Estado**: Auto-aprobada para cierre inmediato previo a Specs 27–28 · **UI Design Gate**: Activo (`docs/brain/design.md`) · **Retrocompatible al 100 % con `factory.db`**.

---

## 1. Problema y Contexto

En el incidente observado en `task-99ef092bd1` (PR #2), cuando una tarea queda en `AWAITING_APPROVAL` en `risk_gate` (con un Draft PR creado o pendiente de entrega) y el operador la aprueba explícitamente desde la PWA `kband`, Telegram o CLI (`approve_task`), `SddPipelineOrchestrator.approve_task` invoca `deliver_pr(..., draft=False, auto_merge=False)`. Como consecuencia:

1. `GhPrDelivery` pasa la PR a *Ready for review* (`pr_ready`) y la tarea transiciona a `COMPLETED` en `factory.db`, pero **no ejecuta el merge** en GitHub.
2. Si se encadenan tareas desde el móvil (`Spec 27` -> `Spec 28`), el desbloqueo por estado `COMPLETED` arranca antes de que `origin/master` contenga los commits de la tarea padre.
3. El estado del ítem de backlog vinculado puede quedar en `QUEUED` hasta que alguien consulta o lista el backlog.

---

## 2. Alcance y Reglas de Diseño

### Qué SÍ incluye
- `DeliveryConfig.merge_on_human_approval: bool = False` en `core/models.py` y parseo en cascada en `adapters/config_loader.py` (retrocompatible por defecto `False`).
- `GhPrDelivery.deliver_pr` soportando fallback determinista a `gh pr merge --auto` (`action="pr_auto_merge_enabled"`, `merged=False`) exclusivamente cuando la fusión directa queda bloqueada por *branch protection* o checks requeridos pendientes (lanzando `PrDeliveryError` ante fallos reales de conflicto, red o permisos).
- `SddPipelineOrchestrator.approve_task(..., merge: bool | None = None)` resolviendo `should_merge = merge if merge is not None else effective_config.delivery.merge_on_human_approval` únicamente en aprobaciones finales (nunca en checkpoints intermedios como `pause_after_spec`), registrando `pr_merged` / `pr_auto_merge_enabled` / `pr_ready` en `step_runs` y notificaciones.
- Sincronización inmediata del ítem de backlog vinculado (`BacklogService.sync_task_status`) al completarse la tarea aprobada desde REST API, CLI y Telegram.
- Acciones explícitas en CLI (`factory approve <task_id> [--merge/--no-merge]`), API (`POST /api/tasks/{id}/approve` con `merge: bool | None`), `TelegramNotifier` (`✅ Aprobar y mergear` / `✅ Solo aprobar` en aprobaciones finales), `TelegramBotService` (`/approve <id> [--merge]`, `/approve_merge <id>`, callback `approve_merge:<id>`), y PWA `kband` (`AttentionBlock` bajo `docs/brain/design.md`).

### Qué NO incluye
- ❌ Reemplazar la política `auto_merge_low_risk` de `RiskGate` ni habilitar `auto_merge` automático sin intervención humana en tareas `HIGH_RISK`.
- ❌ Bypass de *branch protection* o `--admin` / `--force`.

---

## 3. Criterios de Aceptación Observables

- **CA-1 · Configuración `DeliveryConfig.merge_on_human_approval` retrocompatible**
  - **Criterio**: `DeliveryConfig` expone `merge_on_human_approval: bool = False` y `CascadeConfigLoader` la resuelve en cascada sin romper configuraciones previas sin esa clave.
  - **Vehículo**: `new-seam-test` (`tests/test_human_approval_merge.py`)
  - **Esencial**: `sí`

- **CA-2 · Merge directo y fallback controlado a `--auto` en `GhPrDelivery`**
  - **Criterio**: Con `auto_merge=True` y PR lista, `GhPrDelivery.deliver_pr` fusiona (`action="pr_merged"`, `merged=True`); si GitHub bloquea el merge inmediato únicamente por checks requeridos pendientes o *branch protection*, reintenta con `gh pr merge --auto` (`action="pr_auto_merge_enabled"`, `merged=False`), y propaga `PrDeliveryError` ante errores reales de conflicto o CLI sin falsear `merged=True`.
  - **Vehículo**: `new-seam-test` (`tests/test_human_approval_merge.py`, `tests/test_pr_delivery_and_config.py`)
  - **Esencial**: `sí`

- **CA-3 · `approve_task(..., merge=...)` seguro por etapa y sincronización de backlog**
  - **Criterio**: `SddPipelineOrchestrator.approve_task` solo fusiona cuando el checkpoint es terminal (`next_stage is None`), usando `merge` explícito o `delivery.merge_on_human_approval` por defecto; jamás fusiona checkpoints intermedios (`pause_after_spec`/`spec`/`explore`) aunque se pase `merge=True`; registra `res.action` en `step_runs` y notificaciones; y `BacklogService.sync_task_status` marca `DONE` el ítem de backlog vinculado.
  - **Vehículo**: `new-seam-test` (`tests/test_human_approval_merge.py`, `tests/test_backlog_store_and_service.py`)
  - **Esencial**: `sí`

- **CA-4 · Paridad en CLI, REST API y Telegram**
  - **Criterio**: `factory approve --merge/--no-merge`, `POST /api/tasks/{id}/approve` (`merge: bool | None`) con sync de backlog, `TelegramNotifier` (doble botón `✅ Aprobar y mergear` / `✅ Solo aprobar` en `risk_gate`/PR manteniendo botón único en checkpoints de `spec`/ADR) y `TelegramBotService` (`/approve --merge`, `/approve_merge`, callback `approve_merge:`) funcionan end-to-end y reflejan si la PR quedó fusionada, en auto-merge o ready.
  - **Vehículo**: `new-seam-test` (`tests/test_human_approval_merge.py`, `tests/test_web_api.py`, `tests/test_telegram_bot.py`)
  - **Esencial**: `sí`

- **CA-5 · Controles en PWA `kband` cumpliendo el UI Design Gate**
  - **Criterio**: En aprobación final (`risk_gate` o `pr_url` presente fuera de `pause_after_spec`), `AttentionBlock` ofrece `Pedir cambios` (`ghost`), `Solo aprobar` (`secondary`, envía `merge: false`) y `Aprobar y mergear` (`primary`, envía `merge: true`) e invalida `queryKeys.backlogRoot`; en `spec`/`explore` con `pause_after_spec` muestra un único botón `Aprobar`. Cumple `docs/brain/design.md`, `check:tokens`, Vitest y Playwright (`375x812` y `1280x800`, 0 errores de consola).
  - **Vehículo**: `visual-check` (`web/tests/unit/AttentionBlock.test.tsx`, `web/tests/e2e/attention.spec.ts`, `web/tests/e2e/task-detail.spec.ts`, `npm --prefix web run check:tokens`)
  - **Esencial**: `sí`

- **CA-6 · Integridad hexagonal, cero regresiones y `compass check`**
  - **Criterio**: Toda la suite Python (`pytest`), `ruff check src tests`, el build/lint/test frontend y `compass check` pasan sin regresiones ni hardcoding personal.
  - **Vehículo**: `existing-test` (`pytest -q`, `ruff check src tests`, `npm --prefix web run build`, `compass check`)
  - **Esencial**: `sí`

### Registro de Cobertura Pendiente
- Ninguna en el alcance de Spec 26: CA-1..CA-6 quedan cubiertos por pruebas unitarias, de integración, Vitest, token-check y Playwright sin usar credenciales reales de GitHub ni producción.
