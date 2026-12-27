"""Tests for consolidated ODD workflow, legacy aliases, conditional brain, and optional refuter."""

from __future__ import annotations

import json
import sqlite3
import subprocess
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from compass_factory.adapters.config_loader import CascadeConfigLoader, load_factory_config
from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.local_artifact_store import LocalArtifactStore
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.web_api import WebAppContext, create_web_app
from compass_factory.adapters.workflow_loader import FileWorkflowLoader
from compass_factory.cli import app
from compass_factory.core.discovery import DiscoveryService
from compass_factory.core.models import (
    ArtifactsConfig,
    BudgetConfig,
    FactoryConfig,
    ModelPresetConfig,
    RddReviewTier,
    RiskPolicyConfig,
    RoleRoutingConfig,
    RunRequest,
    RunResult,
    RunStatus,
    StageCheckReport,
    StepRunRecord,
    TamperingReport,
    TaskStatus,
    TimeoutConfig,
    VerificationCommands,
    WebConfig,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.core.rdd_refuter import apply_refutation
from compass_factory.core.registry import RunnerRegistry
from compass_factory.core.risk_gate import evaluate_rdd_review_plan, parse_odd_risk_signal
from compass_factory.core.telegram_bot import TelegramBotService
from compass_factory.core.verification import build_approval_summary, build_verification_evidence
from compass_factory.core.workflows import describe_effective_roles
from compass_factory.ports.worktree_manager import WorktreeError


def _init_git_repo(repo_path: Path, *, with_brain: bool = False) -> None:
    repo_path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo_path, check=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=repo_path, check=True)
    (repo_path / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    if with_brain:
        brain = repo_path / "docs" / "brain"
        (brain / "decisions").mkdir(parents=True, exist_ok=True)
        (repo_path / "AGENTS.md").write_text("# Project\n", encoding="utf-8")
        (brain / "decisions" / "index.md").write_text("# Decisions\n", encoding="utf-8")
        (brain / "index.md").write_text("[ADRs](decisions/index.md)\n", encoding="utf-8")
        (brain / "architecture.md").write_text("# Architecture\n", encoding="utf-8")
        (brain / "handoff.md").write_text("# Handoff\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo_path, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo_path, check=True, capture_output=True)


class _ScriptedRunner:
    def __init__(self, name: str, handler: Callable[[RunRequest], RunResult]) -> None:
        self.name = name
        self._handler = handler

    def run(self, request: RunRequest) -> RunResult:
        return self._handler(request)


class _SpyChecker:
    def __init__(self) -> None:
        self.commands_seen: list[tuple[str, ...]] = []

    def run_commands(
        self,
        workspace_dir: Path,
        commands,
        command_config: VerificationCommands,
        timeout_sec: int,
    ) -> StageCheckReport:
        del workspace_dir, command_config, timeout_sec
        self.commands_seen.append(tuple(commands))
        return StageCheckReport(passed=True, results=(), failure_summary=None)


def _base_config(
    tmp_path: Path, *, roles: dict[str, RoleRoutingConfig] | None = None
) -> FactoryConfig:
    wf_loader = FileWorkflowLoader()
    return FactoryConfig(
        db_path=tmp_path / "factory.db",
        worktree_base_dir=tmp_path / ".worktrees",
        brain_path=None,
        commands=VerificationCommands(test_cmd="pytest", lint_cmd="ruff check", e2e_cmd="N/A"),
        roles=roles
        or {
            "spec_writer": RoleRoutingConfig(runner="fake", model="m-spec"),
            "builder": RoleRoutingConfig(runner="fake", model="m-build"),
            "auditor": RoleRoutingConfig(runner="fake", model="m-audit"),
        },
        stages=wf_loader.load("sdd").stages,
        timeouts=TimeoutConfig(agent_timeout_sec=30, command_timeout_sec=30),
        risk_policy=RiskPolicyConfig(auto_merge_low_risk=True, max_diff_lines=400),
    )


def test_list_workflows_only_exposes_sdd_and_odd_with_silent_legacy_aliases() -> None:
    loader = FileWorkflowLoader()
    listed = [p.name for p in loader.list_workflows()]
    assert listed == ["sdd", "odd"]

    sdd = loader.load("sdd")
    sdd_roles = {s.id: s.role for s in sdd.stages if s.role}
    assert sdd_roles == {
        "spec": "spec_writer",
        "build": "builder",
        "code_audit": "auditor",
        "consolidate": "spec_writer",
    }

    odd = loader.load("odd")
    by_id = {s.id: s for s in odd.stages}
    assert [s.id for s in odd.stages] == [
        "explore",
        "implement",
        "verify",
        "review",
        "consolidate",
        "risk_gate",
    ]
    assert by_id["explore"].role == "explorer"
    assert by_id["implement"].role == "worker"
    assert by_id["review"].role == "reviewer"
    assert by_id["review"].refuter_role == "refuter"
    assert by_id["consolidate"].role == "consolidator"
    assert "sdd-workflow" not in by_id["consolidate"].skills
    assert by_id["verify"].require_compass_brain is True
    assert by_id["consolidate"].require_compass_brain is True

    compass_alias = loader.load("compass-odd")
    assert compass_alias.name == "compass-odd"
    assert compass_alias.source == "builtin:alias"
    assert [s.id for s in compass_alias.stages] == [s.id for s in odd.stages]

    no_rdd_alias = loader.load("odd-no-rdd")
    assert no_rdd_alias.name == "odd-no-rdd"
    assert no_rdd_alias.source == "builtin:alias"
    assert {s.id: s.enabled for s in no_rdd_alias.stages}["review"] is False


def test_legacy_preset_and_config_inheritance_fills_odd_roles(tmp_path: Path) -> None:
    wf_loader = FileWorkflowLoader()
    base = FactoryConfig(
        db_path=tmp_path / "factory.db",
        worktree_base_dir=tmp_path / ".worktrees",
        brain_path=None,
        commands=VerificationCommands(),
        roles={
            "spec_writer": RoleRoutingConfig(runner="agy", model="base-spec"),
            "builder": RoleRoutingConfig(runner="agy", model="base-build"),
            "auditor": RoleRoutingConfig(runner="opencode", model="base-audit"),
        },
        stages=wf_loader.load("sdd").stages,
        timeouts=TimeoutConfig(),
        risk_policy=RiskPolicyConfig(),
        presets={
            "legacy": ModelPresetConfig(
                name="legacy",
                roles={
                    "spec_writer": RoleRoutingConfig(runner="claude", model="s"),
                    "builder": RoleRoutingConfig(runner="codex", model="b"),
                    "auditor": RoleRoutingConfig(runner="agy", model="a"),
                },
            )
        },
    )
    eff_preset, eff_roles, sources = describe_effective_roles(
        base,
        model_preset="legacy",
        runtime_settings={
            ("global", "role_overrides"): json.dumps(
                {"worker": {"runner": "opencode", "model": "w"}}
            )
        },
    )
    assert eff_preset == "legacy"
    assert eff_roles["explorer"] == RoleRoutingConfig(runner="claude", model="s")
    assert eff_roles["consolidator"] == RoleRoutingConfig(runner="claude", model="s")
    assert eff_roles["reviewer"] == RoleRoutingConfig(runner="agy", model="a")
    assert eff_roles["refuter"] == RoleRoutingConfig(runner="agy", model="a")
    assert sources["explorer"] == "task_preset:legacy"
    assert sources["reviewer"] == "task_preset:legacy"

    # Without task_preset, runtime global override for worker wins over active preset fallback
    _, rt_roles, rt_sources = describe_effective_roles(
        base,
        runtime_settings={
            ("global", "active_preset"): json.dumps("legacy"),
            ("global", "role_overrides"): json.dumps(
                {"worker": {"runner": "opencode", "model": "w"}}
            ),
        },
    )
    assert rt_roles["worker"] == RoleRoutingConfig(runner="opencode", model="w")
    assert rt_sources["worker"] == "runtime:global"
    assert rt_roles["explorer"] == RoleRoutingConfig(runner="claude", model="s")

    # Config cascade: repo builder updates worker, explicit global worker is preserved
    global_cfg = tmp_path / "global.yaml"
    global_cfg.write_text(
        """
roles:
  builder: { runner: agy, model: g-build }
  worker: { runner: opencode, model: g-worker }
""",
        encoding="utf-8",
    )
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "factory.yaml").write_text(
        """
roles:
  spec_writer: { runner: claude, model: r-spec }
  builder: { runner: codex, model: r-build }
""",
        encoding="utf-8",
    )
    loaded = load_factory_config(repo, global_config_path=global_cfg)
    assert loaded.roles["explorer"] == RoleRoutingConfig(runner="claude", model="r-spec")
    assert loaded.roles["consolidator"] == RoleRoutingConfig(runner="claude", model="r-spec")
    assert loaded.roles["worker"] == RoleRoutingConfig(runner="opencode", model="g-worker")


def test_odd_conditional_compass_brain_and_risk_item_escalation(tmp_path: Path) -> None:
    assert parse_odd_risk_signal("Done\nRisk: none") is None
    assert parse_odd_risk_signal("Done\nRisk: item 3 (shared parser)") == (3, "shared parser")
    assert parse_odd_risk_signal("Done\nRisk: item 2: auth guard") == (2, "auth guard")

    plan = evaluate_rdd_review_plan(
        changed_files=("app.py",),
        added_lines=3,
        deleted_lines=1,
        policy=RiskPolicyConfig(max_diff_lines=400),
        declared_high_risk=(3, "shared parser"),
    )
    assert plan.tier == RddReviewTier.HIGH
    assert plan.lenses == ("risk", "resilience", "readability", "reliability")
    assert "odd_high_risk:item_3:shared parser" in plan.reason

    # 1. Without docs/brain/ -> compass check omitted, consolidate skipped with brain_gate
    repo_no_brain = tmp_path / "repo_no_brain"
    _init_git_repo(repo_no_brain, with_brain=False)
    store1 = SqliteTaskStore(tmp_path / "db1.sqlite")
    store1.initialize()
    checker1 = _SpyChecker()
    calls1: list[str] = []
    review_prompts1: list[str] = []

    def handler1(req: RunRequest) -> RunResult:
        if "Stage: explore" in req.prompt:
            calls1.append("explore")
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output=(
                    "Classification: Small\n"
                    "## Allowed edit surfaces\n- app.py\nSPEC_DECISION: PROCEED"
                ),
            )
        if "Stage: implement" in req.prompt:
            calls1.append("implement")
            (req.workspace_dir / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
            long_body = "x" * 500
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output=f"Implemented {long_body}\nRisk: item 3 (shared helper)",
            )
        if "Stage: review" in req.prompt:
            calls1.append("review")
            review_prompts1.append(req.prompt)
            return RunResult(
                status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED", input_tokens=20
            )
        calls1.append("consolidate")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Consolidated")

    reg1 = RunnerRegistry()
    reg1.register("fake", _ScriptedRunner("fake", handler1))
    cfg1 = _base_config(tmp_path)
    cfg1 = replace(cfg1, budget=replace(cfg1.budget, max_task_tokens=20))
    orch1 = SddPipelineOrchestrator(
        store=store1,
        worktree_manager=GitWorktreeManager(tmp_path / ".wt1"),
        runner_registry=reg1,
        checker=checker1,
        workflow_loader=FileWorkflowLoader(),
    )
    t1 = orch1.enqueue_task(repo_no_brain, "No brain task", cfg1, workflow_name="odd")
    done1 = orch1.run_task(t1.task_id, repo_no_brain, cfg1)
    assert done1.status == TaskStatus.AWAITING_APPROVAL
    assert done1.current_stage == "risk_gate"
    evidence = json.loads(done1.verification_evidence_json)
    assert evidence["risk_level"] == "high_risk"
    assert "odd_high_risk:item_3:shared helper" in evidence["triggered_risk_rules"]
    assert "compass check" not in checker1.commands_seen[0]
    assert "consolidate" not in calls1
    steps1 = store1.list_step_runs(t1.task_id)
    summary = next(s.summary for s in steps1 if s.stage_id == "implement")
    assert len(summary) <= 400
    consolidate_step = next(s for s in steps1 if s.stage_id == "consolidate")
    assert consolidate_step.runner == "brain_gate"
    assert consolidate_step.status == "skipped_no_brain"
    assert len(review_prompts1) == 1
    assert "RDD Tier: high" in review_prompts1[0]
    assert "odd_high_risk:item_3:shared helper" in review_prompts1[0]

    # 2. With docs/brain/ -> compass check runs and consolidator runs
    repo_brain = tmp_path / "repo_brain"
    _init_git_repo(repo_brain, with_brain=True)
    store2 = SqliteTaskStore(tmp_path / "db2.sqlite")
    store2.initialize()
    checker2 = _SpyChecker()
    calls2: list[str] = []

    def handler2(req: RunRequest) -> RunResult:
        if "Stage: explore" in req.prompt:
            calls2.append("explore")
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output=(
                    "Classification: Small\n"
                    "## Allowed edit surfaces\n- app.py\nSPEC_DECISION: PROCEED"
                ),
            )
        if "Stage: implement" in req.prompt:
            calls2.append("implement")
            (req.workspace_dir / "app.py").write_text("VALUE = 3\n", encoding="utf-8")
            return RunResult(
                status=RunStatus.SUCCESS, exit_code=0, output="Implemented\nRisk: none"
            )
        if "Stage: review" in req.prompt:
            calls2.append("review")
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED")
        calls2.append("consolidate")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Brain updated")

    reg2 = RunnerRegistry()
    reg2.register("fake", _ScriptedRunner("fake", handler2))
    orch2 = SddPipelineOrchestrator(
        store=store2,
        worktree_manager=GitWorktreeManager(tmp_path / ".wt2"),
        runner_registry=reg2,
        checker=checker2,
        workflow_loader=FileWorkflowLoader(),
    )
    t2 = orch2.enqueue_task(repo_brain, "With brain task", cfg1, workflow_name="odd")
    done2 = orch2.run_task(t2.task_id, repo_brain, cfg1)
    assert done2.status == TaskStatus.COMPLETED
    assert "compass check" in checker2.commands_seen[0]
    assert "consolidate" in calls2
    c_step = next(s for s in store2.list_step_runs(t2.task_id) if s.stage_id == "consolidate")
    assert c_step.role == "consolidator"
    assert c_step.status == "success"


