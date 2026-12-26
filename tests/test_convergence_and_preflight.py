from __future__ import annotations

import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from compass_factory.adapters.config_loader import CascadeConfigLoader, ConfigLoadError
from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.core.criteria import audit_criteria_command_coverage, parse_criteria_markdown
from compass_factory.core.models import (
    AcceptanceCriterion,
    BudgetConfig,
    CheckEvidenceItem,
    CriteriaContract,
    FactoryConfig,
    PipelineStageConfig,
    RoleRoutingConfig,
    RunRequest,
    RunResult,
    RunStatus,
    StageKind,
    TamperingReport,
    TaskStatus,
    VerificationCommands,
    VerificationEvidence,
    VerificationVehicleKind,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.core.registry import RunnerRegistry
from compass_factory.core.verification import (
    extract_change_summary,
    format_auditor_verification_context,
)


class _ScriptedRunner:
    def __init__(self, name: str, handler) -> None:
        self.name = name
        self._handler = handler
        self.requests: list[RunRequest] = []

    def run(self, request: RunRequest) -> RunResult:
        self.requests.append(request)
        return self._handler(request)


def _assert_same_audit_scope(prompts: list[str]) -> None:
    scope_lines = [
        [line for line in prompt.splitlines() if line.startswith("Audit scope:")]
        for prompt in prompts
    ]
    assert all(len(lines) == 1 for lines in scope_lines)
    assert len({lines[0] for lines in scope_lines}) == 1
    assert all(
        not any(word in lines[0].lower() for word in ("verdict", "request_changes", "prior", "fix"))
        for lines in scope_lines
    )


def _init_git_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
    (repo / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)


def _sdd_stages() -> tuple[PipelineStageConfig, ...]:
    return (
        PipelineStageConfig(id="spec", kind=StageKind.AGENT, role="spec_writer", max_retries=2),
        PipelineStageConfig(id="build", kind=StageKind.AGENT, role="builder", max_retries=3),
        PipelineStageConfig(
            id="check",
            kind=StageKind.COMMAND,
            commands=("test_cmd",),
            on_failure_goto="build",
            max_retries=2,
        ),
        PipelineStageConfig(
            id="code_audit",
            kind=StageKind.AGENT,
            role="auditor",
            read_only=True,
            audit_verdict=True,
            on_failure_goto="build",
            on_escalate_goto="spec",
            max_retries=2,
        ),
        PipelineStageConfig(id="risk_gate", kind=StageKind.GATE, read_only=True, max_retries=1),
    )


def _base_config(tmp_path: Path, *, max_task_tokens: int = 0) -> FactoryConfig:
    return FactoryConfig(
        db_path=tmp_path / "factory.db",
        worktree_base_dir=tmp_path / ".worktrees",
        brain_path=None,
        commands=VerificationCommands(
            worktree_setup_cmd="N/A",
            test_cmd="python3 -c 'assert True'",
            lint_cmd="N/A",
            e2e_cmd="N/A",
        ),
        roles={
            "spec_writer": RoleRoutingConfig("fake", "spec-model"),
            "builder": RoleRoutingConfig("fake", "build-model"),
            "auditor": RoleRoutingConfig("fake", "audit-model"),
        },
        stages=_sdd_stages(),
        budget=BudgetConfig(max_task_tokens=max_task_tokens),
    )


def test_verified_checks_authority_included_for_fresh_passing_checks_only() -> None:
    fresh = VerificationEvidence(
        stage_id="check",
        checks=(CheckEvidenceItem("npm --prefix web run test", True, 0, 1.2),),
        all_checks_passed=True,
        tampering=TamperingReport(flagged=False),
        evidence_stale=False,
    )
    ctx_fresh = format_auditor_verification_context(fresh)
    assert "Verified Checks Authority:" in ctx_fresh
    assert "already executed deterministically" in ctx_fresh

    stale = VerificationEvidence(
        stage_id="check",
        checks=fresh.checks,
        all_checks_passed=False,
        tampering=TamperingReport(flagged=False),
        evidence_stale=True,
    )
    assert "Verified Checks Authority:" not in format_auditor_verification_context(stale)


def test_budget_config_cascade_and_validation(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    assert CascadeConfigLoader().load(repo).budget.max_task_tokens == 0

    global_cfg = tmp_path / "global.yaml"
    global_cfg.write_text("budget:\n  max_task_tokens: 5000000\n", encoding="utf-8")
    assert (
        CascadeConfigLoader().load(repo, global_config_path=global_cfg).budget.max_task_tokens
        == 5000000
    )

    (repo / "factory.yaml").write_text("budget:\n  max_task_tokens: 250000\n", encoding="utf-8")
    assert (
        CascadeConfigLoader().load(repo, global_config_path=global_cfg).budget.max_task_tokens
        == 250000
    )

    (repo / "factory.yaml").write_text("budget:\n  max_task_tokens: -1\n", encoding="utf-8")
    with pytest.raises(ConfigLoadError):
        CascadeConfigLoader().load(repo)

    (repo / "factory.yaml").write_text("budget:\n  max_task_tokens: true\n", encoding="utf-8")
    with pytest.raises(ConfigLoadError):
        CascadeConfigLoader().load(repo)


def test_reaudit_convergence_context_and_retry_note_injected_for_auditor(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()

    audit_prompts: list[str] = []
    audit_calls = 0

    def handle(req: RunRequest) -> RunResult:
        nonlocal audit_calls
        if "Stage: spec" in req.prompt:
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output=(
                    "SPEC_DECISION: PROCEED\n"
                    "- Criterio (CA-1): Todo funciona.\n"
                    "  Vehículo: existing-test\n"
                    "  Esencial: sí"
                ),
            )
        if "Stage: build" in req.prompt:
            (req.workspace_dir / "app.py").write_text(f"VALUE = {len(audit_prompts) + 2}\n")
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Built candidate.")
        if "Stage: code_audit" in req.prompt:
            audit_prompts.append(req.prompt)
            audit_calls += 1
            if audit_calls == 1:
                return RunResult(
                    status=RunStatus.SUCCESS,
                    exit_code=0,
                    output=(
                        "1. **[CRITICAL]** Falta test de regresión concreto.\n"
                        "VERDICT: REQUEST_CHANGES"
                    ),
                )
            if audit_calls == 2:
                return RunResult(
                    status=RunStatus.SUCCESS,
                    exit_code=0,
                    output=(
                        "1. **[MAJOR]** Segundo rechazo para provocar FAILED.\n"
                        "VERDICT: REQUEST_CHANGES"
                    ),
                )
            if audit_calls == 3:
                return RunResult(
                    status=RunStatus.SUCCESS,
                    exit_code=0,
                    output="1. **[CRITICAL]** Tercer rechazo en ronda 3.\nVERDICT: REQUEST_CHANGES",
                )
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok")

    registry = RunnerRegistry()
    registry.register("fake", _ScriptedRunner("fake", handle))
    cfg = _base_config(tmp_path)
    orch = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(tmp_path / ".worktrees"),
        runner_registry=registry,
        checker=SubprocessChecker(),
    )

    task = orch.enqueue_task(repo, "Convergence + retry note test", cfg)
    failed = orch.run_task(task.task_id, repo, cfg)
    assert failed.status == TaskStatus.FAILED
    assert len(audit_prompts) == 2
    pause = orch.diagnose_retry(task.task_id, config=cfg).pause
    orch.retry_task(task.task_id, pause_id=pause["id"], config=cfg)
    assert orch.run_task(task.task_id, repo, cfg).status == TaskStatus.FAILED
    assert len(audit_prompts) == 3

    _assert_same_audit_scope(audit_prompts)
    assert all("after 1 prior REQUEST_CHANGES" not in prompt for prompt in audit_prompts)
    assert all("Falta test de regresión concreto" not in prompt for prompt in audit_prompts)

    # Retry from build with an explicit operator scope note -> Auditor MUST see it too
    retried = orch.retry_task(
        task.task_id,
        target_stage="build",
        note="Añadir también mensaje humano en pantalla FAILED.",
        requested_by="kband",
        config=cfg,
        pause_id=orch.diagnose_retry(task.task_id, config=cfg).pause["id"],
    )
    assert retried.status == TaskStatus.QUEUED
    completed = orch.run_task(task.task_id, repo, cfg)
    assert completed.status == TaskStatus.COMPLETED, completed.error
    assert len(audit_prompts) == 4
    assert "Operator Retry Amendment" in audit_prompts[3]
    assert "Añadir también mensaje humano en pantalla FAILED." in audit_prompts[3]


def test_budget_circuit_breaker_pauses_before_loop_and_resumes_same_stage(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()

    stage_log: list[str] = []
    build_seen_feedback: list[str] = []
    audit_calls = 0

    def handle(req: RunRequest) -> RunResult:
        nonlocal audit_calls
        if "Stage: spec" in req.prompt:
            stage_log.append("spec")
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output="SPEC_DECISION: PROCEED",
                input_tokens=400,
                output_tokens=100,
            )
        if "Stage: build" in req.prompt:
            stage_log.append("build")
            build_seen_feedback.append(req.prompt)
            (req.workspace_dir / "app.py").write_text("VALUE = 42\n", encoding="utf-8")
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output="Implemented.",
                input_tokens=400,
                output_tokens=100,
            )
        if "Stage: code_audit" in req.prompt:
            stage_log.append("code_audit")
            audit_calls += 1
            if audit_calls == 1:
                return RunResult(
                    status=RunStatus.SUCCESS,
                    exit_code=0,
                    output="1. **[CRITICAL]** Falta guardia.\nVERDICT: REQUEST_CHANGES",
                    input_tokens=500,
                    output_tokens=200,
                )
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output="VERDICT: APPROVED",
                input_tokens=200,
                output_tokens=100,
            )
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok")

    registry = RunnerRegistry()
    registry.register("fake", _ScriptedRunner("fake", handle))
    # Budget 1500 tokens: spec(500) + build(500) + audit(700) = 1700 >= 1500 -> pause before build!
    cfg = _base_config(tmp_path, max_task_tokens=1500)
    orch = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(tmp_path / ".worktrees"),
        runner_registry=registry,
        checker=SubprocessChecker(),
    )

    task = orch.enqueue_task(repo, "Budget breaker demo", cfg)
    paused = orch.run_task(task.task_id, repo, cfg)
    assert paused.status == TaskStatus.AWAITING_APPROVAL
    assert paused.current_stage == "build"
    assert paused.error and "Budget circuit breaker" in paused.error
    assert stage_log == ["spec", "build", "code_audit"]

    steps = store.list_step_runs(task.task_id)
    assert steps[-1].runner == "budget_breaker"
    assert steps[-1].status == "paused"

    # Approving extends the budget by another block and queues the SAME stage without merging
    resumed_queued = orch.approve_task(task.task_id, note="Conceder más presupuesto", config=cfg)
    assert resumed_queued.status == TaskStatus.QUEUED
    assert resumed_queued.current_stage == "build"
    assert (resumed_queued.error or "") == ""

    done = orch.run_task(task.task_id, repo, cfg)
    assert done.status == TaskStatus.COMPLETED
    assert stage_log == ["spec", "build", "code_audit", "build", "code_audit"]
    # Build resumed after budget pause MUST STILL see the prior code_audit report
    assert "Falta guardia." in build_seen_feedback[-1]


