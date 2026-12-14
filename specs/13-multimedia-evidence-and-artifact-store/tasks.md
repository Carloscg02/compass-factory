# Tasks: Spec 13 (`13-multimedia-evidence-and-artifact-store`)

> Regla SDD: cada tarea `[x]` completada debe seguir el ciclo `RED -> GREEN -> REFACTOR` e incluir su bloque `Prueba Observada:` con salida real de consola.

---

- [x] **T1 — `ArtifactsConfig`, `ArtifactStorePort` y `LocalArtifactStore` (`CA-1`, `CA-2`)**
  - Añadir `ArtifactsConfig`, campo `artifacts` en `FactoryConfig` y contadores `artifacts_pruned` / `artifacts_bytes_freed` en `PruneReport` dentro de `src/compass_factory/core/models.py`.
  - Implementar parseo y validación en cascada del bloque `artifacts:` en `src/compass_factory/adapters/config_loader.py` (`ConfigLoadError` ante valores inválidos).
  - Crear `src/compass_factory/ports/artifact_store.py` (`ArtifactStorePort`, `ArtifactStoreError`, `ArtifactSecurityError`, `ArtifactNotFoundError`) e implementar `src/compass_factory/adapters/local_artifact_store.py` (`LocalArtifactStore` con anti-traversal, cuotas, recolección segura de PNG/WebP/JPG/MP4/WebM, staging, `diff.patch` truncado y borrado selectivo de media).
  - Crear suite TDD `tests/test_artifact_store_and_config.py`.

  - **Prueba Observada**:
  ```text
  $ .venv/bin/pytest tests/test_artifact_store_and_config.py tests/test_config_loader.py && .venv/bin/ruff check src/compass_factory/core/models.py src/compass_factory/adapters/config_loader.py src/compass_factory/ports/artifact_store.py src/compass_factory/adapters/local_artifact_store.py tests/test_artifact_store_and_config.py
  tests/test_artifact_store_and_config.py ..................               [ 75%]
  tests/test_config_loader.py ......                                       [100%]
  ============================== 24 passed in 0.09s ==============================
  All checks passed!
  ```

- [x] **T2 — `COMPASS_ARTIFACTS_DIR` en `SubprocessChecker`, `capture_unified_diff` en Git y Helpers Puros (`CA-3`, `CA-4`)**
  - Extender `DeterministicCheckerPort.run_commands` y `SubprocessChecker.run_commands` con `extra_env: dict[str, str] | None = None` retrocompatible.
  - Añadir `capture_unified_diff(worktree_path, base_ref="HEAD", max_bytes=512_000) -> str` en `src/compass_factory/ports/worktree_manager.py` y `src/compass_factory/adapters/git_worktree.py`.
  - Añadir `merge_evidence_artifacts` (y formateo limpio de artefactos) en `src/compass_factory/core/verification.py`.
  - Crear suite TDD `tests/test_diff_and_checker_artifacts.py`.

  - **Prueba Observada**:
  ```text
  $ .venv/bin/pytest tests/test_diff_and_checker_artifacts.py tests/test_subprocess_checker.py tests/test_git_worktree.py tests/test_verification_core.py tests/test_verification_adapters.py && .venv/bin/ruff check src/compass_factory/ports/deterministic_checker.py src/compass_factory/adapters/subprocess_checker.py src/compass_factory/ports/worktree_manager.py src/compass_factory/adapters/git_worktree.py src/compass_factory/core/verification.py tests/test_diff_and_checker_artifacts.py
  tests/test_diff_and_checker_artifacts.py ...                             [ 11%]
  tests/test_subprocess_checker.py ..                                      [ 19%]
  tests/test_git_worktree.py .....                                         [ 38%]
  tests/test_verification_core.py .............                            [ 88%]
  tests/test_verification_adapters.py ...                                  [100%]
  ============================== 26 passed in 2.41s ==============================
  All checks passed!
  ```

- [x] **T3 — Integración en `SddPipelineOrchestrator`, `WorktreeHygieneService` y CLI (`CA-3`, `CA-4`, `CA-5`, `CA-6`)**
  - Conectar `artifact_store: ArtifactStorePort | None = None` en `src/compass_factory/core/orchestrator.py`: inyección `COMPASS_ARTIFACTS_DIR` + recolección multimedia (en éxito y fallo) en `_run_command_stage`, captura/persistencia de `diff.patch` en `_run_gate_stage` sin perder capturas/vídeos previos, y poda automática de multimedia en `_finalize_completed` cuando `auto_prune_on_complete=True`.
  - Extender `WorktreeHygieneService` (`src/compass_factory/core/hygiene.py`) con poda coordinada de artefactos respetando tareas activas, `retention_days`, `include_orphans` y `dry_run`.
  - Cablear `LocalArtifactStore` en `src/compass_factory/cli.py`, añadir subcomando *thin client* `factory artifacts <task-id> [--json]`, enriquecer `factory status <task-id> [--json]` y reportar artefactos podados en `factory prune`.
  - Crear suite TDD `tests/test_orchestrator_hygiene_and_cli_artifacts.py`.

  - **Prueba Observada**:
  ```text
  $ .venv/bin/pytest tests/test_orchestrator_hygiene_and_cli_artifacts.py tests/test_worktree_hygiene_and_prune.py tests/test_orchestrator_verification_evidence.py tests/test_cli_commands.py tests/test_cli_orchestrator.py && .venv/bin/ruff check src/compass_factory/core/orchestrator.py src/compass_factory/core/hygiene.py src/compass_factory/cli.py tests/test_orchestrator_hygiene_and_cli_artifacts.py
  tests/test_orchestrator_hygiene_and_cli_artifacts.py .....               [ 31%]
  tests/test_worktree_hygiene_and_prune.py ..                              [ 43%]
  tests/test_orchestrator_verification_evidence.py ...                     [ 62%]
  tests/test_cli_commands.py ....                                          [ 87%]
  tests/test_cli_orchestrator.py ..                                        [100%]
  ============================== 16 passed in 2.15s ==============================
  All checks passed!
  ```

- [x] **T4 — Verificación Global y Barrera de Calidad (`pytest`, `ruff check`, `compass check`)**
  - Ejecutar la suite completa `pytest`, `ruff check src tests` y `compass check`, confirmando `0` errores y cero regresiones en Specs 01–12.

  - **Prueba Observada**:
  ```text
  $ .venv/bin/pytest && .venv/bin/ruff check src tests && PATH="$HOME/.local/bin:$PATH" compass check
  ============================= 330 passed in 21.50s =============================
  All checks passed!
  === COMPASS_CHECK_PASSED ===
  Proyecto verificado correctamente en: /home/carlos/compass-factory
  - Archivos del Cerebro: 5/5 presentes
  - Presupuestos de contexto respetados (AGENTS.md y handoff.md)
  - Aislamiento O(1) de decisiones tecnicas respetado
  - Enlaces simbolicos: 5 activos, 0 rotos
  - Tareas con Prueba Observada auditadas: 42 completadas validas
  ```