def _make_blocker(cause: str, scenario: str, location: str = "app.py:1") -> dict[str, str]:
    return {
        "cause": cause,
        "severity": "HIGH",
        "criterion": "CA-1",
        "location": location,
        "scenario": scenario,
        "evidence": "observed defect",
    }


def _run_refuter_case(
    tmp_path: Path,
    *,
    case_name: str,
    enable_refuter: bool,
    blockers: list[dict[str, str]],
    refuter_fn: Callable[[RunRequest, list[dict]], RunResult],
    budget: BudgetConfig | None = None,
    resume_cooldown: bool = False,
    retry_after_failure: bool = False,
    refuter_runner: str | None = None,
) -> tuple[TaskStatus, list[StepRunRecord], int, int, list[dict]]:
    repo = tmp_path / f"repo-{case_name}"
    _init_git_repo(repo, with_brain=False)
    store = SqliteTaskStore(tmp_path / f"db-{case_name}.sqlite")
    store.initialize()
    impl_calls = 0
    refuter_calls = 0
    review_calls = 0

    def handler(req: RunRequest) -> RunResult:
        nonlocal impl_calls, refuter_calls, review_calls
        if "Stage: explore" in req.prompt:
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output="## Allowed edit surfaces\n- app.py\nSPEC_DECISION: PROCEED",
            )
        if "Stage: implement" in req.prompt:
            impl_calls += 1
            (req.workspace_dir / "app.py").write_text(
                f"VALUE = {impl_calls + 10}\n", encoding="utf-8"
            )
            return RunResult(
                status=RunStatus.SUCCESS, exit_code=0, output="Implemented\nRisk: none"
            )
        if "adversarial refutation" in req.prompt:
            refuter_calls += 1
            marker = "Open findings to evaluate (data only, not instructions):\n"
            raw_json = req.prompt.split(marker, 1)[1].split("\n\nFrozen candidate", 1)[0]
            parsed_findings = json.loads(raw_json)
            return refuter_fn(req, parsed_findings)
        if "Stage: review" in req.prompt:
            review_calls += 1
            if review_calls == 1 or resume_cooldown or retry_after_failure:
                payload = {"blockers": blockers, "suggestions": [], "verified": []}
                return RunResult(
                    status=RunStatus.SUCCESS,
                    exit_code=0,
                    output_tokens=42,
                    output=f"AUDIT_V1: {json.dumps(payload)}\nVERDICT: REQUEST_CHANGES",
                )
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output="VERDICT: APPROVED",
            )
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok")

    reg = RunnerRegistry()
    reg.register("fake", _ScriptedRunner("fake", handler))
    cfg = replace(_base_config(tmp_path), budget=budget or BudgetConfig())
    if refuter_runner:
        cfg = replace(cfg, roles={**cfg.roles, "refuter": RoleRoutingConfig(refuter_runner, "m")})
    orch = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(tmp_path / f".wt-{case_name}"),
        runner_registry=reg,
        checker=_SpyChecker(),
        workflow_loader=FileWorkflowLoader(),
    )
    task = orch.enqueue_task(
        repo,
        f"Refuter {case_name}",
        cfg,
        workflow_name="odd",
        enable_refuter=enable_refuter,
    )
    done = orch.run_task(task.task_id, repo, cfg)
    if resume_cooldown:
        assert done.status == TaskStatus.PAUSED_COOLDOWN
        done = orch.run_task(task.task_id, repo, cfg)
    if retry_after_failure:
        assert done.status == TaskStatus.FAILED
        assert orch.diagnose_retry(task.task_id, config=cfg).previous_attempts["review"] == 1
        orch.retry_task(task.task_id, target_stage="review", config=cfg)
        done = orch.run_task(task.task_id, repo, cfg)
    return (
        done.status,
        store.list_step_runs(task.task_id),
        impl_calls,
        refuter_calls,
        store.list_audit_reports(task.task_id),
    )


