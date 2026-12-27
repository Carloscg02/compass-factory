from __future__ import annotations

import subprocess
from pathlib import Path

from compass_factory.adapters.config_loader import load_factory_config
from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.adapters.workflow_loader import FileWorkflowLoader
from compass_factory.core.models import (
    FactoryConfig,
    RddReviewTier,
    RiskLevel,
    RiskPolicyConfig,
    RoleRoutingConfig,
    RunRequest,
    RunResult,
    RunStatus,
    StageCheckReport,
    TaskStatus,
    VerificationCommands,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.core.registry import RunnerRegistry
from compass_factory.core.risk_gate import CANONICAL_4R_LENSES, evaluate_rdd_review_plan


class ScriptedRunner:
    def __init__(self, name: str, handler) -> None:
        self.name = name
        self._handler = handler
        self.requests: list[RunRequest] = []

    def run(self, request: RunRequest) -> RunResult:
        self.requests.append(request)
        return self._handler(request)


def _init_git_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
    (repo / "AGENTS.md").write_text("# Rules\n", encoding="utf-8")
    (repo / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)


def _base_config(tmp_path: Path, stages, *, max_diff_lines: int = 200) -> FactoryConfig:
    return FactoryConfig(
        db_path=tmp_path / "factory.db",
        worktree_base_dir=tmp_path / ".worktrees",
        brain_path=None,
        commands=VerificationCommands(
            worktree_setup_cmd="N/A",
            test_cmd="python3 -c 'assert True'",
            lint_cmd="python3 -c 'assert True'",
            e2e_cmd="N/A",
        ),
        roles={
            "spec_writer": RoleRoutingConfig("fake", "spec-model"),
            "builder": RoleRoutingConfig("fake", "build-model"),
            "auditor": RoleRoutingConfig("fake", "audit-model"),
        },
        stages=stages,
        risk_policy=RiskPolicyConfig(max_diff_lines=max_diff_lines),
    )


def test_evaluate_rdd_review_plan_tiers_and_protected_docs() -> None:
    policy = RiskPolicyConfig(
        protected_paths=("AGENTS.md", "pyproject.toml", ".github/"),
        max_diff_lines=50,
    )

    empty_plan = evaluate_rdd_review_plan((), 0, 0, policy)
    assert empty_plan.tier == RddReviewTier.PASSIVE
    assert empty_plan.lenses == ()
    assert empty_plan.skip_reviewer is True

    docs_plan = evaluate_rdd_review_plan(
        ["README.md", "docs/notes.txt", "a.rst", "b.adoc"], 10, 2, policy
    )
    assert docs_plan.tier == RddReviewTier.PASSIVE
    assert docs_plan.lenses == ()
    assert docs_plan.skip_reviewer is True
    assert docs_plan.risk_evaluation.level == RiskLevel.LOW_RISK

    # Protected .md file MUST be HIGH, never PASSIVE
    protected_doc = evaluate_rdd_review_plan(["AGENTS.md"], 1, 0, policy)
    assert protected_doc.tier == RddReviewTier.HIGH
    assert protected_doc.lenses == CANONICAL_4R_LENSES
    assert protected_doc.skip_reviewer is False
    assert protected_doc.risk_evaluation.level == RiskLevel.HIGH_RISK

    medium_plan = evaluate_rdd_review_plan(["src/service.py"], 12, 4, policy)
    assert medium_plan.tier == RddReviewTier.MEDIUM
    assert medium_plan.lenses == ("reliability",)
    assert medium_plan.skip_reviewer is False

    large_plan = evaluate_rdd_review_plan(["src/service.py"], 40, 20, policy)
    assert large_plan.tier == RddReviewTier.HIGH
    assert large_plan.lenses == ("risk", "resilience", "readability", "reliability")
    assert large_plan.skip_reviewer is False


def test_builtin_odd_and_odd_no_rdd_profiles_and_stage_overrides(tmp_path: Path) -> None:
    loader = FileWorkflowLoader()
    listed = [p.name for p in loader.list_workflows()]
    assert listed == ["sdd", "odd"]

    odd = loader.load("odd")
    by_id = {s.id: s for s in odd.stages}
    assert by_id["explore"].read_only is True
    assert by_id["explore"].decision_gate is True
    assert by_id["explore"].audit_verdict is False
    assert by_id["explore"].handoff_output is True
    explore_inst = by_id["explore"].prompt_instructions or ""
    assert "resume test" in explore_inst.lower()
    assert "Small" in explore_inst and "Large" in explore_inst
    assert "## Allowed edit surfaces" in explore_inst

    impl_inst = by_id["implement"].prompt_instructions or ""
    assert "odd/tasks/<task_id>.md" in impl_inst
    assert "## Specs" in impl_inst and "## Tasks" in impl_inst and "## Log" in impl_inst
    assert "## Allowed edit surfaces" in impl_inst
    assert "RED" in impl_inst

    assert by_id["review"].read_only is True
    assert by_id["review"].audit_verdict is True
    assert by_id["review"].risk_tiered_review is True
    assert by_id["review"].max_retries == 1
    assert by_id["review"].refuter_role == "refuter"

    odd_no_rdd = loader.load("odd-no-rdd")
    assert odd_no_rdd.source == "builtin:alias"
    assert [s.id for s in odd_no_rdd.stages if s.enabled] == [
        "explore",
        "implement",
        "verify",
        "consolidate",
        "risk_gate",
    ]

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "factory.yaml").write_text(
        """
workflow: odd
stage_overrides:
  explore:
    handoff_output: false
  review:
    risk_tiered_review: false
""",
        encoding="utf-8",
    )
    cfg = load_factory_config(repo)
    cfg_by_id = {s.id: s for s in cfg.stages}
    assert cfg_by_id["explore"].handoff_output is False
    assert cfg_by_id["review"].risk_tiered_review is False