def test_audit_criteria_command_coverage_flags_missing_and_avoids_false_positives() -> None:
    spec_md = (
        "\n- Criterio (CA-1): Verificar cobertura con `pytest -q`, "
        "`npm --prefix web run check:tokens`, `npm --prefix web run test` (Vitest) "
        "y `npm --prefix web run typecheck`.\n"
        "  Vehículo: existing-test\n"
        "  Esencial: sí\n"
        "- Criterio (CA-2): Validación humana del copy final sin consola "
        "(aunque cite `pytest`).\n"
        "  Vehículo: manual-only\n"
        "  Esencial: sí\n"
        "- Criterio (CA-3): Comprobar flujo UI en navegador.\n"
        "  Vehículo: visual-check (`npm --prefix web run test:e2e`)\n"
        "  Esencial: sí\n"
    )
    contract = parse_criteria_markdown(spec_md, source_stage="spec")

    incomplete_cmds = VerificationCommands(
        test_cmd="PYTHONPATH=src pytest -q",
        lint_cmd="ruff check src tests",
        e2e_cmd="npm --prefix web run test:e2e",
        extra_checks=(),
    )
    flagged = audit_criteria_command_coverage(
        contract,
        incomplete_cmds,
        stage_commands=("test_cmd", "lint_cmd", "extra_checks", "e2e_cmd", "compass check"),
    )
    assert flagged.auto_merge_veto_reason == "criteria:essential-manual-only"
    joined = "\n".join(flagged.validation_issues)
    assert "check:tokens" in joined
    assert "typecheck" in joined
    assert "CA-2:" not in joined

    complete_cmds = VerificationCommands(
        test_cmd="PYTHONPATH=src pytest -q",
        lint_cmd="ruff check src tests",
        e2e_cmd="npm --prefix web run test:e2e",
        extra_checks=(
            "npm --prefix web run test",
            "npm --prefix web run typecheck && npm --prefix web run lint "
            "&& npm --prefix web run check:tokens",
        ),
    )
    clean = audit_criteria_command_coverage(
        contract,
        complete_cmds,
        stage_commands=("test_cmd", "lint_cmd", "extra_checks", "e2e_cmd", "compass check"),
    )
    assert clean.validation_issues == ()

    # Prose mentioning words like "check" or "pytest" without backticked command invocations
    # and explicit mypy missing test:
    mypy_crit = CriteriaContract(
        criteria=(
            AcceptanceCriterion(
                id="CA-9",
                criterion="Ejecutar `mypy src` sin errores.",
                vehicle_kind=VerificationVehicleKind.EXISTING_TEST,
                vehicle_raw="existing-test",
                target="`mypy`",
                essential=True,
                source_stage="spec",
            ),
        )
    )
    mypy_flagged = audit_criteria_command_coverage(
        mypy_crit,
        complete_cmds,
        stage_commands=("test_cmd", "lint_cmd", "extra_checks"),
    )
    assert mypy_flagged.auto_merge_veto_reason == "criteria:validation-issues"
    assert any("mypy" in issue.lower() for issue in mypy_flagged.validation_issues)

    # Empty stage_commands=() means zero enabled COMMAND stages (must NOT fall back to defaults)
    no_cmd_stages = audit_criteria_command_coverage(
        contract,
        complete_cmds,
        stage_commands=(),
    )
    no_cmd_issues = "\n".join(no_cmd_stages.validation_issues)
    assert "pytest" in no_cmd_issues
    assert "check:tokens" in no_cmd_issues


