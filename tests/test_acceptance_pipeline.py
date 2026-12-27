"""Real Git + SQLite + checker. Only the model responses are scripted."""

from __future__ import annotations

import json
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest
from typer.testing import CliRunner

from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.adapters.workflow_loader import FileWorkflowLoader
from compass_factory.cli import app
from compass_factory.core.fsm import InvalidStateTransitionError
from compass_factory.core.models import (
    AcceptanceConfig,
    AcceptanceScenario,
    FactoryConfig,
    RoleRoutingConfig,
    RunRequest,
    RunResult,
    RunStatus,
    StageKind,
    TaskStatus,
    VerificationCommands,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.core.registry import RunnerRegistry


class Team:
    name = "team"

    def __init__(self, *, initial="good", verdict="VERDICT: APPROVED"):
        self.initial = initial
        self.verdict = verdict
        self.builds: list[str] = []
        self.audits: list[str] = []

    def run(self, request: RunRequest) -> RunResult:
        prompt = request.prompt
        output = "SPEC_DECISION: PROCEED"
        if "Role: builder" in prompt or "Role: worker" in prompt:
            self.builds.append(prompt)
            value = self.initial if len(self.builds) == 1 else "good"
            (request.workspace_dir / "release.py").write_text(value)
            output = "OK"
        if "Role: auditor" in prompt or "Role: reviewer" in prompt:
            self.audits.append(prompt)
            output = self.verdict
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output=output)


def pipeline(tmp_path, team, workflow="sdd", mode="enforce", command="cat release.py"):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    for k, v in (("user.name", "Test"), ("user.email", "test@example.org")):
        subprocess.run(["git", "config", k, v], cwd=repo, check=True)
    subprocess.run(["git", "commit", "--allow-empty", "-qm", "base"], cwd=repo, check=True)
    registry = RunnerRegistry()
    registry.register("team", team)
    stages = FileWorkflowLoader().load(workflow).stages
    # The throwaway repo has no installed harness. Preserve the actual workflow graph.
    stages = tuple(
        replace(s, commands=("test_cmd",)) if s.kind == StageKind.COMMAND else s for s in stages
    )
    cfg = FactoryConfig(
        db_path=tmp_path / "store.db",
        worktree_base_dir=tmp_path / "trees",
        brain_path=None,
        commands=VerificationCommands(test_cmd="true"),
        stages=stages,
        workflow=workflow,
        roles={
            r: RoleRoutingConfig("team", "fixture") for r in ("builder", "spec_writer", "auditor")
        },
        acceptance=AcceptanceConfig(
            mode, (AcceptanceScenario("revision", "Serve the candidate revision", command, "good"),)
        ),
    )
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    orch = SddPipelineOrchestrator(
        store, GitWorktreeManager(cfg.worktree_base_dir), registry, SubprocessChecker()
    )
    task = orch.enqueue_task(repo, "Release", cfg)
    result = orch.run_task(task.task_id, repo, cfg)
    return result, store, orch, cfg


@pytest.mark.parametrize("workflow", ["sdd", "odd", "compass-odd"])
def test_wrong_release_is_repaired_before_audit(tmp_path, workflow):
    team = Team(initial="stale")
    result, store, _, _ = pipeline(tmp_path, team, workflow)
    assert result.status == TaskStatus.COMPLETED, result.error
    assert len(team.builds) == 2
    assert "Serve the candidate revision" in team.builds[0]
    assert "Acceptance (enforce) · FAIL" in team.builds[1]
    assert "cat release.py" not in team.builds[1]
    traces = [s for s in store.list_step_runs(result.task_id) if s.runner == "acceptance"]
    assert [s.status for s in traces] == ["fail", "pass", "pass"]
    assert "stale" not in traces[0].summary
    receipt = json.loads(result.verification_evidence_json)
    assert receipt["all_checks_passed"]
    assert receipt["acceptance"]["status"] == "pass"
    assert receipt["acceptance"]["candidate"] == json.loads(traces[1].summary)["candidate"]
    if team.audits:
        assert "Acceptance (enforce) · PASS" in team.audits[0]


def test_shadow_does_not_spend_another_turn_or_prime_auditor(tmp_path):
    team = Team(initial="stale")
    result, _, _, _ = pipeline(tmp_path, team, mode="shadow")
    assert result.status == TaskStatus.COMPLETED, result.error
    assert len(team.builds) == len(team.audits) == 1
    assert "Serve the candidate revision" not in team.audits[0]
    assert json.loads(result.verification_evidence_json)["acceptance"]["status"] == "fail"


@pytest.mark.parametrize(
    ("blocker", "turns"),
    [("", 1), ("BLOCKER: revision missing file", 2), ("BLOCKER: RISK lost data", 2)],
)
def test_disagreement_is_bounded_and_review_is_independent(tmp_path, blocker, turns):
    team = Team(verdict=blocker + "\nfirst-review-detail\nVERDICT: REQUEST_CHANGES")
    result, _, orch, cfg = pipeline(tmp_path, team)
    assert result.status == TaskStatus.AWAITING_APPROVAL, result.error
    assert len(team.builds) == len(team.audits) == turns
    assert all("first-review-detail" not in p for p in team.audits)
    assert "first-review-detail" in result.error
    assert (Path(result.worktree_path) / "release.py").exists()
    with pytest.raises(InvalidStateTransitionError, match="policy"):
        orch.approve_task(result.task_id, config=replace(cfg, acceptance=AcceptanceConfig()))
    approved = orch.approve_task(result.task_id, config=cfg)
    assert not approved.error
    assert approved.status == TaskStatus.QUEUED
    assert approved.current_stage == "consolidate"


