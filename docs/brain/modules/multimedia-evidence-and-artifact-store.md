# Módulo Vertical: `multimedia-evidence-and-artifact-store` (`Spec 13`)

> **Spec de referencia**: [`specs/13-multimedia-evidence-and-artifact-store/spec.md`](../../../specs/13-multimedia-evidence-and-artifact-store/spec.md)  
> **Estado**: Implementado, verificado (`330 passed` totales) y auditado (`VERDICT: APPROVED`).

---

## 1. Capacidad Funcional
Cierre de la capa de persistencia de evidencias visuales multimedia y snapshots de diff en disco local (`<state_dir>/artifacts/<task_id>/`), desacoplada del ciclo de vida efímero de `git worktree` y lista para ser servida por el Control Center PWA (Specs 14–15):

1. **Configuración Declarativa `ArtifactsConfig` (`factory.yaml` + cascada)**:
   - Defaults seguros (`root_dir = db_path.parent / "artifacts"`, `max_file_bytes = 25 MB`, `max_task_bytes = 100 MB`, `max_files_per_task = 30`, `max_diff_bytes = 512 KB`, `scan_dirs = ("test-results", "playwright-report", "artifacts")`, `retention_days = 7`, `auto_prune_on_complete = False`) validados con `ConfigLoadError`.
2. **Almacén Seguro y Agnóstico (`ArtifactStorePort` / `LocalArtifactStore`)**:
   - Staging aislado fuera del worktree (`<root>/<task_id>/.staging`) inyectado como `COMPASS_ARTIFACTS_DIR` en `SubprocessChecker.run_commands(..., extra_env=...)`.
   - Recolección determinista de `*.png`, `*.webp`, `*.jpg`/`*.jpeg` (`kind="screenshot"`) y `*.mp4`, `*.webm` (`kind="video"`) desde staging y `scan_dirs` tanto en `PASS` como en `FAIL`, filtrando symlinks inseguros, vacíos y excesos de cuota sin romper el pipeline, y protegiendo la lectura contra *path traversal* (`ArtifactSecurityError` / `ArtifactNotFoundError`).
3. **Snapshot de *Unified Diff* (`diff.patch`)**:
   - `GitWorktreeManager.capture_unified_diff` captura cambios rastreados + nuevos ficheros de texto sin ANSI y con truncado limpio (`... [diff truncated]`).
   - `SddPipelineOrchestrator._run_gate_stage` persiste `diff.patch` (`kind="diff"`, `mime_type="text/x-diff"`) y lo fusiona idempotente vía `merge_evidence_artifacts` preservando capturas/vídeos previos incluso tras podar el worktree.
4. **Higiene Coordinada y Visibilidad CLI**:
   - `WorktreeHygieneService.prune` poda artefactos de tareas terminales vencidas (y huérfanos solo con `include_orphans=True`) sin tocar tareas activas ni `--dry-run`, actualizando `PruneReport.artifacts_pruned` / `artifacts_bytes_freed`.
   - `auto_prune_on_complete=True` elimina multimedia pesada al completar conservando `diff.patch`.
   - CLI *thin client*: `factory artifacts <task-id> [--json]`, `factory status <task-id> [--json]` y resumen de artefactos en `factory prune`.

---

## 2. Corte Vertical (Dominio → Puertos → Adaptadores → CLI)

1. **Dominio puro (`src/compass_factory/core/`)**:
   - [`models.py`](../../../src/compass_factory/core/models.py): `ArtifactsConfig`, `FactoryConfig.artifacts`, `PruneReport.artifacts_pruned` / `artifacts_bytes_freed`.
   - [`verification.py`](../../../src/compass_factory/core/verification.py): `merge_evidence_artifacts` y formateo de artefactos.
   - [`orchestrator.py`](../../../src/compass_factory/core/orchestrator.py): inyección opcional `artifact_store`, recolección multimedia en `_run_command_stage`, `diff.patch` en `_run_gate_stage` y `_maybe_auto_prune_media_artifacts` en `_finalize_completed`.
   - [`hygiene.py`](../../../src/compass_factory/core/hygiene.py): poda coordinada y segura en `WorktreeHygieneService.prune`.
2. **Puertos (`src/compass_factory/ports/`)**:
   - [`artifact_store.py`](../../../src/compass_factory/ports/artifact_store.py): `ArtifactStorePort`, `ArtifactStoreError`, `ArtifactSecurityError`, `ArtifactNotFoundError`.
   - [`deterministic_checker.py`](../../../src/compass_factory/ports/deterministic_checker.py): `extra_env` opcional en `run_commands`.
   - [`worktree_manager.py`](../../../src/compass_factory/ports/worktree_manager.py): `capture_unified_diff`.
3. **Adaptadores y CLI (`src/compass_factory/`)**:
   - [`local_artifact_store.py`](../../../src/compass_factory/adapters/local_artifact_store.py), [`config_loader.py`](../../../src/compass_factory/adapters/config_loader.py), [`subprocess_checker.py`](../../../src/compass_factory/adapters/subprocess_checker.py), [`git_worktree.py`](../../../src/compass_factory/adapters/git_worktree.py) y [`cli.py`](../../../src/compass_factory/cli.py).

---

## 3. Suite de Pruebas (`tests/`)
- `tests/test_artifact_store_and_config.py` (defaults/cascada `ArtifactsConfig`, recolección multimedia segura, colisiones, cuotas, `diff.patch`, anti-traversal y borrado selectivo).
- `tests/test_diff_and_checker_artifacts.py` (`COMPASS_ARTIFACTS_DIR` en `SubprocessChecker`, `GitWorktreeManager.capture_unified_diff` en Git real y `merge_evidence_artifacts`).
- `tests/test_orchestrator_hygiene_and_cli_artifacts.py` (orquestador en PASS/FAIL/re-intento + `diff.patch` post-prune + `auto_prune_on_complete`, `WorktreeHygieneService.prune`, y CLI `factory artifacts`/`status`/`prune`).
