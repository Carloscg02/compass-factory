# Módulo Vertical: `sdd-pipeline-orchestrator` (`Spec 03`)

> **Spec de referencia**: [`specs/03-sdd-pipeline-orchestrator/spec.md`](../../../specs/03-sdd-pipeline-orchestrator/spec.md)  
> **Estado**: Implementado, verificado (`83 passed` totales) y auditado (`VERDICT: APPROVED`).

---

## 1. Capacidad Funcional
Orquestador completo del bucle SDD *Queue-First* (`SddPipelineOrchestrator`), puerta de riesgo determinista (`evaluate_risk` + `inspect_worktree_diff`), verificador de comandos de calidad (`SubprocessChecker`), guardarraíl de inmutabilidad en etapas `read_only=True` (`capture_worktree_snapshot` / `restore_worktree_snapshot`) y comandos CLI de ejecución y trazabilidad (`factory run`, `factory resume`, `factory logs`).

---

## 2. Corte Vertical (Dominio → Puertos → Adaptadores → CLI)

1. **Dominio puro (`src/compass_factory/core/`)**:
   - [`models.py`](../../../src/compass_factory/core/models.py): añade `RiskLevel` (`LOW_RISK`, `HIGH_RISK`), `RiskEvaluation`, `WorktreeSnapshot`, `CommandCheckResult` y `StageCheckReport`.
   - [`risk_gate.py`](../../../src/compass_factory/core/risk_gate.py): `evaluate_risk(changed_files, added_lines, deleted_lines, policy)` clasificando diffs sin I/O según `protected_paths` (ruta exacta, prefijo o basename) y `max_diff_lines`.
   - [`orchestrator.py`](../../../src/compass_factory/core/orchestrator.py): `SddPipelineOrchestrator`, `parse_audit_outcome` (fail-closed) y `build_stage_prompt`. Coordina `enqueue_task`, `run_task` y `run_next_from_queue` a través de puertos, soportando bucles de autocorrección (`check`/`code_audit -> build`), escalado (`code_audit -> spec`), tope `max_retries -> FAILED`, reversión automática de violaciones `read_only=True`, pausa `RunStatus.COOLDOWN -> PAUSED_COOLDOWN` con reanudación exacta, y cierre en `COMPLETED` o `AWAITING_APPROVAL` tras commit en `factory/<task-id>`.
2. **Puertos (`src/compass_factory/ports/`)**:
   - [`deterministic_checker.py`](../../../src/compass_factory/ports/deterministic_checker.py): `DeterministicCheckerPort` (`Protocol`).
   - [`worktree_manager.py`](../../../src/compass_factory/ports/worktree_manager.py): añade `inspect_diff`, `capture_snapshot`, `restore_snapshot` y `commit_changes`.
   - [`task_store.py`](../../../src/compass_factory/ports/task_store.py): añade `update_task_progress`.
3. **Adaptadores (`src/compass_factory/adapters/`)**:
   - [`git_worktree.py`](../../../src/compass_factory/adapters/git_worktree.py): `inspect_worktree_diff`, `capture_worktree_snapshot`, `restore_worktree_snapshot` y `commit_worktree_changes` sobre worktrees Git reales.
   - [`subprocess_checker.py`](../../../src/compass_factory/adapters/subprocess_checker.py): `SubprocessChecker` resolviendo alias (`test_cmd`, `lint_cmd`, `e2e_cmd`), omitiendo `"N/A"`, ejecutando en `cwd=workspace_dir` con `~/.local/bin` en `PATH` y formateando `failure_summary`.
   - [`sqlite_store.py`](../../../src/compass_factory/adapters/sqlite_store.py): implementa `update_task_progress`.
4. **Adaptador de entrada CLI (`src/compass_factory/cli.py`)**:
   - [`cli.py`](../../../src/compass_factory/cli.py): añade `factory run` (`--enqueue-only` y ejecución end-to-end), `factory resume` (por `task_id` o de cola con `--now`) y `factory logs <task_id>` en formato tabla y `--json`.

---

## 3. Suite de Pruebas (`tests/`)
- `tests/test_risk_gate_and_snapshots.py` (`evaluate_risk`, `inspect_diff`, snapshot/restore ante violaciones `read_only` y `commit_changes`).
- `tests/test_subprocess_checker.py` (`SubprocessChecker` con alias, `"N/A"`, fallos y timeouts).
- `tests/test_orchestrator.py` (integración completa de `SddPipelineOrchestrator` con SQLite y Git reales en `tmp_path`).
- `tests/test_cli_orchestrator.py` (`factory run`, `factory resume`, `factory logs` y códigos de salida).

## Comprobación previa de agentes

`run_task` llama a `_check_agent_availability` justo antes de crear la copia de trabajo. Si un agente de las etapas pendientes no puede arrancar, la tarea termina en `FAILED` con el motivo y sin copia de trabajo. Ver [Copias y agentes](worktree-and-agent-runners.md#comprobación-previa-de-agentes).