def test_orchestrator_odd_handoff_continuous_and_after_pause(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()

    handoff_text = (
        "Classification: Small\n"
        "Exploration Map: app.py\n"
        "## Allowed edit surfaces\n"
        "- app.py\n"
        "SPEC_DECISION: PROCEED"
    )
    implement_prompts: list[str] = []

    def handle(req: RunRequest) -> RunResult:
        if "Stage: explore" in req.prompt:
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output=handoff_text)
        if "Stage: implement" in req.prompt:
            implement_prompts.append(req.prompt)
            (req.workspace_dir / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Done")
        if "Stage: review" in req.prompt:
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok")

    registry = RunnerRegistry()
    registry.register("fake", ScriptedRunner("fake", handle))
    wf_loader = FileWorkflowLoader()
    cfg = _base_config(tmp_path, wf_loader.load("sdd").stages)
    orch = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(tmp_path / ".worktrees"),
        runner_registry=registry,
        checker=SubprocessChecker(),
        workflow_loader=wf_loader,
    )

    # Continuous run
    t1 = orch.enqueue_task(repo, "Continuous ODD", cfg, workflow_name="odd")
    done1 = orch.run_task(t1.task_id, repo, cfg)
    assert done1.status == TaskStatus.COMPLETED
    assert len(implement_prompts) == 1
    assert "Explore Stage Handoff" in implement_prompts[0]
    assert "## Allowed edit surfaces" in implement_prompts[0]
    assert "app.py" in implement_prompts[0]

    # Paused after explore -> resume after approve_task still injects Explore Stage Handoff
    t2 = orch.enqueue_task(repo, "Paused ODD", cfg, workflow_name="odd", pause_after_spec=True)
    paused = orch.run_task(t2.task_id, repo, cfg)
    assert paused.status == TaskStatus.AWAITING_APPROVAL
    orch.approve_task(t2.task_id, config=cfg)
    done2 = orch.run_task(t2.task_id, repo, cfg)
    assert done2.status == TaskStatus.COMPLETED
    assert len(implement_prompts) == 2
    assert "Explore Stage Handoff" in implement_prompts[1]
    assert "## Allowed edit surfaces" in implement_prompts[1]


