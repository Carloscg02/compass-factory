# Plan Técnico — Spec 26 (`26-merge-automatico-aprobar-pr-pwa`)

> **UI Design Gate**: Respetar `docs/brain/design.md` (`precision-light` + dark, 1 botón `primary`, tokens exactos, sin `hex`/`px` mágicos).

---

## Seam 1 — Núcleo, Configuración y `GhPrDelivery` (`T1`)
1. `src/compass_factory/core/models.py`: añadir `merge_on_human_approval: bool = False` a `DeliveryConfig`.
2. `src/compass_factory/adapters/config_loader.py`: leer `merge_on_human_approval` en `_parse_delivery`.
3. `src/compass_factory/adapters/gh_pr_delivery.py`: en `deliver_pr(..., auto_merge=True)`:
   - Ejecutar `gh pr merge <pr_url> --<merge_method> [--delete-branch]`.
   - Si falla con error de política de rama / checks requeridos pendientes (patrones acotados: `not mergeable`, `required status`, `status check`, `base branch policy`, `branch protection`, `auto-merge`, `--auto`), ejecutar `gh pr merge <pr_url> --auto --<merge_method> [--delete-branch]` y devolver `PrDeliveryResult(..., merged=False, action="pr_auto_merge_enabled")`.
   - Ante conflictos reales u otros errores, propagar `PrDeliveryError`.
4. `src/compass_factory/core/orchestrator.py`:
   - Añadir `merge: bool | None = None` a `approve_task`.
   - Cuando `next_stage is None`, calcular `should_merge = merge if merge is not None else effective_config.delivery.merge_on_human_approval` y pasar `auto_merge=should_merge` a `deliver_pr`.
   - Registrar `f"{res.action}: {res.pr_url}"` en `step_runs` y emitir el estado de entrega/merge en la notificación `task_approved`.
   - En checkpoints intermedios (`next_stage is not None`), `merge` no dispara entrega ni merge alguno.
5. `src/compass_factory/core/backlog.py`: añadir `sync_task_status(task_id)` recorriendo el ítem vinculado (si existe) y aplicando `_sync_item_with_task(item)` de forma idempotente.

## Seam 2 — CLI, REST API y Telegram (`T2`)
1. `src/compass_factory/cli.py`: añadir `--merge / --no-merge` (`merge: bool | None = None`) a `approve_command`, invocar `orchestrator.approve_task(..., merge=merge)` y sincronizar ítem de backlog vinculado si existe.
2. `src/compass_factory/adapters/web_api.py`: añadir `merge: bool | None = None` a `_ApproveBody`, pasar `merge=body.merge` a `approve_task` y llamar a `backlog_service.sync_task_status(updated.task_id)` tras completar.
3. `src/compass_factory/adapters/notifiers.py`: en `task_awaiting_approval` sin `decision_options`, cuando `event.stage_id == "risk_gate"` o `event.pr_url`, mostrar `✅ Aprobar y mergear` (`approve_merge:<id>`) + `✅ Solo aprobar` (`approve:<id>`); en checkpoints intermedios conservar el teclado original de 1 botón (`✅ Aprobar`).
4. `src/compass_factory/core/telegram_bot.py`:
   - En `/approve`: aceptar bandera opcional `--merge` tras `<task_id>`.
   - Añadir `/approve_merge <task_id> [note]` y callback `approve_merge:<task_id>`.
   - Sincronizar backlog vinculado cuando `updated.status == TaskStatus.COMPLETED` e informar del resultado del merge (`step_runs` reciente de `pr_delivery`).

## Seam 3 — PWA `kband` (`T3`)
1. `web/src/api/endpoints.ts`: ampliar `approveTask(taskId, note?, merge?)`.
2. `web/src/hooks/useTasks.ts`: ampliar `useApproveTask` con `merge?: boolean` e invalidar `queryKeys.backlogRoot` en `onSuccess`.
3. `web/src/features/attention/AttentionBlock.tsx`: distinguir checkpoint final (`task.current_stage === "risk_gate"` o `Boolean(task.pr_url)` fuera de `pause_after_spec` en `spec`/`explore`) frente a checkpoint intermedio (`spec`/`explore`); mostrar `Pedir cambios` (`ghost`), `Solo aprobar` (`secondary`, `merge: false`) y `Aprobar y mergear` (`primary`, `merge: true`) usando únicamente componentes/tokens de `web/src/ui/`.
4. Tests frontend: `web/tests/unit/AttentionBlock.test.tsx` + actualizar `web/tests/e2e/attention.spec.ts` y `web/tests/e2e/task-detail.spec.ts` verificando `375x812`, `1280x800` y 0 errores de consola.