def test_unavailable_evaluator_does_not_waste_builder_tokens(tmp_path):
    team = Team()
    result, _, _, _ = pipeline(tmp_path, team, command="exit 127")
    assert result.status == TaskStatus.FAILED
    assert len(team.builds) == 1 and not team.audits
    assert json.loads(result.verification_evidence_json)["acceptance"]["status"] == "error"


def test_cli_separate_candidate_and_control_repeat(tmp_path):
    control = tmp_path / "control"
    control.mkdir()
    (control / "factory.yaml").write_text("""acceptance:
  mode: shadow
  scenarios:
    - {id: rev, criterion: Correct version, command: cat rev, expected_stdout: latest}
""")
    (tmp_path / "factory.yaml").write_text("acceptance: {mode: off}")
    (tmp_path / "rev").write_text("wrong")
    args = ["evals", "--repo", str(control), "--candidate", str(tmp_path), "--json"]
    failed = CliRunner().invoke(app, [*args, "--repeat", "2"])
    assert failed.exit_code == 1, failed.output
    assert [r["status"] for r in json.loads(failed.output)] == ["fail", "fail"]
    (tmp_path / "rev").write_text("latest")
    passed = CliRunner().invoke(app, args)
    assert passed.exit_code == 0 and json.loads(passed.output)["status"] == "pass"


@pytest.mark.parametrize("workflow", ["sdd", "odd"])
@pytest.mark.parametrize(
    "verdict",
    [
        "REQUEST_CHANGES",
        "REJECTED",
        "ambiguous",
        "BLOCKER: RISK data loss\nVERDICT: APPROVED",
    ],
)
def test_review_disputes_never_exhaust_retries(tmp_path, workflow, verdict):
    team = Team(verdict=verdict)
    result, _, _, _ = pipeline(tmp_path, team, workflow)
    assert result.status == TaskStatus.AWAITING_APPROVAL, result.error
    assert len(team.builds) == len(team.audits) == 1
    assert result.error.startswith("Acceptance passed. Independent review needs a human decision.")


def test_shadow_restores_accidental_evaluator_edits(tmp_path):
    team = Team()
    result, _, _, _ = pipeline(
        tmp_path, team, mode="shadow", command="cat release.py; echo bad > release.py"
    )
    assert result.status == TaskStatus.COMPLETED
    assert len(team.builds) == 1
    assert (Path(result.worktree_path) / "release.py").read_text() == "good"
    assert json.loads(result.verification_evidence_json)["acceptance"]["status"] == "error"


def test_report_distinguishes_pipeline_attempts_from_tasks(tmp_path):
    _, _, _, cfg = pipeline(tmp_path, Team(initial="stale"))
    args = ["evals-report", "--db", str(cfg.db_path)]
    report = CliRunner().invoke(app, [*args, "--json", "--repo", str(tmp_path / "repo")])
    assert report.exit_code == 0, report.output
    (suite,) = json.loads(report.output)["suites"]
    assert suite["tasks"] == suite["repaired_tasks"] == 1
    assert suite["first_pass_tasks"] == 0
    assert suite["attempts"] == 3
    assert "0/1 tasks" in CliRunner().invoke(app, args).output
    assert "No recorded" in CliRunner().invoke(app, [*args, "--repo", str(tmp_path)]).output


def test_task_selects_extra_scenarios_at_enqueue_execution_and_approval(tmp_path):
    team = Team(verdict="REQUEST_CHANGES")
    _, _, orch, cfg = pipeline(tmp_path, team)
    augmented = replace(
        cfg,
        acceptance=AcceptanceConfig(
            "enforce",
            (
                *cfg.acceptance.scenarios,
                AcceptanceScenario(
                    "deploy", "The release is present", "test -s release.py", "", True
                ),
            ),
        ),
    )
    repo = tmp_path / "repo"
    with pytest.raises(ValueError, match="Unknown acceptance"):
        orch.enqueue_task(repo, "[eval:typo]", augmented)
    for title, count in (("Quick", 1), ("CI [eval:deploy]", 2)):
        task = orch.enqueue_task(repo, title, augmented)
        result = orch.run_task(task.task_id, repo, augmented)
        assert result.status == TaskStatus.AWAITING_APPROVAL, result.error
        assert len(json.loads(result.verification_evidence_json)["acceptance"]["results"]) == count
        assert orch.approve_task(task.task_id, config=augmented).status == TaskStatus.QUEUED


def test_cli_separates_configuration_errors_from_product_failures(tmp_path):
    (tmp_path / "factory.yaml").write_text("acceptance: {mode: enforce, scenarios: []}")
    result = CliRunner().invoke(app, ["evals", "--repo", str(tmp_path)])
    assert result.exit_code == 2, result.output
