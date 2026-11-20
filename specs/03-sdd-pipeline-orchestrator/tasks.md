# Lista de Tareas TDD: `03-sdd-pipeline-orchestrator`

- **ID de Feature**: `03-sdd-pipeline-orchestrator`
- **Plan de Referencia**: [`plan.md`](plan.md)
- **Regla de Cierre**: Ninguna tarea puede marcarse como `[x]` sin incluir debajo su bloque de **Prueba Observada** real y verificada.

---

## Tareas

- [x] **Tarea 1 (CA-1, CA-5): `RiskGate` Determinista y Operaciones Git de Diff, Snapshot/Restore y Commit (`core/risk_gate.py`, `adapters/git_worktree.py`)**
  - Ciclo TDD (`RED -> GREEN -> REFACTOR`) sobre el Seam 1:
    - **RED**: `tests/test_risk_gate_and_snapshots.py` probando:
      1. `evaluate_risk` con archivos seguros (`LOW_RISK`, con `auto_merge_low_risk=False` y `True`), rutas protegidas exactas/prefijos/basename (`HIGH_RISK`) y exceso de `max_diff_lines` (`HIGH_RISK`).
      2. `GitWorktreeManager.inspect_diff` en un worktree Git real detectando archivos modificados y untracked con su conteo de líneas.
      3. `capture_snapshot` y `restore_snapshot` detectando y revirtiendo archivos modificados, creados y borrados durante una etapa `read_only=True`.
      4. `commit_changes` creando un commit limpio en la rama `factory/<task-id>` cuando hay cambios y devolviendo `None` cuando el worktree está limpio.
    - **GREEN**: añadir modelos en `core/models.py`, implementar `core/risk_gate.py`, extender `ports/worktree_manager.py` y `adapters/git_worktree.py`.
  - **Prueba Observada**:
    - **RED** (`./.venv/bin/pytest tests/test_risk_gate_and_snapshots.py -v`):
      ```text
      ERROR collecting tests/test_risk_gate_and_snapshots.py
      ImportError: cannot import name 'RiskEvaluation' from 'compass_factory.core.models'
      !!!!!!!!!!!!!!!!!!!! Interrupted: 1 error during collection !!!!!!!!!!!!!!!!!!!!
      ```
    - **GREEN** (`./.venv/bin/pytest tests/test_risk_gate_and_snapshots.py -v && ./.venv/bin/ruff check src tests`):
      ```text
      tests/test_risk_gate_and_snapshots.py::test_evaluate_risk_classifies_low_and_high_risk_deterministically PASSED [ 25%]
      tests/test_risk_gate_and_snapshots.py::test_inspect_diff_counts_tracked_modifications_and_untracked_files PASSED [ 50%]
      tests/test_risk_gate_and_snapshots.py::test_capture_and_restore_snapshot_reverts_read_only_violations PASSED [ 75%]
      tests/test_risk_gate_and_snapshots.py::test_commit_changes_creates_commit_on_factory_branch_and_returns_none_when_clean PASSED [100%]
      4 passed in 0.12s
      All checks passed!
      ```

- [x] **Tarea 2 (CA-2): Verificador de Comandos Deterministas (`ports/deterministic_checker.py`, `adapters/subprocess_checker.py`)**
  - Ciclo TDD (`RED -> GREEN -> REFACTOR`) sobre el Seam 1:
    - **RED**: `tests/test_subprocess_checker.py` probando resolución de `"test_cmd"`, `"lint_cmd"`, `"e2e_cmd"`, omisión de `"N/A"`, ejecución de comandos literales en `cwd=workspace_dir`, y captura de `failure_summary` ante comando fallido o timeout.
    - **GREEN**: implementar `ports/deterministic_checker.py` y `adapters/subprocess_checker.py`.
  - **Prueba Observada**:
    - **RED** (`./.venv/bin/pytest tests/test_subprocess_checker.py -v`):
      ```text
      ERROR collecting tests/test_subprocess_checker.py
      ModuleNotFoundError: No module named 'compass_factory.adapters.subprocess_checker'
      !!!!!!!!!!!!!!!!!!!! Interrupted: 1 error during collection !!!!!!!!!!!!!!!!!!!!
      ```
    - **GREEN** (`./.venv/bin/pytest tests/test_subprocess_checker.py -v && ./.venv/bin/ruff check src tests`):
      ```text
      tests/test_subprocess_checker.py::test_subprocess_checker_resolves_aliases_skips_na_and_runs_in_workspace PASSED [ 50%]
      tests/test_subprocess_checker.py::test_subprocess_checker_captures_failure_summary_on_nonzero_exit_and_timeout PASSED [100%]
      2 passed in 1.07s
      All checks passed!
      ```

