"""TDD tests for Spec 28: Recovering FAILED tasks without losing prior work."""

from __future__ import annotations

import pytest

from compass_factory.core.fsm import DEFAULT_PIPELINE_STAGES
from compass_factory.core.models import (
    DeliveryEffectsSummary,
    FailureCause,
    PipelineStageConfig,
    RoleRoutingConfig,
    StageKind,
    StepRunRecord,
    TaskRecord,
    TaskStatus,
    WorktreeIntegrityStatus,
)
from compass_factory.core.retry import (
    DELIVERY_RETRY_STAGE_ID,
    RetryIntegrityError,
    build_retry_diagnostics,
    classify_failure_cause,
    deserialize_retry_state,
    merge_role_overrides,
    propose_retry_targets,
    serialize_retry_state,
)


def _make_task(**overrides: object) -> TaskRecord:
    base = dict(
        task_id="task-fail-001",
        repo_path="/tmp/repo",
        title="Test failed task",
        status=TaskStatus.FAILED,
        current_stage="code_audit",
        paused_from_stage=None,
        retry_after=None,
        worktree_path="/tmp/wt/task-fail-001",
        branch_name="factory/task-fail-001",
        error="VERDICT: REQUEST_CHANGES\nMissing edge case test.",
        total_input_tokens=1000,
        total_output_tokens=400,
        total_cached_tokens=200,
        total_cost_usd=0.05,
        created_at="2026-12-15T10:00:00+00:00",
        updated_at="2026-12-15T10:05:00+00:00",
        workflow_name="sdd",
    )
    base.update(overrides)
    return TaskRecord(**base)  # type: ignore[arg-type]


def _make_step(
    *,
    step_id: int = 1,
    stage_id: str = "code_audit",
    runner: str = "opencode",
    status: str = "failure",
    attempt: int = 1,
    summary: str | None = None,
    error: str | None = None,
) -> StepRunRecord:
    return StepRunRecord(
        id=step_id,
        task_id="task-fail-001",
        stage_id=stage_id,
        role=None,
        runner=runner,
        model="fast",
        attempt=attempt,
        exit_code=1 if status == "failure" else 0,
        status=status,
        duration_sec=1.5,
        input_tokens=100,
        output_tokens=50,
        cached_tokens=0,
        cost_usd=0.01,
        summary=summary,
        error=error,
        created_at="2026-12-15T10:04:00+00:00",
    )


def test_classify_failure_cause_and_propose_targets_for_sdd_and_odd_audit() -> None:
    sdd_task = _make_task(current_stage="code_audit")
    sdd_steps = [
        _make_step(step_id=1, stage_id="spec", runner="agy", status="success"),
        _make_step(step_id=2, stage_id="build", runner="agy", status="success"),
        _make_step(step_id=3, stage_id="check", runner="subprocess_checker", status="success"),
        _make_step(
            step_id=4,
            stage_id="code_audit",
            runner="opencode",
            status="failure",
            summary="VERDICT: REQUEST_CHANGES",
        ),
    ]
    cause = classify_failure_cause(sdd_task, sdd_steps, DEFAULT_PIPELINE_STAGES)
    assert cause == FailureCause.AUDIT

    rec_stage, _reason, options = propose_retry_targets(
        task=sdd_task,
        cause=cause,
        stages=DEFAULT_PIPELINE_STAGES,
    )
    assert rec_stage == "build"
    option_ids = [opt.stage_id for opt in options]
    assert "build" in option_ids
    assert "spec" in option_ids
    assert "code_audit" in option_ids
    assert DELIVERY_RETRY_STAGE_ID not in option_ids

    odd_stages = (
        PipelineStageConfig(
            id="explore",
            kind=StageKind.AGENT,
            role="spec_writer",
            read_only=True,
            decision_gate=True,
        ),
        PipelineStageConfig(id="implement", kind=StageKind.AGENT, role="builder", read_only=False),
        PipelineStageConfig(
            id="verify",
            kind=StageKind.COMMAND,
            commands=("pytest",),
            on_failure_goto="implement",
        ),
        PipelineStageConfig(
            id="review",
            kind=StageKind.AGENT,
            role="auditor",
            read_only=True,
            audit_verdict=True,
            on_failure_goto="implement",
            on_escalate_goto="explore",
        ),
        PipelineStageConfig(id="risk_gate", kind=StageKind.GATE, read_only=True),
    )
    odd_task = _make_task(current_stage="review", workflow_name="compass-odd")
    odd_steps = [
        _make_step(step_id=1, stage_id="review", runner="opencode", status="failure"),
    ]
    odd_cause = classify_failure_cause(odd_task, odd_steps, odd_stages)
    assert odd_cause == FailureCause.AUDIT
    odd_rec, _odd_reason, odd_opts = propose_retry_targets(
        task=odd_task,
        cause=odd_cause,
        stages=odd_stages,
    )
    assert odd_rec == "implement"
    assert [o.stage_id for o in odd_opts][:3] == ["implement", "review", "explore"]


def test_classify_delivery_failure_proposes_delivery_only_and_checks_effects() -> None:
    task = _make_task(
        current_stage="risk_gate",
        error="PR delivery failed: network timeout",
        pr_url="https://github.com/org/repo/pull/42",
    )
    steps = [
        _make_step(step_id=1, stage_id="build", runner="agy", status="success"),
        _make_step(step_id=2, stage_id="risk_gate", runner="risk_gate", status="success"),
        _make_step(
            step_id=3,
            stage_id="risk_gate",
            runner="pr_delivery",
            status="failure",
            error="network timeout",
        ),
    ]
    cause = classify_failure_cause(task, steps, DEFAULT_PIPELINE_STAGES)
    assert cause == FailureCause.DELIVERY

    rec_stage, _reason, options = propose_retry_targets(
        task=task,
        cause=cause,
        stages=DEFAULT_PIPELINE_STAGES,
    )
    assert rec_stage == DELIVERY_RETRY_STAGE_ID
    assert options[0].stage_id == DELIVERY_RETRY_STAGE_ID
    assert options[0].recommended is True


