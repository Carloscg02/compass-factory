# Relevo de compass-factory

- 15 de diciembre de 2026 · **Bloque 2 listo para lanzar desde PWA**: `master` en `b6cb477` (`aff248c` docs, `f9c6602` Spec 24, `b6cb477` Spec 25 auditada `APPROVED` en Neon; pendiente `git push origin master` si se quiere desplegar antes en VPS).
- **Completado en Bloque 2**: `compass-harness` (Specs 09–10 en `3abfaa8`), **Spec 24** (`contexto-operativo-bajo-demanda`, [ficha](modules/operational-context.md)) y **Spec 25** (`contrato-criterios-discovery-planificador`, [ficha](modules/criteria-contract.md), `608 passed`, `ruff` limpio, `compass check` 127 tareas).
- **Pendientes en Bloque 2 (enriquecidos en [`backlog.md`](backlog.md))**:
  1. **Spec 26 (`auditoria-tests-y-base-red`)**: diff de tests + criterios en Auditor limpio (0 LLM extra) y comprobación determinista *Base-Red* en modo `shadow` + `VerificationEvidence` + vista separada en PR/`EvidenceTab` (`kband`).
  2. **Spec 27 (`retry-tareas-failed-desde-etapa`)**: transición atómica `FAILED -> QUEUED` preservando worktree, untracked y consumos (`factory retry`, API, `kband`, Telegram), invalidando evidencias y sin duplicar entregas. Lanzar tras Spec 26 o encadenada con `depends_on_task_id`.
- `Spec 22` (`queue-dependencies`) sigue en `shadow` solo para `compass-factory`; `task-e5c1b3b7a6` se conserva intacta como referencia de solo lectura.
- [Codex en el VPS](modules/worktree-and-agent-runners.md#codex-en-el-vps) (Specs 18–20) y CI/CD en producción ([deploy/README.md](../../deploy/README.md)) operativos.