def test_orchestrator_rdd_passive_skips_reviewer_and_medium_high_lenses(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()

    review_prompts: list[str] = []
    mode = {"kind": "passive"}

    def handle(req: RunRequest) -> RunResult:
        if "Stage: explore" in req.prompt:
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="SPEC_DECISION: PROCEED")
        if "Stage: implement" in req.prompt:
            if mode["kind"] == "passive":
                (req.workspace_dir / "README.md").write_text("# Updated\n", encoding="utf-8")
            elif mode["kind"] == "medium":
                (req.workspace_dir / "app.py").write_text("VALUE = 42\n", encoding="utf-8")
            elif mode["kind"] == "high":
                (req.workspace_dir / "AGENTS.md").write_text("# Modified\n", encoding="utf-8")
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Implemented")
        if "Stage: review" in req.prompt:
            review_prompts.append(req.prompt)
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok")

    registry = RunnerRegistry()
    registry.register("fake", ScriptedRunner("fake", handle))
    wf_loader = FileWorkflowLoader()
    cfg = _base_config(tmp_path, wf_loader.load("sdd").stages)
    orch = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(tmp_path / ".worktrees"),
        runner_registry=registry,
        checker=SubprocessChecker(),
        workflow_loader=wf_loader,
    )

    # 1) PASSIVE: README.md only -> review skipped without calling auditor LLM
    t_passive = orch.enqueue_task(repo, "Update docs", cfg, workflow_name="odd")
    done_passive = orch.run_task(t_passive.task_id, repo, cfg)
    assert done_passive.status == TaskStatus.COMPLETED
    assert len(review_prompts) == 0
    passive_steps = [s for s in store.list_step_runs(t_passive.task_id) if s.stage_id == "review"]
    assert len(passive_steps) == 1
    assert passive_steps[0].runner == "rdd_gate"
    assert passive_steps[0].status == "skipped_passive"

    # 2) MEDIUM: app.py -> reliability only
    mode["kind"] = "medium"
    t_med = orch.enqueue_task(repo, "Update app.py", cfg, workflow_name="odd")
    done_med = orch.run_task(t_med.task_id, repo, cfg)
    assert done_med.status == TaskStatus.COMPLETED
    assert len(review_prompts) == 1
    assert "RDD Tier: medium" in review_prompts[0]
    assert "Selected 4R Lenses: reliability" in review_prompts[0]
    assert "risk, resilience" not in review_prompts[0]

    # 3) HIGH: protected AGENTS.md -> all 4R lenses + non-blocking WARNING/SUGGESTION
    mode["kind"] = "high"
    t_high = orch.enqueue_task(repo, "Update AGENTS.md", cfg, workflow_name="odd")
    awaiting_high = orch.run_task(t_high.task_id, repo, cfg)
    # High-risk pauses at risk_gate for human approval
    assert awaiting_high.status == TaskStatus.AWAITING_APPROVAL
    assert len(review_prompts) == 2
    assert "RDD Tier: high" in review_prompts[1]
    assert "Selected 4R Lenses: risk, resilience, readability, reliability" in review_prompts[1]
    assert "WARNING" in review_prompts[1] and "SUGGESTION" in review_prompts[1]


def test_orchestrator_rdd_strict_single_correction_cap_and_odd_no_rdd(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()

    always_reject = {"value": False}
    review_calls = {"count": 0}

    def handle(req: RunRequest) -> RunResult:
        if "Stage: explore" in req.prompt:
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="SPEC_DECISION: PROCEED")
        if "Stage: implement" in req.prompt:
            (req.workspace_dir / "app.py").write_text(
                f"VALUE = {review_calls['count'] + 10}\n", encoding="utf-8"
            )
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Implemented")
        if "Stage: review" in req.prompt:
            review_calls["count"] += 1
            if always_reject["value"] or review_calls["count"] == 1:
                return RunResult(
                    status=RunStatus.SUCCESS,
                    exit_code=0,
                    output="VERDICT: REQUEST_CHANGES\nBLOCKING: Missing edge guard",
                )
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok")

    registry = RunnerRegistry()
    registry.register("fake", ScriptedRunner("fake", handle))
    wf_loader = FileWorkflowLoader()
    cfg = _base_config(tmp_path, wf_loader.load("sdd").stages)
    orch = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(tmp_path / ".worktrees"),
        runner_registry=registry,
        checker=SubprocessChecker(),
        workflow_loader=wf_loader,
    )

    # 1st rejection -> 1 bounded correction -> 2nd review approves
    t_recover = orch.enqueue_task(repo, "Recover on 2nd review", cfg, workflow_name="odd")
    done_recover = orch.run_task(t_recover.task_id, repo, cfg)
    assert done_recover.status == TaskStatus.COMPLETED
    assert review_calls["count"] == 2

    # Persistent rejection -> fails immediately after 2nd review (no 2nd correction)
    always_reject["value"] = True
    review_calls["count"] = 0
    t_fail = orch.enqueue_task(repo, "Fail after 1 correction cap", cfg, workflow_name="odd")
    failed = orch.run_task(t_fail.task_id, repo, cfg)
    assert failed.status == TaskStatus.FAILED
    assert failed.current_stage == "review"
    assert review_calls["count"] == 2
    impl_steps = [s for s in store.list_step_runs(t_fail.task_id) if s.stage_id == "implement"]
    assert len(impl_steps) == 2  # initial implement + 1 bounded correction

    # odd-no-rdd skips review stage completely
    review_calls["count"] = 0
    t_no_rdd = orch.enqueue_task(repo, "Run odd-no-rdd", cfg, workflow_name="odd-no-rdd")
    done_no_rdd = orch.run_task(t_no_rdd.task_id, repo, cfg)
    assert done_no_rdd.status == TaskStatus.COMPLETED
    assert review_calls["count"] == 0
    stages_run = [s.stage_id for s in store.list_step_runs(t_no_rdd.task_id)]
    assert stages_run == ["explore", "implement", "verify", "consolidate", "risk_gate"]
    consolidate_step = next(
        s for s in store.list_step_runs(t_no_rdd.task_id) if s.stage_id == "consolidate"
    )
    assert consolidate_step.status == "skipped_no_brain"