def test_diagnostics_reports_integrity_and_role_override_merge() -> None:
    task = _make_task(
        role_overrides_json='{"builder": {"runner": "agy", "model": "fast"}}',
    )
    merged = merge_role_overrides(
        task.role_overrides_json,
        {"auditor": RoleRoutingConfig(runner="codex", model="gpt-5.4")},
    )
    assert merged["builder"] == RoleRoutingConfig(runner="agy", model="fast")
    assert merged["auditor"] == RoleRoutingConfig(runner="codex", model="gpt-5.4")

    integrity = WorktreeIntegrityStatus(
        worktree_exists=False,
        branch_exists=True,
        branch_matches=False,
        repo_matches=True,
        has_merge_conflict=False,
        base_ref_resolvable=True,
        workflow_available=True,
        issues=("Worktree missing on disk, but local branch factory/task-fail-001 exists.",),
        recovery_options=("reattach",),
    )
    diag = build_retry_diagnostics(
        task=task,
        step_runs=[],
        stages=DEFAULT_PIPELINE_STAGES,
        integrity=integrity,
        changed_files=(),
        untracked_files=(),
        added_lines=0,
        deleted_lines=0,
        spec_files=(),
        delivery_effects=DeliveryEffectsSummary(
            has_commit=True, pr_url=None, pending_delivery=False
        ),
        dependency_met=True,
    )
    assert diag.can_retry is False
    assert diag.integrity.recovery_options == ("reattach",)
    assert (
        "reattach" in " ".join(diag.integrity.issues).lower()
        or diag.integrity.recovery_options == ("reattach",)
    )

    state_json = serialize_retry_state(
        requested_by="cli",
        from_stage="code_audit",
        to_stage="build",
        delivery_only=False,
        retry_count=1,
        previous_error="boom",
        overrides=merged,
    )
    parsed = deserialize_retry_state(state_json)
    assert parsed is not None
    assert parsed["requested_by"] == "cli"
    assert parsed["to_stage"] == "build"
    assert parsed["retry_count"] == 1
    assert isinstance(RetryIntegrityError("x"), ValueError)


@pytest.mark.parametrize(
    ("workflow", "enable_refuter", "audit_roles"),
    [
        ("odd", False, ("reviewer",)),
        ("compass-odd", True, ("reviewer", "refuter")),
        ("odd-no-rdd", True, ()),
    ],
)
def test_retry_projects_historical_overrides_on_active_odd_roles(
    tmp_path, workflow, enable_refuter, audit_roles
):
    from test_review_breaker import Lab

    from compass_factory.adapters.workflow_loader import FileWorkflowLoader
    from compass_factory.core.workflows import serialize_role_overrides

    lab = Lab(tmp_path, workflow=workflow, stages=FileWorkflowLoader().load(workflow).stages)
    inherited = RoleRoutingConfig("fake", "historical")
    explicit = RoleRoutingConfig("fake", "explicit")
    task = lab.store.create_task(
        "old", str(lab.repo), "Historical ODD", "implement",
        workflow_name=workflow,
        enable_refuter=enable_refuter,
        role_overrides_json=serialize_role_overrides({
            "builder": inherited,
            "auditor": inherited,
            "spec_writer": inherited,
            "explorer": explicit,
        }),
    )
    diag = lab.orch.diagnose_retry(task.task_id, config=lab.cfg)
    assert diag.current_role_overrides == {
        "worker": inherited,
        "explorer": explicit,
        "consolidator": inherited,
        **dict.fromkeys(audit_roles, inherited),
    }


def test_retry_with_new_worker_can_replace_a_retired_legacy_runner(tmp_path):
    from test_review_breaker import Lab

    from compass_factory.adapters.git_worktree import GitWorktreeManager
    from compass_factory.adapters.workflow_loader import FileWorkflowLoader
    from compass_factory.core.models import RunResult, RunStatus

    profile = FileWorkflowLoader().load("compass-odd")
    lab = Lab(tmp_path, workflow=profile.name, stages=profile.stages)
    task = lab.store.create_task(
        "old", str(lab.repo), "Historical ODD", "implement",
        workflow_name=profile.name,
        role_overrides_json='{"builder": {"runner":"retired", "model":"X"}}',
    )
    wt = GitWorktreeManager(lab.cfg.worktree_base_dir).create_worktree(lab.repo, task.task_id)
    lab.store.transition_task(task.task_id, TaskStatus.RUNNING)
    lab.store.update_task_progress(
        task.task_id, worktree_path=str(wt.worktree_path), branch_name=wt.branch_name
    )
    lab.store.transition_task(task.task_id, TaskStatus.FAILED)
    models = []

    def run(req):
        models.append(req.model)
        return RunResult(RunStatus.SUCCESS, 0, "done")

    lab.run = run
    lab.orch.retry_task(
        task.task_id, target_stage="implement", config=lab.cfg,
        role_overrides={"worker": RoleRoutingConfig("fake", "replacement")},
    )
    result = lab.orch.run_task(task.task_id, lab.repo, lab.cfg)
    assert result.status == TaskStatus.COMPLETED, result.error
    assert models == ["replacement"]


def test_retry_preserves_other_consumers_of_a_shared_legacy_route():
    stages = (
        PipelineStageConfig(id="build", kind=StageKind.AGENT, role="builder"),
        PipelineStageConfig(id="fix", kind=StageKind.AGENT, role="worker"),
        PipelineStageConfig(
            id="review", kind=StageKind.AGENT, role="reviewer", refuter_role="refuter",
            read_only=True,
        ),
    )
    existing = (
        '{"builder":{"runner":"agy","model":"X"}, "auditor":{"runner":"codex","model":"Y"}}'
    )
    update = RoleRoutingConfig("new", "Z")
    merged = merge_role_overrides(
        existing, {"worker": update, "reviewer": update}, stages=stages, enable_refuter=True
    )
    assert merged["builder"] == RoleRoutingConfig("agy", "X")
    assert merged["auditor"] == RoleRoutingConfig("codex", "Y")


