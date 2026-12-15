# Relevo de compass-factory

- 15 de diciembre de 2026 · **Spec 26 (`merge-automatico-aprobar-pr-pwa`) completada, auditada `APPROVED` en Neon y desplegada**: al aprobar una PR final desde `kband`, Telegram o CLI, la fábrica ya fusiona en GitHub y sincroniza el ítem del backlog a `DONE` para encadenar specs desde el móvil.
- **Completado en Bloque 2**: `compass-harness` (Specs 09–10 en `3abfaa8`), **Spec 24** (`contexto-operativo-bajo-demanda`), **Spec 25** (`contrato-criterios-discovery-planificador`) y **Spec 26** (`merge-automatico-aprobar-pr-pwa`; `614 passed`, `ruff` limpio, `79` tokens OK, `17` Vitest / `69 passed`, Playwright `16 passed`, `compass check` 131 tareas).
- **Cola lista para lanzar desde la PWA (`kband` -> Backlog)**:
  1. **Spec 27 (`auditoria-tests-y-base-red`)**: contraste de diff de tests + criterios en Auditor limpio (0 LLM extra) y comprobación determinista *Base-Red* en `shadow` + `VerificationEvidence` + vista separada en `EvidenceTab` (`kband`).
  2. **Spec 28 (`retry-tareas-failed-desde-etapa`)**: transición atómica `FAILED -> QUEUED` preservando worktree, untracked y consumos (`factory retry`, API, `kband`, Telegram). Lanzar con `depends_on_task_id` hacia Spec 27 (para partir de su PR mergeada automáticamente tras aprobarla).
- `Spec 22` (`queue-dependencies`) sigue en `shadow` solo para `compass-factory`; `task-e5c1b3b7a6` se conserva intacta como referencia de solo lectura.
- [Codex en el VPS](modules/worktree-and-agent-runners.md#codex-en-el-vps) (Specs 18–20) y CI/CD en producción ([deploy/README.md](../../deploy/README.md)) operativos.