- [x] **Tarea 3 (CA-3, CA-4, CA-5, CA-6): Motor `SddPipelineOrchestrator` (`core/orchestrator.py`)**
  - Ciclo TDD (`RED -> GREEN -> REFACTOR`) sobre el Seam 2 con `SqliteTaskStore` y `GitWorktreeManager` reales en `tmp_path`:
    - **RED**: `tests/test_orchestrator.py` probando:
      1. Camino feliz completo (`spec -> build -> check -> code_audit -> consolidate -> risk_gate -> COMPLETED`) con commit en rama `factory/<task-id>` y suma de tokens/coste en SQLite.
      2. Autocorrección cuando `check` falla en el intento 1 o `code_audit` devuelve `VERDICT: REQUEST_CHANGES` (retrocede a `build` con feedback y aprueba en el intento 2).
      3. Escalado cuando `code_audit` devuelve `VERDICT: ESCALATE_SPEC` (retrocede a `spec`) y paso a `TaskStatus.FAILED` cuando se supera `max_retries`.
      4. Guardarraíl `read_only=True`: si `code_audit` modifica un archivo en el worktree, el orquestador revierte el cambio y fuerza fallo del intento de auditoría.
      5. Pausa por cuota (`RunStatus.COOLDOWN` en `build`) -> `TaskStatus.PAUSED_COOLDOWN` -> `run_next_from_queue(now_iso=...)` reanudando directamente en `build` sin repetir `spec`.
      6. `RiskGate` bloqueando en `TaskStatus.AWAITING_APPROVAL` cuando el Builder modifica una ruta protegida.
    - **GREEN**: implementar `src/compass_factory/core/orchestrator.py`.
  - **Prueba Observada**:
    - **RED** (`./.venv/bin/pytest tests/test_orchestrator.py -v`):
      ```text
      ERROR collecting tests/test_orchestrator.py
      ModuleNotFoundError: No module named 'compass_factory.core.orchestrator'
      !!!!!!!!!!!!!!!!!!!! Interrupted: 1 error during collection !!!!!!!!!!!!!!!!!!!!
      ```
    - **GREEN** (`./.venv/bin/pytest tests/test_orchestrator.py -v && ./.venv/bin/ruff check src tests`):
      ```text
      tests/test_orchestrator.py::test_orchestrator_happy_path_completes_commits_and_accumulates_metrics PASSED [ 16%]
      tests/test_orchestrator.py::test_orchestrator_self_corrects_on_check_and_audit_request_changes PASSED [ 33%]
      tests/test_orchestrator.py::test_orchestrator_escalates_to_spec_and_fails_when_max_retries_exceeded PASSED [ 50%]
      tests/test_orchestrator.py::test_orchestrator_reverts_read_only_violation_and_forces_failure PASSED [ 66%]
      tests/test_orchestrator.py::test_orchestrator_pauses_on_cooldown_and_resumes_exact_stage PASSED [ 83%]
      tests/test_orchestrator.py::test_orchestrator_blocks_awaiting_approval_on_high_risk_protected_path PASSED [100%]
      6 passed in 0.49s
      All checks passed!
      ```

- [x] **Tarea 4 (CA-7): Subcomandos CLI `factory run`, `factory resume` y `factory logs` + Verificación Integral**
  - Ciclo TDD (`RED -> GREEN -> REFACTOR`) sobre el Seam 3:
    - **RED**: `tests/test_cli_orchestrator.py` probando `factory run` (`--enqueue-only` y ejecución end-to-end con runners stub en `--json` y salida humana), `factory resume` (por `task_id` y de cola con `--now`), `factory logs <task_id>` y códigos de salida ante error (`1`).
    - **GREEN**: implementar `run`, `resume` y `logs` en `src/compass_factory/cli.py`.
    - Ejecutar verificación completa: `.venv/bin/pytest -v`, `.venv/bin/ruff check src tests` y `compass check --path .`.
  - **Prueba Observada**:
    - **RED** (`./.venv/bin/pytest tests/test_cli_orchestrator.py -v`):
      ```text
      FAILED tests/test_cli_orchestrator.py::test_cli_run_enqueue_only_and_end_to_end_json - AssertionError: No such command 'run'. (exit_code=2)
      FAILED tests/test_cli_orchestrator.py::test_cli_resume_and_logs_and_failure_exit_codes - AssertionError: No such command 'run'. (exit_code=2)
      2 failed in 0.20s
      ```
    - **GREEN** (`./.venv/bin/pytest -v && ./.venv/bin/ruff check src tests && /home/<user>/.local/bin/compass check --path .`):
      ```text
      83 passed in 6.81s
      All checks passed!
      === COMPASS_CHECK_PASSED ===
      ```
