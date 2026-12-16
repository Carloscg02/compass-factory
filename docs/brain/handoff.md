# Relevo de compass-factory

- 16 de diciembre de 2026 · **Sincronización de contexto vivo completada** ([`task-3267b81ade`](../../odd/tasks/task-3267b81ade.md)):
  - **`consolidate` grounded**: `compass-odd.yaml`, `sdd.yaml`, `core/verification.py` (`format_consolidate_verification_context`) y `core/orchestrator.py` inyectan el resumen real de `VerificationEvidence` y el `source_key` vinculado (incl. sesiones Discovery `CONFIRMED`) para redactar `handoff.md` como entregado y marcar `[DONE]` en [`backlog.md`](backlog.md).
  - **Verdad viva en `DiscoveryService` (0 LLM extra)**: `list_recent_commits` (`git log`) y consultas filtradas por `repo_path` ordenadas por `updated_at DESC` sobre `tasks`/`backlog_items` de `factory.db` con presupuestos independientes, priorizando hechos vivos sobre `handoff.md`.
  - **Refresco idempotente del Backlog SQLite**: `BacklogService.import_from_markdown` y `update_backlog_item_from_import` actualizan ítems por `source_key` preservando `item_id`/`task_id` y protegiendo trabajo activo, sesiones `ACTIVE` y tareas `COMPLETED`; refresco post-sync no fatal en `scripts/release.py` ([`deploy/README.md`](../../deploy/README.md)).
- **Bloque 2 (Specs 24–28)** completado y desplegado en producción (`f9c6602`, `b6cb477`, `bf630bd`, `ded4056` / PR #5, `0e3c5bb` / PR #6), junto con la preservación de `evidence_stale=false` en `consolidate` solo-docs (`1637326`).
- **Siguiente paso inmediato antes del Bloque 3 (en [`backlog.md`](backlog.md))**:
  - `aprobacion-comprensible-tarjeta-decision-kband` — resumen humano en 4 puntos + miniatura de captura en `AttentionBlock` y explicación clara de riesgo/`tampering`/Base-Red en `EvidenceTab`.
- La aceptación `queue-dependencies` de la Spec 22 sigue en `shadow` solo para `compass-factory`; `task-e5c1b3b7a6` se conserva intacta como referencia de solo lectura.
- [Codex en el VPS](modules/worktree-and-agent-runners.md#codex-en-el-vps) (Specs 18–20) y [CI/CD en producción](../../deploy/README.md) operativos.