def test_sanitize_change_summary_strips_transient_progress_before_capture_tag() -> None:
    from compass_factory.core.models import StepRunRecord

    noisy_step = StepRunRecord(
        id=1,
        task_id="t-1",
        stage_id="build",
        role="builder",
        runner="agy",
        model="fast",
        attempt=1,
        exit_code=0,
        status="success",
        duration_sec=12.0,
        input_tokens=10,
        output_tokens=10,
        cached_tokens=0,
        cost_usd=0.0,
        summary=(
            "Running the full core `pytest` suite (`ruff check src tests` and "
            "`compass check` already passed). Waiting for `pytest` to complete.\n"
            "[capture:aprobacion-movil]\n\n"
            "Corregidos los hallazgos bloqueantes de la Spec 29."
        ),
        error=None,
        created_at="2026-12-16T21:19:56+00:00",
    )
    cleaned, missing = extract_change_summary("Spec 29", (noisy_step,))
    assert missing is False
    assert cleaned.startswith("Corregidos los hallazgos bloqueantes")
    assert "Waiting for" not in cleaned

    only_waiting = StepRunRecord(
        id=2,
        task_id="t-1",
        stage_id="build",
        role="builder",
        runner="agy",
        model="fast",
        attempt=2,
        exit_code=0,
        status="success",
        duration_sec=5.0,
        input_tokens=10,
        output_tokens=10,
        cached_tokens=0,
        cost_usd=0.0,
        summary="Waiting for pytest to complete.\n[capture:aprobacion-movil]",
        error=None,
        created_at="2026-12-16T21:25:00+00:00",
    )
    fallback, still_missing = extract_change_summary("Spec 29", (only_waiting,))
    assert still_missing is True
    assert "Spec 29" in fallback


