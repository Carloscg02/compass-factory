# Plan Técnico: `03-sdd-pipeline-orchestrator`

- **ID de Feature**: `03-sdd-pipeline-orchestrator`
- **Spec de Referencia**: [`spec.md`](spec.md)

---

## 1. Alineación Arquitectónica y Gates

- **Architecture Alignment ([`docs/brain/architecture.md`](../../docs/brain/architecture.md))**:
  - Mantiene la estructura hexagonal en `src/compass_factory/`:
    - `core/models.py`: añade `RiskLevel`, `RiskEvaluation`, `CommandCheckResult`, `StageCheckReport`.
    - `core/risk_gate.py`: función pura `evaluate_risk` (sin I/O).
    - `core/orchestrator.py`: `SddPipelineOrchestrator` y construcción de prompts por etapa/skills/feedback (depende únicamente de `core/` y `ports/`, sin importar `sqlite3`, `subprocess` ni `typer`).
    - `ports/deterministic_checker.py`: `DeterministicCheckerPort` (`Protocol`).
    - `ports/worktree_manager.py`: extiende `WorktreeManagerPort` con `inspect_diff`, `capture_snapshot`, `restore_snapshot` y `commit_changes`.
    - `adapters/git_worktree.py`: implementa los métodos de diff, snapshot/restore y commit en `GitWorktreeManager`.
    - `adapters/subprocess_checker.py`: `SubprocessChecker` reutilizando `execute_subprocess` de `runner_common.py`.
    - `cli.py`: añade los comandos *thin client* `run`, `resume` y `logs`.
  - Respeta `Zero Personal Hardcoding`, `Routing Agnostico por Rol` y `Thin Client CLI`.
- **ADR Gate ([`docs/brain/decisions/index.md`](../../docs/brain/decisions/index.md))**:
  - Alineado con **ADR 0001** y **ADR 0002** (Core Engine Queue-First, pipeline enchufable en 2 niveles, `PAUSED_COOLDOWN` con `claim_next_runnable_task`, `compass check` determinista, Auditor Read-Only y `RiskGate` con `auto_merge_low_risk` opt-in).
- **UI / Frontend Gate**: `N/A` — Herramienta CLI/backend Python (`E2E / Browser UI Tests: N/A`).

---

## 2. Diseño Técnico y Archivos a Crear / Modificar

### 2.1 Dominio (`core/`)
- **Modificar `src/compass_factory/core/models.py`**:
  - `RiskLevel(StrEnum)`: `LOW_RISK = "low_risk"`, `HIGH_RISK = "high_risk"`.
  - `RiskEvaluation(frozen=True, slots=True)`: `level`, `requires_human_approval`, `auto_merge_allowed`, `changed_files`, `added_lines`, `deleted_lines`, `total_diff_lines`, `triggered_rules`.
  - `CommandCheckResult(frozen=True, slots=True)`: `command: str`, `exit_code: int`, `stdout: str`, `stderr: str`, `duration_sec: float`, `passed: bool`.
  - `StageCheckReport(frozen=True, slots=True)`: `passed: bool`, `results: tuple[CommandCheckResult, ...]`, `failure_summary: str | None = None`.
  - `WorktreeSnapshot(frozen=True, slots=True)`: `head_sha: str`, `tracked_blobs: dict[str, str]`, `untracked_files: dict[str, bytes]`.
- **Crear `src/compass_factory/core/risk_gate.py`**:
  - `evaluate_risk(changed_files: Sequence[str], added_lines: int, deleted_lines: int, policy: RiskPolicyConfig) -> RiskEvaluation`.
- **Crear `src/compass_factory/core/orchestrator.py`**:
  - `parse_audit_outcome(output: str) -> StageOutcome`: detecta `VERDICT: ESCALATE_SPEC` -> `ESCALATE`, `VERDICT: REQUEST_CHANGES` / `VERDICT: REJECTED` -> `FAILURE`, `VERDICT: APPROVED` -> `SUCCESS` (si una etapa `read_only=True` no incluye `VERDICT: APPROVED` explícito y contiene `REQUEST_CHANGES`/`REJECTED`, falla de forma segura).
  - `build_stage_prompt(stage: PipelineStageConfig, task: TaskRecord, feedback: str | None = None) -> str`.
  - `SddPipelineOrchestrator`:
    - `enqueue_task(repo_path: Path, title: str, config: FactoryConfig, task_id: str | None = None) -> TaskRecord`
    - `run_task(task_id: str, repo_path: Path, config: FactoryConfig, *, base_ref: str = "HEAD", auto_commit: bool = True) -> TaskRecord`
    - `run_next_from_queue(repo_path: Path, config: FactoryConfig, *, now_iso: str | None = None, base_ref: str = "HEAD", auto_commit: bool = True) -> TaskRecord | None`