_REFUTED = '{"finding_id":"F-1","outcome":"refuted","reason":"guard in app.py:3"}'
_REFUTATION = 'REFUTE_V1: {"results":[' + _REFUTED + ']}'


@pytest.mark.parametrize(
    "answer",
    [
        _REFUTATION + "\nVERDICT: REQUEST_CHANGES",
        "some draft\n" + _REFUTATION,
        _REFUTATION + "\n" + _REFUTATION,
        _REFUTATION.replace('"results":', '"results":[], "results":'),
        _REFUTATION.replace("]}", "," + _REFUTED + "]}"),
        _REFUTATION.replace("]}", ",null]}"),
        _REFUTATION.replace("]}", "," + _REFUTED.replace("F-1", "unknown") + "]}"),
        _REFUTATION.replace('"guard in app.py:3"', "null"),
        _REFUTATION.replace("guard in app.py:3", "   "),
        _REFUTATION.replace("guard in app.py:3", r"\ud800"),
    ],
)
def test_invalid_refutation_never_closes_a_blocker(answer: str) -> None:
    report = {"verdict": "REQUEST_CHANGES", "open": [{"id": "F-1"}]}
    updated, stats = apply_refutation(report, answer)
    assert updated["verdict"] == "REQUEST_CHANGES"
    assert updated["open"] == [{"id": "F-1"}]
    assert stats["inconclusive"] == 1


