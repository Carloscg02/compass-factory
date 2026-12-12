# Relevo de compass-factory

- **Completado (`task-99ef092bd1`)**: Sincronización automática de Discovery con `origin` — `WorktreeManagerPort.sync_repo_fast_forward` / `GitWorktreeManager` (`fetch` + `--ff-only` seguro solo en repo limpio y rama base) invocado *best-effort* bajo path-lock en cada turno de `DiscoveryService`, con pruebas en `tests/test_git_sync_worktree.py` y `tests/test_discovery_service.py`.
- Specs 18–20 desplegadas. [Evidencia de Codex](modules/worktree-and-agent-runners.md#codex-en-el-vps).
- Primer intento SDD de CI/CD detenido en auditoría. [Diagnóstico y puntos de integración](modules/operational-context.md). Antes de recuperar, comprobar el worktree y conservar los cambios sin seguimiento.
- [Backlog](backlog.md) actualizado con recuperación de FAILED y contexto operativo bajo demanda compartido con Harness. Ambas mejoras están pendientes de implementación.