def test_budget_breaker_overshoot_preserves_check_error_and_retry_feedback(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()

    build_prompts: list[str] = []

    def handle(req: RunRequest) -> RunResult:
        if "Stage: spec" in req.prompt:
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output="SPEC_DECISION: PROCEED",
                input_tokens=400,
                output_tokens=100,
            )
        if "Stage: build" in req.prompt:
            build_prompts.append(req.prompt)
            if len(build_prompts) == 1:
                (req.workspace_dir / "app.py").write_text("VALUE = 10\n", encoding="utf-8")
                # Overshoot > 2 * 1500 budget inside a single turn
                return RunResult(
                    status=RunStatus.SUCCESS,
                    exit_code=0,
                    output="First build.",
                    input_tokens=2500,
                    output_tokens=700,
                )
            (req.workspace_dir / "app.py").write_text("VALUE = 999\n", encoding="utf-8")
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output="Fixed VALUE.",
                input_tokens=200,
                output_tokens=100,
            )
        if "Stage: code_audit" in req.prompt:
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output="VERDICT: APPROVED",
                input_tokens=100,
                output_tokens=50,
            )
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok")

    cfg = replace(
        _base_config(tmp_path, max_task_tokens=1500),
        commands=VerificationCommands(
            worktree_setup_cmd="N/A",
            test_cmd="python3 -B -c 'import app; assert app.VALUE == 999'",
            lint_cmd="N/A",
            e2e_cmd="N/A",
        ),
    )
    registry = RunnerRegistry()
    registry.register("fake", _ScriptedRunner("fake", handle))
    orch = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(tmp_path / ".worktrees"),
        runner_registry=registry,
        checker=SubprocessChecker(),
    )

    task = orch.enqueue_task(repo, "Check fail + overshoot budget test", cfg)
    paused = orch.run_task(task.task_id, repo, cfg)
    assert paused.status == TaskStatus.AWAITING_APPROVAL
    assert paused.current_stage == "build"

    # Approving once MUST NOT immediately re-pause despite consumed=3700 > 2*1500,
    # and resumed build MUST receive the real AssertionError excerpt from SubprocessChecker.
    orch.approve_task(task.task_id, note="Conceder tramo extra", config=cfg)
    completed = orch.run_task(task.task_id, repo, cfg)
    assert completed.status == TaskStatus.COMPLETED, completed.error
    assert len(build_prompts) == 2
    assert "AssertionError" in build_prompts[1]

    # Retry + immediate budget pause before target build MUST preserve retry note on resume
    reg2 = RunnerRegistry()
    retry_build_prompts: list[str] = []
    retry_calls = 0

    def handle_retry(req: RunRequest) -> RunResult:
        nonlocal retry_calls
        if "Stage: spec" in req.prompt:
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output="SPEC_DECISION: PROCEED",
                input_tokens=100,
                output_tokens=50,
            )
        if "Stage: build" in req.prompt:
            retry_build_prompts.append(req.prompt)
            retry_calls += 1
            if retry_calls == 1:
                return RunResult(
                    status=RunStatus.ERROR,
                    exit_code=1,
                    output="",
                    error="Build crash tras consumo alto",
                    input_tokens=1600,
                    output_tokens=400,
                )
            (req.workspace_dir / "app.py").write_text("VALUE = 999\n", encoding="utf-8")
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output="Built after retry+budget.",
                input_tokens=100,
                output_tokens=50,
            )
        if "Stage: code_audit" in req.prompt:
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output="VERDICT: APPROVED",
                input_tokens=50,
                output_tokens=50,
            )
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok")

    retry_stages = (
        PipelineStageConfig(id="spec", kind=StageKind.AGENT, role="spec_writer", max_retries=2),
        PipelineStageConfig(id="build", kind=StageKind.AGENT, role="builder", max_retries=1),
        PipelineStageConfig(
            id="check",
            kind=StageKind.COMMAND,
            commands=("test_cmd",),
            on_failure_goto="build",
            max_retries=2,
        ),
        PipelineStageConfig(
            id="code_audit",
            kind=StageKind.AGENT,
            role="auditor",
            read_only=True,
            audit_verdict=True,
            on_failure_goto="build",
            max_retries=2,
        ),
        PipelineStageConfig(id="risk_gate", kind=StageKind.GATE, read_only=True, max_retries=1),
    )
    cfg_retry = replace(cfg, stages=retry_stages, budget=BudgetConfig(max_task_tokens=1500))
    reg2.register("fake", _ScriptedRunner("fake", handle_retry))
    orch2 = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(tmp_path / ".worktrees"),
        runner_registry=reg2,
        checker=SubprocessChecker(),
    )
    t2 = orch2.enqueue_task(repo, "Retry then budget pause", cfg_retry)
    failed_t2 = orch2.run_task(t2.task_id, repo, cfg_retry)
    assert failed_t2.status == TaskStatus.FAILED
    orch2.retry_task(
        t2.task_id,
        target_stage="build",
        note="Nota post-retry conservada tras budget",
        requested_by="operator",
        config=cfg_retry,
    )
    retry_paused = orch2.run_task(t2.task_id, repo, cfg_retry)
    assert retry_paused.status == TaskStatus.AWAITING_APPROVAL
    assert retry_paused.current_stage == "build"
    orch2.approve_task(t2.task_id, note="Dale presupuesto", config=cfg_retry)
    retry_done = orch2.run_task(t2.task_id, repo, cfg_retry)
    assert retry_done.status == TaskStatus.COMPLETED, retry_done.error
    assert "Nota post-retry conservada tras budget" in retry_build_prompts[-1]