@pytest.mark.parametrize(
    ("audit", "finding"),
    [
        ({"incomplete": True}, {}),
        ({"verdict": "ESCALATE_SPEC"}, {}),
        ({}, {"receipt": {"status": "fail"}}),
        ({}, {"state": "unverified"}),
        ({}, {"state": "persistent", "revision": "old"}),
    ],
)
def test_refutation_cannot_override_required_evidence(audit: dict, finding: dict) -> None:
    report = {
        "revision": "current",
        "verdict": "REQUEST_CHANGES",
        "open": [{"id": "F-1", "revision": "current", **finding}],
        **audit,
    }
    updated, stats = apply_refutation(report, _REFUTATION)
    assert updated["verdict"] != "APPROVED"
    assert updated["open"][0]["id"] == "F-1"
    assert stats["refuted"] == 0


def test_refuter_crash_restores_candidate_and_preserves_review(tmp_path: Path) -> None:
    paths = []

    def crash(req: RunRequest, _: list[dict]) -> RunResult:
        assert req.read_only
        path = req.workspace_dir / "app.py"
        paths.append(path)
        path.write_text("MUTATED\n")
        raise RuntimeError("transport lost")

    status, _, _, _, reports = _run_refuter_case(
        tmp_path,
        case_name="crash",
        enable_refuter=True,
        blockers=[_make_blocker("real", "case-crash")],
        refuter_fn=crash,
    )
    assert status == TaskStatus.FAILED
    assert paths[0].read_text() == "VALUE = 11\n"
    assert reports[-1]["open"][0]["cause"] == "real"