### 2.2 Puertos (`ports/`)
- **Modificar `src/compass_factory/ports/worktree_manager.py`**:
  - Añadir a `WorktreeManagerPort`:
    - `inspect_diff(worktree_path: Path, base_ref: str = "HEAD") -> tuple[tuple[str, ...], int, int]`
    - `capture_snapshot(worktree_path: Path) -> WorktreeSnapshot`
    - `restore_snapshot(worktree_path: Path, snapshot: WorktreeSnapshot) -> tuple[str, ...]`
    - `commit_changes(worktree_path: Path, message: str) -> str | None`
- **Crear `src/compass_factory/ports/deterministic_checker.py`**:
  - `DeterministicCheckerPort(Protocol)`:
    - `run_commands(workspace_dir: Path, commands: Sequence[str], command_config: VerificationCommands, timeout_sec: int) -> StageCheckReport`

### 2.3 Adaptadores (`adapters/`)
- **Modificar `src/compass_factory/adapters/git_worktree.py`**:
  - Implementar `inspect_diff`, `capture_snapshot`, `restore_snapshot` y `commit_changes` en `GitWorktreeManager` (y exponer funciones helper de módulo).
- **Crear `src/compass_factory/adapters/subprocess_checker.py`**:
  - `SubprocessChecker` implementando `DeterministicCheckerPort`:
    - Expande `"test_cmd"`, `"lint_cmd"`, `"e2e_cmd"` usando `VerificationCommands`, ignora `"N/A"`, y ejecuta cada comando vía `sh -c` dentro de `execute_subprocess` con `~/.local/bin` incluido en `PATH`.
- **Modificar `src/compass_factory/cli.py`**:
  - Añadir `@app.command("run")`, `@app.command("resume")` y `@app.command("logs")` manteniendo `cli.py` como *thin client*.

---

## 3. Seams bajo Prueba (Estrategia TDD)

| Seam | Interfaz pública bajo prueba | Qué atrapa (*What it catches*) | Qué deja fuera (*What it misses*) |
| :--- | :--- | :--- | :--- |
| **Seam 1: `RiskGate` + Git Snapshot/Diff + `SubprocessChecker`** | `evaluate_risk`, `GitWorktreeManager.{inspect_diff, capture_snapshot, restore_snapshot, commit_changes}` y `SubprocessChecker.run_commands` sobre repos Git reales en `tmp_path` | Falsos negativos en rutas protegidas o `max_diff_lines`, omisión de archivos untracked en el diff, fallos al revertir ediciones ilegales de un agente `read_only`, y errores al ejecutar comandos `test_cmd`/`lint_cmd`/`compass check`. | Políticas de riesgo basadas en AST semántico (fuera del alcance determinista por rutas/líneas). |
| **Seam 2: `SddPipelineOrchestrator`** | `enqueue_task`, `run_task`, `run_next_from_queue` con `SqliteTaskStore` y `GitWorktreeManager` reales + `FakeAgentRunner` en `tmp_path` | Bugs en el bucle de etapas, pérdida de feedback entre `check`/`code_audit` y `build`, escalado a `spec`, violación `read_only` no revertida, re-ejecución indebida de etapas previas tras `PAUSED_COOLDOWN`, contabilidad de tokens/coste y transición final a `COMPLETED` vs `AWAITING_APPROVAL` vs `FAILED`. | Calidad del código generado por un LLM real (se valida en las pruebas de fuego Nivel 2 y 3 en vivo). |
| **Seam 3: CLI `factory run`, `resume`, `logs`** | `CliRunner().invoke(app, ...)` con scripts stub / `--enqueue-only` sobre `tmp_path` | Errores de argumentos CLI, serialización `--json`, códigos de salida (`0` vs `1`) y visualización de `step_runs` en `factory logs`. | Ejecución con demonios externos 24/7 (`Fase 2`). |