def test_convergence_custom_audit_stage_and_ignores_runner_errors(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()

    audit_prompts: list[str] = []

    def handle(req: RunRequest) -> RunResult:
        if "Stage: spec" in req.prompt:
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="SPEC_DECISION: PROCEED")
        if "Stage: build" in req.prompt:
            (req.workspace_dir / "app.py").write_text(
                f"VALUE = {len(audit_prompts) + 10}\n", encoding="utf-8"
            )
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Built.")
        if "Stage: security_audit" in req.prompt:
            audit_prompts.append(req.prompt)
            if len(audit_prompts) == 1:
                return RunResult(
                    status=RunStatus.ERROR,
                    exit_code=1,
                    output="",
                    error="Subprocess timed out after 30s",
                )
            if len(audit_prompts) == 2:
                return RunResult(
                    status=RunStatus.SUCCESS,
                    exit_code=0,
                    output="1. **[CRITICAL]** Falta validar input.\nVERDICT: REQUEST_CHANGES",
                )
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok")

    custom_stages = (
        PipelineStageConfig(id="spec", kind=StageKind.AGENT, role="spec_writer", max_retries=2),
        PipelineStageConfig(id="build", kind=StageKind.AGENT, role="builder", max_retries=3),
        PipelineStageConfig(
            id="security_audit",
            kind=StageKind.AGENT,
            role="auditor",
            read_only=True,
            audit_verdict=True,
            on_failure_goto="build",
            max_retries=4,
        ),
        PipelineStageConfig(id="risk_gate", kind=StageKind.GATE, read_only=True, max_retries=1),
    )
    cfg = replace(_base_config(tmp_path), stages=custom_stages)
    registry = RunnerRegistry()
    registry.register("fake", _ScriptedRunner("fake", handle))
    orch = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(tmp_path / ".worktrees"),
        runner_registry=registry,
        checker=SubprocessChecker(),
    )

    task = orch.enqueue_task(repo, "Custom audit stage test", cfg)
    done = orch.run_task(task.task_id, repo, cfg)
    assert done.status == TaskStatus.COMPLETED
    assert len(audit_prompts) == 3

    _assert_same_audit_scope(audit_prompts)
    assert all("Subprocess timed out after 30s" not in prompt for prompt in audit_prompts)
    assert all("Falta validar input" not in prompt for prompt in audit_prompts)