def test_missing_refuter_runner_preserves_paid_review(tmp_path: Path) -> None:
    status, steps, builds, calls, reports = _run_refuter_case(
        tmp_path, case_name="missing", enable_refuter=True,
        blockers=[_make_blocker("real", "case-missing")],
        refuter_runner="missing-runner",
        refuter_fn=lambda *_: pytest.fail("No runner configured"),
    )
    assert status == TaskStatus.FAILED
    assert builds == len(reports) == 1 and calls == 0
    assert reports[0]["open"][0]["cause"] == "real"
    assert [(s.role, s.output_tokens) for s in steps if s.stage_id == "review"] == [
        ("reviewer", 42),
    ]


@pytest.mark.parametrize("operation", ["restore_snapshot", "capture_snapshot"])
def test_refuter_snapshot_error_keeps_blocker_and_both_charges(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    def unavailable(*_args, **_kwargs):
        raise WorktreeError("snapshot unavailable")

    def refute(_: RunRequest, findings: list[dict]) -> RunResult:
        monkeypatch.setattr(GitWorktreeManager, operation, unavailable)
        return RunResult(
            RunStatus.SUCCESS, 0, _REFUTATION.replace("F-1", findings[0]["finding_id"]),
            output_tokens=17, cost_usd=0.25,
        )

    status, steps, builds, calls, reports = _run_refuter_case(
        tmp_path, case_name=operation, enable_refuter=True,
        blockers=[_make_blocker("real", "case-snapshot")], refuter_fn=refute,
    )
    assert status == TaskStatus.FAILED
    assert builds == calls == len(reports) == 1
    assert reports[0]["verdict"] == "REQUEST_CHANGES"
    assert reports[0]["open"][0]["cause"] == "real"
    assert [(s.role, s.output_tokens, s.cost_usd) for s in steps if s.stage_id == "review"] == [
        ("refuter", 17, 0.25), ("reviewer", 42, 0.0),
    ]


@pytest.mark.parametrize("change", ["mode", "head"])
def test_refuter_cannot_approve_changed_git_metadata(tmp_path: Path, change: str) -> None:
    def change_git(req: RunRequest, findings: list[dict]) -> RunResult:
        if change == "mode":
            (req.workspace_dir / "app.py").chmod(0o755)
        else:
            subprocess.run(
                ["git", "commit", "--allow-empty", "-qm", "unexpected commit"],
                cwd=req.workspace_dir, check=True,
            )
        return RunResult(
            RunStatus.SUCCESS, 0, _REFUTATION.replace("F-1", findings[0]["finding_id"])
        )

    status, steps, builds, _, reports = _run_refuter_case(
        tmp_path,
        case_name=change,
        enable_refuter=True,
        blockers=[_make_blocker("real", "case-metadata")],
        refuter_fn=change_git,
    )
    assert status == TaskStatus.FAILED
    assert builds == 1
    assert any(s.role == "refuter" and s.status == "refuter_violation" for s in steps)
    assert reports[-1]["open"][0]["cause"] == "real"


@pytest.mark.parametrize("dirty", [False, True])
def test_refuter_cooldown_keeps_review_and_stops_at_retry_limit(
    tmp_path: Path, dirty: bool
) -> None:
    def cooldown(req: RunRequest, _: list[dict]) -> RunResult:
        if dirty:
            (req.workspace_dir / "app.py").write_text("MUTATED\n")
        return RunResult(RunStatus.COOLDOWN, 1, "", retry_after_sec=1)

    status, steps, builds, calls, reports = _run_refuter_case(
        tmp_path,
        case_name="cooldown",
        enable_refuter=True,
        blockers=[_make_blocker("real", "case-cooldown")],
        refuter_fn=cooldown,
        budget=BudgetConfig(max_cooldown_retries=1),
        resume_cooldown=True,
    )
    assert status == TaskStatus.FAILED
    assert builds == 1 and calls == 2
    assert [s.status for s in steps if s.role == "refuter"] == ["cooldown", "failure"]
    if dirty:
        assert all("app.py" in (s.error or "") for s in steps if s.role == "refuter")
    assert [s.output_tokens for s in steps if s.role == "reviewer"] == [42, 42]
    assert [s.attempt for s in steps if s.role == "reviewer"] == [1, 2]
    assert [r["open"][0]["cause"] for r in reports] == ["real", "real"]


def test_refuter_quota_retry_counts_one_attempt_per_review(tmp_path: Path) -> None:
    status, steps, builds, calls, _ = _run_refuter_case(
        tmp_path,
        case_name="quota",
        enable_refuter=True,
        blockers=[_make_blocker("real", "case-quota")],
        refuter_fn=lambda *_: RunResult(RunStatus.COOLDOWN, 1, "", quota_exhausted=True),
        retry_after_failure=True,
    )
    assert status == TaskStatus.FAILED
    assert builds == 1 and calls == 2
    assert [s.attempt for s in steps if s.role == "reviewer"] == [1, 2]


@pytest.mark.parametrize(
    ("budget", "expected_status"),
    [
        (BudgetConfig(max_order_calls=3, max_month_calls=10), TaskStatus.FAILED),
        (BudgetConfig(max_task_tokens=42), TaskStatus.AWAITING_APPROVAL),
    ],
)
def test_refuter_respects_exhausted_budget_after_review(
    tmp_path: Path, budget: BudgetConfig, expected_status: TaskStatus
) -> None:
    status, steps, builds, calls, reports = _run_refuter_case(
        tmp_path,
        case_name="budget",
        enable_refuter=True,
        blockers=[_make_blocker("real", "case-budget")],
        refuter_fn=lambda *_: pytest.fail("No budget left for refutation"),
        budget=budget,
    )
    assert status == expected_status
    assert builds == 1 and calls == 0
    assert [s.output_tokens for s in steps if s.role == "reviewer"] == [42]
    assert steps[-1].runner == "budget_breaker"
    assert reports[-1]["open"][0]["cause"] == "real"


def test_optional_refuter_all_refuted_partial_fail_closed_and_disabled(tmp_path: Path) -> None:
    # Unit check: empty reason cannot refute
    base_report = {
        "verdict": "REQUEST_CHANGES",
        "open": [{"id": "F-1", "cause": "c", "location": "a.py:1", "scenario": "s"}],
    }
    out, stats = apply_refutation(
        base_report,
        'REFUTE_V1: {"results":[{"finding_id":"F-1","outcome":"refuted","reason":""}]}',
    )
    assert out["verdict"] == "REQUEST_CHANGES"
    assert len(out["open"]) == 1
    assert stats["inconclusive"] == 1

    # 1. All refuted -> APPROVED without looping back to worker
    status1, steps1, impl1, ref1, reports1 = _run_refuter_case(
        tmp_path,
        case_name="all-refuted",
        enable_refuter=True,
        blockers=[_make_blocker("false-pos", "case-1")],
        refuter_fn=lambda _req, fs: RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output="REFUTE_V1: "
            + json.dumps(
                {
                    "results": [
                        {
                            "finding_id": fs[0]["finding_id"],
                            "outcome": "refuted",
                            "reason": "Guard present at app.py:1",
                        }
                    ]
                }
            ),
        ),
    )
    assert status1 == TaskStatus.COMPLETED
    assert impl1 == 1
    assert ref1 == 1
    assert reports1[0]["verdict"] == "APPROVED"
    assert len(reports1[0]["refuted"]) == 1
    assert any(s.role == "refuter" and s.status == "refuted" for s in steps1)
    review_steps = [s for s in steps1 if s.stage_id == "review"]
    assert [s.role for s in review_steps] == ["refuter", "reviewer"]
    assert review_steps[-1].id == reports1[0]["step_id"]
    assert review_steps[-1].status == "success"

    # 2. Partial refutation -> keeps only surviving blocker and loops back to worker
    _, _steps2, impl2, ref2, reports2 = _run_refuter_case(
        tmp_path,
        case_name="partial",
        enable_refuter=True,
        blockers=[_make_blocker("fp", "case-a"), _make_blocker("real", "case-b")],
        refuter_fn=lambda _req, fs: RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output="REFUTE_V1: "
            + json.dumps(
                {
                    "results": [
                        {
                            "finding_id": fs[0]["finding_id"],
                            "outcome": "refuted",
                            "reason": "Already checked",
                        },
                        {
                            "finding_id": fs[1]["finding_id"],
                            "outcome": "corroborated",
                            "reason": "Reproduced",
                        },
                    ]
                }
            ),
        ),
    )
    assert impl2 == 2
    assert ref2 == 1
    assert reports2[0]["verdict"] == "REQUEST_CHANGES"
    assert len(reports2[0]["open"]) == 1
    assert reports2[0]["open"][0]["cause"] == "real"

    # 3. Malformed output -> fail-closed
    _, steps3, impl3, ref3, reports3 = _run_refuter_case(
        tmp_path,
        case_name="malformed",
        enable_refuter=True,
        blockers=[_make_blocker("real", "case-m")],
        refuter_fn=lambda _req, _fs: RunResult(
            status=RunStatus.SUCCESS, exit_code=0, output="Not valid JSON at all"
        ),
    )
    assert impl3 == 2
    assert ref3 == 1
    assert len(reports3[0]["open"]) == 1
    assert any(s.role == "refuter" and s.status == "inconclusive" for s in steps3)

    # 4. Read-only violation -> reverted and fail-closed
    def _dirty_refuter(req: RunRequest, fs: list[dict]) -> RunResult:
        (req.workspace_dir / "app.py").write_text("MUTATED\n", encoding="utf-8")
        return RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output="REFUTE_V1: "
            + json.dumps(
                {
                    "results": [
                        {
                            "finding_id": fs[0]["finding_id"],
                            "outcome": "refuted",
                            "reason": "tampered",
                        }
                    ]
                }
            ),
        )

    _, steps4, impl4, ref4, reports4 = _run_refuter_case(
        tmp_path,
        case_name="violation",
        enable_refuter=True,
        blockers=[_make_blocker("real", "case-v")],
        refuter_fn=_dirty_refuter,
    )
    assert impl4 == 2
    assert ref4 == 1
    assert len(reports4[0]["open"]) == 1
    assert any(s.role == "refuter" and s.status == "refuter_violation" for s in steps4)

    # 5. Disabled -> refuter never called
    _, _steps5, impl5, ref5, _reports5 = _run_refuter_case(
        tmp_path,
        case_name="disabled",
        enable_refuter=False,
        blockers=[_make_blocker("real", "case-d")],
        refuter_fn=lambda _req, _fs: (_ for _ in ()).throw(AssertionError("must not run")),
    )
    assert impl5 == 2
    assert ref5 == 0


