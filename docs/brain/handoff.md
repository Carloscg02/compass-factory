# Relevo de compass-factory

- 15 de diciembre de 2026 · **Bloque 2 (Specs 24–28) 100 % completado y desplegado en producción** + fix de vigencia de evidencias en `consolidate`:
  - **Specs 24–27**: `contexto-operativo-bajo-demanda` (`f9c6602`), `contrato-criterios-discovery-planificador` (`b6cb477`), `merge-automatico-aprobar-pr-pwa` (`bf630bd`) y `auditoria-tests-y-base-red` (`ded4056` / PR #5).
  - **Spec 28** (`retry-tareas-failed-desde-etapa`, [`task-3065536067`](../../odd/tasks/task-3065536067.md), `0e3c5bb` / PR #6, CI/CD `49647977844`): recuperación `FAILED -> QUEUED` en CLI, REST, Telegram y `kband`.
  - **Fix directo de capturas ocultas**: `consolidate` solo-docs (`docs/brain/**`, `odd/**`) ya actualiza `candidate_digest` sin marcar `evidence_stale=true`.
- **Las 2 siguientes tareas antes del Bloque 3 (listas en [`backlog.md`](backlog.md))**:
  1. `sincronizacion-contexto-discovery-backlog-consolidate` — contexto vivo entre `consolidate`, `DiscoveryService` (`factory.db` + `git log`) y refresco de `BacklogService.import_from_markdown`.
  2. `aprobacion-comprensible-tarjeta-decision-kband` — resumen humano en 4 puntos + miniatura de captura en `AttentionBlock` y explicación clara de riesgo/`tampering`/Base-Red en `EvidenceTab` (encadenar tras la anterior).
- La aceptación `queue-dependencies` de la Spec 22 sigue en `shadow` solo para `compass-factory`; `task-e5c1b3b7a6` se conserva intacta como referencia de solo lectura.
- [Codex en el VPS](modules/worktree-and-agent-runners.md#codex-en-el-vps) (Specs 18–20) y [CI/CD en producción](../../deploy/README.md) operativos.