def test_sqlite_retry_task_is_atomic_validates_deps_and_keeps_legacy_db_compat(tmp_path) -> None:
    import sqlite3
    import subprocess

    from compass_factory.adapters.sqlite_store import SqliteTaskStore
    from compass_factory.core.fsm import DependencyNotMetError, InvalidStateTransitionError
    from compass_factory.core.models import StepRunInput

    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE tasks (
            task_id TEXT PRIMARY KEY,
            repo_path TEXT NOT NULL,
            title TEXT NOT NULL,
            status TEXT NOT NULL,
            current_stage TEXT NOT NULL,
            paused_from_stage TEXT,
            retry_after TEXT,
            worktree_path TEXT,
            branch_name TEXT,
            error TEXT,
            total_input_tokens INTEGER NOT NULL DEFAULT 0,
            total_output_tokens INTEGER NOT NULL DEFAULT 0,
            total_cached_tokens INTEGER NOT NULL DEFAULT 0,
            total_cost_usd REAL NOT NULL DEFAULT 0.0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE step_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id TEXT NOT NULL,
            stage_id TEXT NOT NULL,
            role TEXT,
            runner TEXT,
            model TEXT,
            attempt INTEGER NOT NULL,
            exit_code INTEGER NOT NULL,
            status TEXT NOT NULL,
            duration_sec REAL NOT NULL,
            input_tokens INTEGER NOT NULL DEFAULT 0,
            output_tokens INTEGER NOT NULL DEFAULT 0,
            cached_tokens INTEGER NOT NULL DEFAULT 0,
            cost_usd REAL NOT NULL DEFAULT 0.0,
            summary TEXT,
            error TEXT,
            created_at TEXT NOT NULL
        );
        INSERT INTO tasks (
            task_id, repo_path, title, status, current_stage,
            total_input_tokens, total_output_tokens, total_cached_tokens, total_cost_usd,
            created_at, updated_at, error
        ) VALUES (
            'task-e5c1b3b7a6', '/tmp/legacy-repo', 'Historical reference task',
            'FAILED', 'code_audit',
            1200, 300, 100, 0.08,
            '2026-12-01T10:00:00+00:00', '2026-12-01T10:15:00+00:00', 'Audit rejected x3'
        );
        """
    )
    conn.commit()
    conn.close()

    store = SqliteTaskStore(db_path)
    store.initialize()

    # Historical task remains readable and untouched
    hist = store.get_task("task-e5c1b3b7a6")
    assert hist is not None
    assert hist.status == TaskStatus.FAILED
    assert hist.total_cost_usd == pytest.approx(0.08)
    assert hist.base_ref is None
    assert hist.parked_at is None

    # Dependency unmet blocks retry_task atomically
    store.create_task("parent-dep", str(tmp_path / "repo"), "Parent")
    store.transition_task("parent-dep", TaskStatus.RUNNING)

    store.create_task(
        "child-task",
        str(tmp_path / "repo"),
        "Child",
        depends_on_task_id="parent-dep",
    )
    store.transition_task("parent-dep", TaskStatus.FAILED, error="parent failed")
    store.transition_task("child-task", TaskStatus.FAILED, current_stage="build", error="blocked")

    with pytest.raises(DependencyNotMetError):
        store.retry_task(
            "child-task",
            target_stage="build",
            step_input=StepRunInput(stage_id="build", runner="human_governance", status="retry"),
        )
    assert store.get_task("child-task").status == TaskStatus.FAILED  # type: ignore[union-attr]

    # Once parent completes, retry_task succeeds once and rejects second concurrent attempt
    store.retry_task(
        "parent-dep",
        target_stage="spec",
        step_input=StepRunInput(stage_id="spec", runner="human_governance", status="retry"),
    )
    store.transition_task("parent-dep", TaskStatus.RUNNING)
    store.transition_task("parent-dep", TaskStatus.COMPLETED)

    retried = store.retry_task(
        "child-task",
        target_stage="build",
        step_input=StepRunInput(
            stage_id="build",
            runner="human_governance",
            status="retry",
            summary="Retry requested by cli",
        ),
        retry_state_json='{"to_stage": "build"}',
    )
    assert retried.status == TaskStatus.QUEUED
    assert retried.current_stage == "build"
    assert retried.error is None

    with pytest.raises(InvalidStateTransitionError):
        store.retry_task(
            "child-task",
            target_stage="build",
            step_input=StepRunInput(stage_id="build", runner="human_governance", status="retry"),
        )

    # Park FAILED task preserves status and sets parked_at
    store.create_task("park-me", str(tmp_path / "repo"), "Park me")
    store.transition_task("park-me", TaskStatus.FAILED, current_stage="check", error="later")
    parked = store.park_task(
        "park-me",
        reason="Waiting on upstream",
        step_input=StepRunInput(
            stage_id="check",
            runner="human_governance",
            status="parked",
            summary="Waiting on upstream",
        ),
    )
    assert parked.status == TaskStatus.FAILED
    assert parked.parked_at is not None
    assert parked.parked_reason == "Waiting on upstream"

    # GitWorktreeManager integrity inspection & non-destructive reattach
    repo = tmp_path / "git-repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.name", "Test"], cwd=repo, check=True, capture_output=True
    )
    subprocess.run(
        ["git", "config", "user.email", "t@e.com"], cwd=repo, check=True, capture_output=True
    )
    (repo / "app.py").write_text("v1\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)
    base_sha = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True
    ).stdout.strip()

    from compass_factory.adapters.git_worktree import GitWorktreeManager

    wt_mgr = GitWorktreeManager(tmp_path / "worktrees")
    wt = wt_mgr.create_worktree(repo, "wt-rec", base_ref=base_sha)
    (wt.worktree_path / "untracked_note.py").write_text("# keep me\n", encoding="utf-8")
    wt_mgr.commit_changes(wt.worktree_path, "prior commit")
    (wt.worktree_path / "wip_untracked.txt").write_text("wip\n", encoding="utf-8")

    insp = wt_mgr.inspect_worktree_state(
        repo_path=repo,
        worktree_path=wt.worktree_path,
        branch_name=wt.branch_name,
        base_ref=base_sha,
    )
    assert insp.worktree_exists is True
    assert insp.branch_matches is True
    assert insp.repo_matches is True
    assert insp.base_ref_resolvable is True
    assert insp.has_commit_ahead is True
    assert "wip_untracked.txt" in insp.untracked_files

    # Remove worktree directory manually while keeping branch, then inspect & reattach
    import shutil
    shutil.rmtree(wt.worktree_path)
    subprocess.run(["git", "worktree", "prune"], cwd=repo, check=True, capture_output=True)
    missing_insp = wt_mgr.inspect_worktree_state(
        repo_path=repo,
        worktree_path=wt.worktree_path,
        branch_name=wt.branch_name,
        base_ref=base_sha,
    )
    assert missing_insp.worktree_exists is False
    assert missing_insp.branch_exists is True

    reattached = wt_mgr.reattach_worktree(
        repo_path=repo,
        task_id="wt-rec",
        branch_name=wt.branch_name,
        worktree_path=wt.worktree_path,
    )
    assert (reattached.worktree_path / "untracked_note.py").is_file()


def _init_git_repo_for_orch(repo_path) -> str:
    import subprocess

    repo_path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.name", "Test"], cwd=repo_path, check=True, capture_output=True
    )
    subprocess.run(
        ["git", "config", "user.email", "t@e.com"], cwd=repo_path, check=True, capture_output=True
    )
    (repo_path / "app.py").write_text("def val():\n    return 1\n", encoding="utf-8")
    (repo_path / "test_app.py").write_text(
        "from app import val\n\ndef test_val():\n    assert val() == 1\n", encoding="utf-8"
    )
    subprocess.run(["git", "add", "."], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Init"], cwd=repo_path, check=True, capture_output=True)
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo_path, check=True, capture_output=True, text=True
    ).stdout.strip()


def test_orchestrator_sdd_audit_retry_preserves_untracked_budget_overrides_and_clean_auditor(
    tmp_path,
) -> None:
    import sys
    from pathlib import Path

    from compass_factory.adapters.git_worktree import GitWorktreeManager
    from compass_factory.adapters.sqlite_store import SqliteTaskStore
    from compass_factory.adapters.subprocess_checker import SubprocessChecker
    from compass_factory.core.models import (
        FactoryConfig,
        RiskPolicyConfig,
        RunRequest,
        RunResult,
        RunStatus,
        TimeoutConfig,
        VerificationCommands,
    )
    from compass_factory.core.orchestrator import SddPipelineOrchestrator
    from compass_factory.core.registry import RunnerRegistry
    from compass_factory.core.verification import deserialize_verification_evidence

    repo = tmp_path / "repo"
    base_sha = _init_git_repo_for_orch(repo)
    stages = (
        PipelineStageConfig(
            id="spec", kind=StageKind.AGENT, role="spec_writer", decision_gate=True
        ),
        PipelineStageConfig(id="build", kind=StageKind.AGENT, role="builder"),
        PipelineStageConfig(
            id="check",
            kind=StageKind.COMMAND,
            commands=("test_cmd",),
            on_failure_goto="build",
            max_retries=1,
        ),
        PipelineStageConfig(
            id="code_audit",
            kind=StageKind.AGENT,
            role="auditor",
            read_only=True,
            audit_verdict=True,
            on_failure_goto="build",
            on_escalate_goto="spec",
            max_retries=0,
        ),
        PipelineStageConfig(id="risk_gate", kind=StageKind.GATE, read_only=True),
    )
    cfg = FactoryConfig(
        db_path=tmp_path / "factory.db",
        worktree_base_dir=tmp_path / "worktrees",
        brain_path=None,
        commands=VerificationCommands(
            test_cmd=f'"{sys.executable}" -m pytest -q',
            lint_cmd="N/A",
            e2e_cmd="N/A",
        ),
        roles={
            "spec_writer": RoleRoutingConfig(runner="fake-spec", model="m-spec"),
            "builder": RoleRoutingConfig(runner="fake-builder", model="m-build-1"),
            "auditor": RoleRoutingConfig(runner="fake-auditor", model="m-audit"),
        },
        stages=stages,
        timeouts=TimeoutConfig(agent_timeout_sec=30, command_timeout_sec=30),
        risk_policy=RiskPolicyConfig(auto_merge_low_risk=True),
    )

    builder_prompts: list[str] = []
    alt_builder_prompts: list[str] = []
    auditor_prompts: list[str] = []
    audit_calls = 0

    class _Runner:
        def __init__(self, name: str, fn) -> None:
            self.name = name
            self._fn = fn

        def run(self, request: RunRequest) -> RunResult:
            return self._fn(request)

    def spec_fn(req: RunRequest) -> RunResult:
        spec_dir = req.workspace_dir / "specs" / "01-demo"
        spec_dir.mkdir(parents=True, exist_ok=True)
        (spec_dir / "spec.md").write_text("# Spec\n", encoding="utf-8")
        return RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output="SPEC_DECISION: PROCEED",
            input_tokens=100,
            output_tokens=50,
            cost_usd=0.01,
        )

    def build_fn(req: RunRequest) -> RunResult:
        builder_prompts.append(req.prompt)
        (req.workspace_dir / "untracked_draft.py").write_text(
            "# kept untracked\n", encoding="utf-8"
        )
        return RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output="built initial",
            input_tokens=200,
            output_tokens=100,
            cost_usd=0.02,
        )

    def alt_build_fn(req: RunRequest) -> RunResult:
        alt_builder_prompts.append(req.prompt)
        # Keep existing untracked_draft.py and add feature fix
        assert (req.workspace_dir / "untracked_draft.py").is_file()
        (req.workspace_dir / "feature_fix.py").write_text("x = 1\n", encoding="utf-8")
        return RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output="fixed audit issue",
            input_tokens=150,
            output_tokens=75,
            cost_usd=0.015,
        )

    def audit_fn(req: RunRequest) -> RunResult:
        nonlocal audit_calls
        audit_calls += 1
        auditor_prompts.append(req.prompt)
        if audit_calls == 1:
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output=(
                    "SECRET_PRIOR_AUDIT_FINDING: missing feature_fix.py\n"
                    "VERDICT: REQUEST_CHANGES"
                ),
                input_tokens=100,
                output_tokens=40,
                cost_usd=0.01,
            )
        if audit_calls == 2:
            # Clean independent audit retry must NOT receive previous audit report!
            assert "SECRET_PRIOR_AUDIT_FINDING" not in req.prompt
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output="SECOND_AUDIT_REPORT\nVERDICT: REQUEST_CHANGES",
                input_tokens=100,
                output_tokens=40,
                cost_usd=0.01,
            )
        assert "SECRET_PRIOR_AUDIT_FINDING" not in req.prompt
        return RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output="VERDICT: APPROVED",
            input_tokens=100,
            output_tokens=40,
            cost_usd=0.01,
        )

    reg = RunnerRegistry()
    reg.register("fake-spec", _Runner("fake-spec", spec_fn))
    reg.register("fake-builder", _Runner("fake-builder", build_fn))
    reg.register("alt-builder", _Runner("alt-builder", alt_build_fn))
    reg.register("fake-auditor", _Runner("fake-auditor", audit_fn))

    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    wt_mgr = GitWorktreeManager(cfg.worktree_base_dir)
    orch = SddPipelineOrchestrator(
        store=store,
        worktree_manager=wt_mgr,
        runner_registry=reg,
        checker=SubprocessChecker(),
    )

    task = orch.enqueue_task(repo, "Retryable SDD task", cfg, task_id="task-sdd-retry")
    failed = orch.run_task(task.task_id, repo, cfg, base_ref=base_sha)
    assert failed.status == TaskStatus.FAILED
    assert failed.current_stage == "code_audit"
    assert failed.worktree_path is not None
    assert (Path(failed.worktree_path) / "untracked_draft.py").is_file()
    cost_before_retry = failed.total_cost_usd
    steps_before_retry = len(store.list_step_runs(task.task_id))

    diag = orch.diagnose_retry(task.task_id, config=cfg)
    assert diag.failure_cause == FailureCause.AUDIT
    assert diag.recommended_stage == "build"
    assert "untracked_draft.py" in diag.recoverable_changes.untracked_files
    assert "specs/01-demo/spec.md" in diag.recoverable_changes.spec_files
    assert diag.previous_attempts["code_audit"] == 1
    assert diag.can_retry is True

    # 1. Retry directly to code_audit (clean independent audit): prior audit report MUST NOT leak
    requeued_audit = orch.retry_task(
        task.task_id,
        target_stage="code_audit",
        requested_by="alice",
        config=cfg,
    )
    assert requeued_audit.status == TaskStatus.QUEUED
    assert requeued_audit.current_stage == "code_audit"
    failed_again = orch.run_task(task.task_id, repo, cfg, auto_commit=False)
    assert failed_again.status == TaskStatus.FAILED
    assert audit_calls == 2

    # 2. Retry to build with role override for builder; builder gets SECOND_AUDIT_REPORT
    requeued_build = orch.retry_task(
        task.task_id,
        target_stage="build",
        requested_by="bob",
        note="Fix and re-verify",
        role_overrides={"builder": RoleRoutingConfig(runner="alt-builder", model="m-build-2")},
        config=cfg,
    )
    assert requeued_build.status == TaskStatus.QUEUED
    stale_ev = deserialize_verification_evidence(requeued_build.verification_evidence_json)
    assert stale_ev is not None and stale_ev.evidence_stale is True

    completed = orch.run_task(task.task_id, repo, cfg)
    assert completed.status == TaskStatus.COMPLETED
    assert completed.total_cost_usd > cost_before_retry
    assert len(alt_builder_prompts) == 1
    assert "SECOND_AUDIT_REPORT" in alt_builder_prompts[0]
    all_steps = store.list_step_runs(task.task_id)
    assert len(all_steps) > steps_before_retry
    retry_steps = [s for s in all_steps if s.runner == "human_governance" and s.status == "retry"]
    assert len(retry_steps) == 2
    assert "alice" in (retry_steps[0].summary or "")
    assert "bob" in (retry_steps[1].summary or "")


def test_orchestrator_delivery_retry_idempotent_hygiene_and_backlog_decoupled(tmp_path) -> None:
    import subprocess
    import sys
    from datetime import UTC, datetime, timedelta
    from pathlib import Path

    from compass_factory.adapters.git_worktree import GitWorktreeManager
    from compass_factory.adapters.sqlite_store import SqliteTaskStore
    from compass_factory.adapters.subprocess_checker import SubprocessChecker
    from compass_factory.core.backlog import BacklogService
    from compass_factory.core.hygiene import WorktreeHygieneService
    from compass_factory.core.models import (
        BacklogItemStatus,
        DeliveryConfig,
        FactoryConfig,
        GitSyncConfig,
        PrDeliveryResult,
        RiskPolicyConfig,
        RunRequest,
        RunResult,
        RunStatus,
        TimeoutConfig,
        VerificationCommands,
    )
    from compass_factory.core.orchestrator import SddPipelineOrchestrator
    from compass_factory.core.registry import RunnerRegistry
    from compass_factory.ports.pr_delivery import PrDeliveryError

    repo = tmp_path / "repo"
    base_sha = _init_git_repo_for_orch(repo)
    subprocess.run(
        ["git", "remote", "add", "origin", "https://github.com/org/repo.git"],
        cwd=repo,
        check=True,
    )
    stages = (
        PipelineStageConfig(
            id="explore",
            kind=StageKind.AGENT,
            role="spec_writer",
            read_only=True,
            decision_gate=True,
        ),
        PipelineStageConfig(id="implement", kind=StageKind.AGENT, role="builder"),
        PipelineStageConfig(
            id="verify",
            kind=StageKind.COMMAND,
            commands=("test_cmd",),
            on_failure_goto="implement",
        ),
        PipelineStageConfig(id="risk_gate", kind=StageKind.GATE, read_only=True),
    )
    cfg = FactoryConfig(
        db_path=tmp_path / "factory.db",
        worktree_base_dir=tmp_path / "worktrees",
        brain_path=None,
        commands=VerificationCommands(
            test_cmd=f'"{sys.executable}" -m pytest -q',
            lint_cmd="N/A",
            e2e_cmd="N/A",
        ),
        roles={
            "spec_writer": RoleRoutingConfig(runner="fake-spec", model="m1"),
            "builder": RoleRoutingConfig(runner="fake-build", model="m2"),
        },
        stages=stages,
        timeouts=TimeoutConfig(agent_timeout_sec=30, command_timeout_sec=30),
        risk_policy=RiskPolicyConfig(auto_merge_low_risk=True),
        delivery=DeliveryConfig(enabled=True),
        git_sync=GitSyncConfig(fetch_before_worktree=False, merge_before_push=False),
    )

    exec_counts = {"explore": 0, "implement": 0}

    class _Runner:
        def __init__(self, name: str, fn) -> None:
            self.name = name
            self._fn = fn

        def run(self, request: RunRequest) -> RunResult:
            return self._fn(request)

    def spec_fn(req: RunRequest) -> RunResult:
        exec_counts["explore"] += 1
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="SPEC_DECISION: PROCEED")

    def build_fn(req: RunRequest) -> RunResult:
        exec_counts["implement"] += 1
        (req.workspace_dir / "odd_feat.py").write_text("y = 2\n", encoding="utf-8")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="implemented")

    class _FlakyDelivery:
        def __init__(self) -> None:
            self.calls: list[dict] = []
            self.fail_next = True

        def deliver_pr(self, **kwargs) -> PrDeliveryResult:
            self.calls.append(kwargs)
            if self.fail_next:
                self.fail_next = False
                raise PrDeliveryError("network glitch after push")
            return PrDeliveryResult(
                branch_name=kwargs["branch_name"],
                pr_url="https://github.com/org/repo/pull/77",
                draft=False,
                merged=True,
                action="pr_merged",
            )

    reg = RunnerRegistry()
    reg.register("fake-spec", _Runner("fake-spec", spec_fn))
    reg.register("fake-build", _Runner("fake-build", build_fn))
    delivery = _FlakyDelivery()

    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    wt_mgr = GitWorktreeManager(cfg.worktree_base_dir)
    orch = SddPipelineOrchestrator(
        store=store,
        worktree_manager=wt_mgr,
        runner_registry=reg,
        checker=SubprocessChecker(),
        pr_delivery=delivery,
    )
    backlog = BacklogService(store=store, orchestrator=orch)
    item = backlog.create_item(repo_alias="demo", repo_path=repo, title="ODD delivery retry")
    launched_item, task = backlog.launch_item(item.item_id, config=cfg)
    assert launched_item.status == BacklogItemStatus.QUEUED

    failed = orch.run_task(task.task_id, repo, cfg, base_ref=base_sha)
    assert failed.status == TaskStatus.FAILED
    assert exec_counts == {"explore": 1, "implement": 1}

    # Backlog item remains QUEUED while linked task is FAILED, and launch_item blocks duplicate
    fetched_item = backlog.get_item(item.item_id)
    assert fetched_item.status == BacklogItemStatus.QUEUED
    assert backlog.get_linked_task_status(fetched_item.task_id) == TaskStatus.FAILED
    linked_diag = backlog.get_linked_task_diagnostics(item.item_id, config=cfg)
    assert linked_diag is not None
    assert linked_diag.failure_cause == FailureCause.DELIVERY
    assert linked_diag.recommended_stage == DELIVERY_RETRY_STAGE_ID

    # WorktreeHygieneService must protect clean FAILED worktree from ordinary prune!
    assert failed.worktree_path is not None
    assert not wt_mgr.is_worktree_dirty(Path(failed.worktree_path))
    with store._connect(write=True) as conn:
        old_ts = (datetime.now(UTC) - timedelta(days=30)).isoformat()
        conn.execute("UPDATE tasks SET updated_at = ? WHERE task_id = ?;", (old_ts, task.task_id))
    hygiene = WorktreeHygieneService(store=store, worktree_manager=wt_mgr)
    prune_report = hygiene.prune([repo], retention_days=7, dry_run=False, force_dirty=False)
    assert prune_report.pruned == 0
    assert Path(failed.worktree_path).is_dir()

    # Retry delivery-only: must NOT re-run explore/implement and completes delivery idempotently
    retried = orch.retry_task(task.task_id, target_stage=DELIVERY_RETRY_STAGE_ID, config=cfg)
    assert retried.task_id == task.task_id
    assert retried.status == TaskStatus.QUEUED

    completed = orch.run_task(task.task_id, repo, cfg)
    assert completed.status == TaskStatus.COMPLETED
    assert completed.pr_url == "https://github.com/org/repo/pull/77"
    assert exec_counts == {"explore": 1, "implement": 1}
    backlog.sync_task_status(completed.task_id)
    assert backlog.get_item(item.item_id).status == BacklogItemStatus.DONE


def test_cli_retry_diagnose_park_reattach_and_telegram_bot_notifier(tmp_path) -> None:
    import json
    import shutil
    import subprocess

    from typer.testing import CliRunner

    from compass_factory.adapters.git_worktree import GitWorktreeManager
    from compass_factory.adapters.notifiers import TelegramNotifier
    from compass_factory.adapters.sqlite_store import SqliteTaskStore
    from compass_factory.adapters.subprocess_checker import SubprocessChecker
    from compass_factory.cli import app
    from compass_factory.core.models import (
        FactoryConfig,
        NotificationEvent,
        RiskPolicyConfig,
        TelegramUpdate,
        TimeoutConfig,
        VerificationCommands,
    )
    from compass_factory.core.orchestrator import SddPipelineOrchestrator
    from compass_factory.core.registry import RunnerRegistry
    from compass_factory.core.telegram_bot import TelegramBotService

    repo = tmp_path / "repo"
    base_sha = _init_git_repo_for_orch(repo)
    db_path = tmp_path / "factory.db"
    wt_base = tmp_path / "worktrees"
    (repo / "factory.yaml").write_text(
        f"db_path: {db_path}\nworktree_base_dir: {wt_base}\n",
        encoding="utf-8",
    )

    store = SqliteTaskStore(db_path)
    store.initialize()
    wt_mgr = GitWorktreeManager(wt_base)
    wt = wt_mgr.create_worktree(repo, "task-cli-1", base_ref=base_sha)
    (wt.worktree_path / "draft.py").write_text("x = 1\n", encoding="utf-8")
    wt_mgr.commit_changes(wt.worktree_path, "prior commit")

    store.create_task("task-cli-1", str(repo), "CLI retry task", initial_stage="code_audit")
    store.transition_task(
        "task-cli-1",
        TaskStatus.RUNNING,
        current_stage="code_audit",
        worktree_path=str(wt.worktree_path),
        branch_name=wt.branch_name,
    )
    store.transition_task(
        "task-cli-1",
        TaskStatus.FAILED,
        current_stage="code_audit",
        error="VERDICT: REQUEST_CHANGES",
    )

    runner = CliRunner()
    diag_res = runner.invoke(
        app,
        ["retry", "task-cli-1", "--repo", str(repo), "--diagnose", "--json"],
    )
    assert diag_res.exit_code == 0, diag_res.output
    diag_payload = json.loads(diag_res.stdout)
    assert diag_payload["failure_cause"] == "audit"
    assert diag_payload["recommended_stage"] == "build"

    bad_stage = runner.invoke(
        app,
        ["retry", "task-cli-1", "--repo", str(repo), "--stage", "nonexistent"],
    )
    assert bad_stage.exit_code != 0

    park_res = runner.invoke(
        app,
        [
            "retry",
            "task-cli-1",
            "--repo",
            str(repo),
            "--park",
            "--note",
            "Hold for review",
            "--json",
        ],
    )
    assert park_res.exit_code == 0, park_res.output
    assert json.loads(park_res.stdout)["parked_reason"] == "Hold for review"

    # Remove worktree directory on disk -> CLI retry without recovery must fail explaining options
    shutil.rmtree(wt.worktree_path)
    subprocess.run(["git", "worktree", "prune"], cwd=repo, check=True, capture_output=True)
    missing_res = runner.invoke(
        app,
        ["retry", "task-cli-1", "--repo", str(repo), "--stage", "build"],
    )
    assert missing_res.exit_code != 0
    assert "reattach" in (missing_res.output + (missing_res.stderr or "")).lower()

    ok_res = runner.invoke(
        app,
        [
            "retry",
            "task-cli-1",
            "--repo",
            str(repo),
            "--stage",
            "build",
            "--model",
            "builder=agy:fast",
            "--worktree-recovery",
            "reattach",
            "--json",
        ],
    )
    assert ok_res.exit_code == 0, ok_res.output
    retried_payload = json.loads(ok_res.stdout)
    assert retried_payload["status"] == "QUEUED"
    assert retried_payload["current_stage"] == "build"
    assert (wt.worktree_path / "draft.py").is_file()

    # Double retry must fail
    dup_res = runner.invoke(
        app,
        ["retry", "task-cli-1", "--repo", str(repo)],
    )
    assert dup_res.exit_code != 0

    # TelegramNotifier + TelegramBotService recovery flow
    class _FakeTgClient:
        def __init__(self) -> None:
            self.sent: list[dict] = []
            self.callbacks: list[str] = []
            self.updates: list[TelegramUpdate] = []

        def get_updates(self, *, offset=None, timeout_sec=20):
            out = list(self.updates)
            self.updates.clear()
            return out

        def send_message(self, chat_id: int, text: str, *, inline_keyboard=()) -> None:
            self.sent.append({"chat_id": chat_id, "text": text, "keyboard": inline_keyboard})

        def answer_callback_query(self, callback_query_id: str, text=None) -> None:
            self.callbacks.append(text or "")

    tg = _FakeTgClient()
    notifier = TelegramNotifier(tg, [1001])  # type: ignore[arg-type]
    notifier.notify(
        NotificationEvent(
            event_type="task_failed",
            task_id="task-tg-1",
            repo_path=str(repo),
            title="TG failed",
            status=TaskStatus.FAILED,
            stage_id="code_audit",
            total_cost_usd=0.03,
            message="Audit failed",
            created_at="2026-12-15T10:00:00+00:00",
        )
    )
    assert len(tg.sent) == 1
    cb_data = [btn.callback_data for row in tg.sent[0]["keyboard"] for btn in row]
    assert "retry:task-tg-1" in cb_data
    assert "retry_options:task-tg-1" in cb_data
    assert "park:task-tg-1" in cb_data

    # Test Telegram /retry and callback retry_stage
    wt_tg = wt_mgr.create_worktree(repo, "task-tg-1", base_ref=base_sha)
    store.create_task("task-tg-1", str(repo), "TG retry task", initial_stage="code_audit")
    store.transition_task(
        "task-tg-1",
        TaskStatus.RUNNING,
        current_stage="code_audit",
        worktree_path=str(wt_tg.worktree_path),
        branch_name=wt_tg.branch_name,
    )
    store.transition_task(
        "task-tg-1",
        TaskStatus.FAILED,
        current_stage="code_audit",
        error="VERDICT: REQUEST_CHANGES",
    )

    cfg = FactoryConfig(
        db_path=db_path,
        worktree_base_dir=wt_base,
        brain_path=None,
        commands=VerificationCommands(),
        stages=DEFAULT_PIPELINE_STAGES,
        timeouts=TimeoutConfig(),
        risk_policy=RiskPolicyConfig(),
    )
    orch = SddPipelineOrchestrator(
        store=store,
        worktree_manager=wt_mgr,
        runner_registry=RunnerRegistry(),
        checker=SubprocessChecker(),
    )
    bot = TelegramBotService(
        client=tg,  # type: ignore[arg-type]
        store=store,
        orchestrator=orch,
        config_resolver=lambda _p: cfg,
        allowed_chat_ids=[1001],
        repo_aliases={"demo": repo},
        default_repo=repo,
    )
    tg.updates.append(
        TelegramUpdate(
            update_id=1,
            chat_id=1001,
            callback_query_id="cb1",
            callback_data="retry_options:task-tg-1",
        )
    )
    tg.updates.append(
        TelegramUpdate(
            update_id=2,
            chat_id=1001,
            callback_query_id="cb2",
            callback_data="retry_stage:code_audit:task-tg-1",
        )
    )
    summary = bot.poll_once()
    assert summary.callbacks_executed == 2
    assert store.get_task("task-tg-1").status == TaskStatus.QUEUED  # type: ignore[union-attr]
    assert store.get_task("task-tg-1").current_stage == "code_audit"  # type: ignore[union-attr]


def test_orchestrator_missing_worktree_recovery_and_already_merged_pr_idempotency(tmp_path) -> None:
    import shutil
    import subprocess

    from compass_factory.adapters.git_worktree import GitWorktreeManager
    from compass_factory.adapters.sqlite_store import SqliteTaskStore
    from compass_factory.adapters.subprocess_checker import SubprocessChecker
    from compass_factory.core.models import (
        DeliveryConfig,
        FactoryConfig,
        GitSyncConfig,
        PrDeliveryResult,
        RiskPolicyConfig,
        RunRequest,
        RunResult,
        RunStatus,
        TimeoutConfig,
        VerificationCommands,
    )
    from compass_factory.core.orchestrator import SddPipelineOrchestrator
    from compass_factory.core.registry import RunnerRegistry

    repo = tmp_path / "repo"
    base_sha = _init_git_repo_for_orch(repo)
    subprocess.run(
        ["git", "remote", "add", "origin", "https://github.com/org/repo.git"],
        cwd=repo,
        check=True,
    )
    stages = (
        PipelineStageConfig(id="build", kind=StageKind.AGENT, role="builder"),
        PipelineStageConfig(id="risk_gate", kind=StageKind.GATE, read_only=True),
    )
    cfg = FactoryConfig(
        db_path=tmp_path / "factory.db",
        worktree_base_dir=tmp_path / "worktrees",
        brain_path=None,
        commands=VerificationCommands(test_cmd="true", lint_cmd="N/A", e2e_cmd="N/A"),
        roles={"builder": RoleRoutingConfig(runner="fake-b", model="m1")},
        stages=stages,
        timeouts=TimeoutConfig(agent_timeout_sec=30, command_timeout_sec=30),
        risk_policy=RiskPolicyConfig(auto_merge_low_risk=True),
        delivery=DeliveryConfig(enabled=True),
        git_sync=GitSyncConfig(fetch_before_worktree=False, merge_before_push=False),
    )

    class _Builder:
        name = "fake-b"

        def run(self, req: RunRequest) -> RunResult:
            (req.workspace_dir / "work.py").write_text("ok = True\n", encoding="utf-8")
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="built")

    class _IdempotentPrDelivery:
        def __init__(self) -> None:
            self.existing_urls_seen: list[str | None] = []

        def deliver_pr(self, **kwargs) -> PrDeliveryResult:
            self.existing_urls_seen.append(kwargs.get("existing_pr_url"))
            return PrDeliveryResult(
                branch_name=kwargs["branch_name"],
                pr_url=kwargs.get("existing_pr_url") or "https://github.com/org/repo/pull/88",
                draft=False,
                merged=True,
                action="already_merged",
            )

    reg = RunnerRegistry()
    reg.register("fake-b", _Builder())
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    wt_mgr = GitWorktreeManager(cfg.worktree_base_dir)
    pr_del = _IdempotentPrDelivery()
    orch = SddPipelineOrchestrator(
        store=store,
        worktree_manager=wt_mgr,
        runner_registry=reg,
        checker=SubprocessChecker(),
        pr_delivery=pr_del,
    )

    wt = wt_mgr.create_worktree(repo, "task-missing-wt", base_ref=base_sha)
    (wt.worktree_path / "committed_work.py").write_text("v = 1\n", encoding="utf-8")
    wt_mgr.commit_changes(wt.worktree_path, "prior committed work")

    store.create_task(
        "task-missing-wt", str(repo), "Missing WT recovery", initial_stage="risk_gate"
    )
    store.transition_task(
        "task-missing-wt",
        TaskStatus.RUNNING,
        current_stage="risk_gate",
        worktree_path=str(wt.worktree_path),
        branch_name=wt.branch_name,
        pr_url="https://github.com/org/repo/pull/88",
    )
    store.transition_task(
        "task-missing-wt",
        TaskStatus.FAILED,
        current_stage="risk_gate",
        error="PR delivery failed: interrupted after PR creation",
    )

    # Remove worktree directory on disk while branch still exists
    shutil.rmtree(wt.worktree_path)
    subprocess.run(["git", "worktree", "prune"], cwd=repo, check=True, capture_output=True)

    diag = orch.diagnose_retry("task-missing-wt", config=cfg)
    assert diag.can_retry is False
    assert diag.integrity.worktree_exists is False
    assert diag.integrity.branch_exists is True
    assert diag.integrity.recovery_options == ("reattach",)

    with pytest.raises(RetryIntegrityError, match="Worktree ausente"):
        orch.retry_task("task-missing-wt", config=cfg)

    with pytest.raises(RetryIntegrityError, match="reattach"):
        orch.retry_task("task-missing-wt", worktree_recovery="recreate", config=cfg)

    requeued = orch.retry_task(
        "task-missing-wt",
        target_stage=DELIVERY_RETRY_STAGE_ID,
        worktree_recovery="reattach",
        config=cfg,
    )
    assert requeued.status == TaskStatus.QUEUED
    assert (wt.worktree_path / "committed_work.py").is_file()

    done = orch.run_task("task-missing-wt", repo, cfg)
    assert done.status == TaskStatus.COMPLETED
    assert pr_del.existing_urls_seen == ["https://github.com/org/repo/pull/88"]


def test_retry_recreate_persists_worktree_and_seed_receipts_is_idempotent(tmp_path) -> None:
    import importlib.util
    from pathlib import Path

    from compass_factory.adapters.git_worktree import GitWorktreeManager
    from compass_factory.adapters.sqlite_store import SqliteTaskStore
    from compass_factory.adapters.subprocess_checker import SubprocessChecker
    from compass_factory.core.models import (
        BacklogItemStatus,
        FactoryConfig,
        RiskPolicyConfig,
        TimeoutConfig,
        VerificationCommands,
    )
    from compass_factory.core.orchestrator import SddPipelineOrchestrator
    from compass_factory.core.registry import RunnerRegistry

    repo = tmp_path / "repo"
    _init_git_repo_for_orch(repo)
    db_path = tmp_path / "factory.db"

    seed_path = (
        Path(__file__).resolve().parent.parent
        / "web"
        / "tests"
        / "fixtures"
        / "seed_receipts.py"
    )
    spec = importlib.util.spec_from_file_location("seed_receipts", seed_path)
    assert spec is not None and spec.loader is not None
    seed_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(seed_mod)

    # Calling seed twice on the same DB must be idempotent
    seed_mod.seed(db_path, str(repo))
    seed_mod.seed(db_path, str(repo))

    store = SqliteTaskStore(db_path)
    store.initialize()
    wt_mgr = GitWorktreeManager(tmp_path / "worktrees")
    orch = SddPipelineOrchestrator(
        store=store,
        worktree_manager=wt_mgr,
        runner_registry=RunnerRegistry(),
        checker=SubprocessChecker(),
    )
    cfg = FactoryConfig(
        db_path=db_path,
        worktree_base_dir=tmp_path / "worktrees",
        brain_path=None,
        commands=VerificationCommands(test_cmd="true", lint_cmd="N/A", e2e_cmd="N/A"),
        stages=DEFAULT_PIPELINE_STAGES,
        timeouts=TimeoutConfig(agent_timeout_sec=30, command_timeout_sec=30),
        risk_policy=RiskPolicyConfig(auto_merge_low_risk=True),
    )

    recreated = orch.retry_task(
        "task-demo-retry",
        target_stage="build",
        worktree_recovery="recreate",
        config=cfg,
    )
    assert recreated.status == TaskStatus.QUEUED
    assert recreated.worktree_path is not None
    assert Path(recreated.worktree_path).is_dir()
    assert recreated.base_ref is not None

    # Backlog update handles enum and string values consistently
    updated_bl = store.update_backlog_item("bl-demo-retry", status=BacklogItemStatus.QUEUED)
    assert updated_bl.status == BacklogItemStatus.QUEUED
    updated_bl2 = store.update_backlog_item("bl-demo-retry", status="OPEN")  # type: ignore[arg-type]
    assert updated_bl2.status == BacklogItemStatus.OPEN