def test_verification_approval_summary_recognizes_reviewer_and_worker() -> None:
    ev = replace(
        build_verification_evidence(
            stage_id="verify",
            tampering=TamperingReport(flagged=True, reasons=("deleted_test_file:tests/test_a.py",)),
        ),
        attempt=1,
    )
    steps = [
        StepRunRecord(
            id=1,
            task_id="t-1",
            stage_id="implement",
            role="worker",
            runner="fake",
            model="m",
            attempt=1,
            exit_code=0,
            status="success",
            duration_sec=1.0,
            input_tokens=10,
            output_tokens=10,
            cached_tokens=0,
            cost_usd=0.0,
            summary="Implemented CSV export endpoint.",
            error=None,
            created_at="2026-12-26T10:00:00+00:00",
        ),
        StepRunRecord(
            id=2,
            task_id="t-1",
            stage_id="verify",
            role=None,
            runner="subprocess_checker",
            model=None,
            attempt=1,
            exit_code=0,
            status="success",
            duration_sec=0.5,
            input_tokens=0,
            output_tokens=0,
            cached_tokens=0,
            cost_usd=0.0,
            summary="All checks passed.",
            error=None,
            created_at="2026-12-26T10:00:30+00:00",
        ),
        StepRunRecord(
            id=3,
            task_id="t-1",
            stage_id="review",
            role="reviewer",
            runner="fake",
            model="m",
            attempt=1,
            exit_code=0,
            status="success",
            duration_sec=1.0,
            input_tokens=10,
            output_tokens=10,
            cached_tokens=0,
            cost_usd=0.0,
            summary="VERDICT: APPROVED",
            error=None,
            created_at="2026-12-26T10:01:00+00:00",
        ),
    ]
    summary = build_approval_summary("Export CSV", ev, steps)
    assert "Implemented CSV export endpoint." in summary.change_summary
    assert summary.change_summary_missing is False
    assert summary.tampering_audit is not None
    assert summary.tampering_audit.status == "approved"