def test_builtin_compass_odd_profile_and_brain_alignment_prompts() -> None:
    loader = FileWorkflowLoader()
    listed = [p.name for p in loader.list_workflows()]
    assert listed == ["sdd", "odd"]

    compass_odd = loader.load("compass-odd")
    assert compass_odd.source == "builtin:alias"
    assert [s.id for s in compass_odd.stages] == [
        "explore",
        "implement",
        "verify",
        "review",
        "consolidate",
        "risk_gate",
    ]
    by_id = {s.id: s for s in compass_odd.stages}
    assert by_id["explore"].handoff_output is True
    assert by_id["verify"].commands == (
        "test_cmd",
        "lint_cmd",
        "extra_checks",
        "e2e_cmd",
        "compass check",
    )
    assert by_id["verify"].require_compass_brain is True
    assert by_id["review"].risk_tiered_review is True
    assert by_id["review"].max_retries == 1
    assert by_id["consolidate"].read_only is False
    assert by_id["consolidate"].require_compass_brain is True
    consolidate_prompt = by_id["consolidate"].prompt_instructions or ""
    assert "docs/brain/handoff.md" in consolidate_prompt
    assert "<= 30 lines" in consolidate_prompt


def test_orchestrator_runs_compass_odd_end_to_end_with_compass_check_and_consolidate(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    brain = repo / "docs" / "brain"
    (brain / "decisions").mkdir(parents=True, exist_ok=True)
    (repo / "AGENTS.md").write_text("# Project\n", encoding="utf-8")
    (brain / "decisions" / "index.md").write_text("# Decisions\n", encoding="utf-8")
    (brain / "index.md").write_text("[ADRs](decisions/index.md)\n", encoding="utf-8")
    (brain / "architecture.md").write_text("# Architecture\n", encoding="utf-8")
    (brain / "handoff.md").write_text("# Handoff\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "add brain"], cwd=repo, check=True, capture_output=True)
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()

    commands_seen: list[tuple[str, ...]] = []

    class SpyChecker:
        def run_commands(
            self,
            workspace_dir: Path,
            commands,
            command_config: VerificationCommands,
            timeout_sec: int,
        ) -> StageCheckReport:
            del workspace_dir, command_config, timeout_sec
            commands_seen.append(tuple(commands))
            return StageCheckReport(passed=True, results=(), failure_summary=None)

    review_prompts: list[str] = []

    def handle(req: RunRequest) -> RunResult:
        if "Stage: explore" in req.prompt:
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output=(
                    "Classification: Small\n"
                    "## Allowed edit surfaces\n- app.py\n"
                    "SPEC_DECISION: PROCEED"
                ),
            )
        if "Stage: implement" in req.prompt:
            (req.workspace_dir / "app.py").write_text("VALUE = 99\n", encoding="utf-8")
            # A committed deletion must not turn off validation of a previously complete brain.
            subprocess.run(
                ["git", "rm", "docs/brain/handoff.md"], cwd=req.workspace_dir, check=True
            )
            subprocess.run(
                ["git", "commit", "-m", "drop handoff"], cwd=req.workspace_dir, check=True
            )
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Implemented")
        if "Stage: review" in req.prompt:
            review_prompts.append(req.prompt)
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Brain consolidated")

    registry = RunnerRegistry()
    registry.register("fake", ScriptedRunner("fake", handle))
    wf_loader = FileWorkflowLoader()
    cfg = _base_config(tmp_path, wf_loader.load("sdd").stages)
    orch = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(tmp_path / ".worktrees"),
        runner_registry=registry,
        checker=SpyChecker(),
        workflow_loader=wf_loader,
    )

    task = orch.enqueue_task(repo, "Run compass-odd", cfg, workflow_name="compass-odd")
    done = orch.run_task(task.task_id, repo, cfg)

    assert done.status == TaskStatus.COMPLETED
    assert [s.stage_id for s in store.list_step_runs(task.task_id)] == [
        "explore",
        "implement",
        "verify",
        "review",
        "consolidate",
        "risk_gate",
    ]
    assert commands_seen == [
        ("test_cmd", "lint_cmd", "extra_checks", "e2e_cmd", "compass check")
    ]
    assert len(review_prompts) == 1
    assert "RDD Tier: medium" in review_prompts[0]