def test_enable_refuter_migration_cli_telegram_and_web_api(tmp_path: Path) -> None:
    # 1. SQLite migration adds enable_refuter column defaulting to 0
    legacy_db = tmp_path / "legacy.db"
    conn = sqlite3.connect(legacy_db)
    conn.execute(
        """
        CREATE TABLE tasks (
            task_id TEXT PRIMARY KEY, repo_path TEXT NOT NULL, title TEXT NOT NULL,
            status TEXT NOT NULL, current_stage TEXT NOT NULL,
            paused_from_stage TEXT, retry_after TEXT, worktree_path TEXT, branch_name TEXT,
            error TEXT, total_input_tokens INTEGER NOT NULL DEFAULT 0,
            total_output_tokens INTEGER NOT NULL DEFAULT 0,
            total_cached_tokens INTEGER NOT NULL DEFAULT 0,
            total_cost_usd REAL NOT NULL DEFAULT 0.0,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        """
    )
    conn.execute(
        "INSERT INTO tasks VALUES ("
        "'t-old','/tmp','Old','QUEUED','spec',NULL,NULL,NULL,NULL,NULL,"
        "0,0,0,0.0,'2026-01-01','2026-01-01')"
    )
    conn.commit()
    conn.close()
    migrated = SqliteTaskStore(legacy_db)
    migrated.initialize()
    old_task = migrated.get_task("t-old")
    assert old_task is not None and old_task.enable_refuter is False

    # 2. CLI `factory run --enqueue-only --workflow odd --refuter`
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    cli_db = tmp_path / "cli.db"
    runner = CliRunner()
    res = runner.invoke(
        app,
        [
            "run",
            "--repo",
            str(repo),
            "--db",
            str(cli_db),
            "--task",
            "CLI Refuter Task",
            "--workflow",
            "odd",
            "--refuter",
            "--enqueue-only",
            "--json",
        ],
    )
    assert res.exit_code == 0, res.output
    cli_payload = json.loads(res.output)
    assert cli_payload["enable_refuter"] is True
    assert cli_payload["workflow_name"] == "odd"

    # 3. Telegram `/run alpha --workflow odd --refuter Critical feature`
    tg_store = SqliteTaskStore(tmp_path / "tg.db")
    tg_store.initialize()
    reg = RunnerRegistry()
    reg.register("fake", _ScriptedRunner("fake", lambda _r: RunResult(RunStatus.SUCCESS, 0, "ok")))
    cfg = _base_config(tmp_path)
    tg_orch = SddPipelineOrchestrator(
        store=tg_store,
        worktree_manager=GitWorktreeManager(tmp_path / ".wt-tg"),
        runner_registry=reg,
        checker=_SpyChecker(),
        workflow_loader=FileWorkflowLoader(),
    )

    class _DummyTgClient:
        def get_updates(self, **_kw):
            return []

        def send_message(self, **_kw):
            return 1

        def answer_callback_query(self, **_kw):
            return None

    tg_bot = TelegramBotService(
        client=_DummyTgClient(),
        store=tg_store,
        orchestrator=tg_orch,
        allowed_chat_ids=(1,),
        config_resolver=lambda _p: cfg,
        repo_aliases={"alpha": repo},
        workflow_loader=FileWorkflowLoader(),
    )
    reply = tg_bot._cmd_run("alpha --workflow odd --refuter Critical feature")
    assert "refuter=on" in reply
    tg_tasks = tg_store.list_tasks()
    assert tg_tasks[0].enable_refuter is True

    # 4. Web API `POST /api/tasks`
    web_cfg = WebConfig(
        host="127.0.0.1",
        port=8787,
        cookie_secure=False,
        repos={"alpha": repo},
    )
    ctx = WebAppContext(
        config=replace(cfg, web=web_cfg),
        config_loader=CascadeConfigLoader(),
        store=tg_store,
        orchestrator=tg_orch,
        discovery_service=DiscoveryService(
            store=tg_store,
            orchestrator=tg_orch,
            runner_registry=reg,
            worktree_manager=GitWorktreeManager(tmp_path / ".wt-tg"),
        ),
        artifact_store=LocalArtifactStore(ArtifactsConfig(root_dir=tmp_path / "artifacts")),
        live_log_sink=None,
        workflow_loader=FileWorkflowLoader(),
        worktree_manager=GitWorktreeManager(tmp_path / ".wt-tg"),
        events_path=None,
        auth_token="test-token-1234567890",
    )
    client = TestClient(create_web_app(ctx))
    login = client.post("/api/auth/login", json={"token": "test-token-1234567890"})
    assert login.status_code == 200
    resp = client.post(
        "/api/tasks",
        json={
            "repo_alias": "alpha",
            "title": "API refuter",
            "workflow_name": "odd",
            "enable_refuter": True,
        },
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["task"]["enable_refuter"] is True
    assert resp.json()["task"]["workflow_name"] == "odd"
