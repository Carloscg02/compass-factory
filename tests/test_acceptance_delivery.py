"""Enforced acceptance follows the candidate through Git sync and delivery."""

from dataclasses import replace
from pathlib import Path

import pytest
from test_orchestrator_git_sync import _git, _init_bare_and_clones, _make_config
from test_orchestrator_pr_delivery import FakeAgentRunner, FakePrDelivery

from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.core.models import (
    AcceptanceConfig,
    AcceptanceScenario,
    FactoryConfig,
    PipelineStageConfig,
    RoleRoutingConfig,
    RunRequest,
    RunResult,
    RunStatus,
    StageKind,
    TaskStatus,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.core.registry import RunnerRegistry
from compass_factory.core.verification import deserialize_verification_evidence
from compass_factory.ports.pr_delivery import PrDeliveryError

_POLICY = AcceptanceConfig(
    "enforce",
    (AcceptanceScenario("revision", "Reports the approved revision.", "cat shared.txt", "base"),),
)


def _orchestrator(
    config: FactoryConfig, registry: RunnerRegistry, delivery: FakePrDelivery
) -> tuple[SddPipelineOrchestrator, SqliteTaskStore]:
    store = SqliteTaskStore(config.db_path)
    store.initialize()
    return (
        SddPipelineOrchestrator(
            store,
            GitWorktreeManager(config.worktree_base_dir),
            registry,
            SubprocessChecker(),
            pr_delivery=delivery,
        ),
        store,
    )


def _push_change(contributor: Path, filename: str, content: str) -> None:
    (contributor / filename).write_text(content, encoding="utf-8")
    _git(contributor, "add", filename)
    _git(contributor, "commit", "-m", "Upstream change")
    _git(contributor, "push", "origin", "main")


@pytest.mark.parametrize("break_after_draft", [True, False])
def test_approval_observes_the_synchronized_candidate(
    tmp_path: Path, break_after_draft: bool
) -> None:
    _, repo, contributor = _init_bare_and_clones(tmp_path)
    config = replace(_make_config(tmp_path, with_risk_gate=True), acceptance=_POLICY)
    delivery = FakePrDelivery()

    def build(request: RunRequest, _attempt: int) -> RunResult:
        (request.workspace_dir / "AGENTS.md").write_text("# Policy update\n", encoding="utf-8")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="built")

    registry = RunnerRegistry()
    registry.register("agy", FakeAgentRunner("agy", build))
    orchestrator, store = _orchestrator(config, registry, delivery)

    task = orchestrator.enqueue_task(repo, "Protected change", config)
    awaiting = orchestrator.run_task(task.task_id, repo, config)
    assert awaiting.status == TaskStatus.AWAITING_APPROVAL
    assert [call["draft"] for call in delivery.calls] == [True]
    assert awaiting.worktree_path is not None
    worktree = Path(awaiting.worktree_path)

    before = deserialize_verification_evidence(awaiting.verification_evidence_json)
    assert before is not None and before.acceptance is not None
    assert before.acceptance.status == "pass"
    if break_after_draft:
        _push_change(contributor, "shared.txt", "wrong revision\n")
        with pytest.raises(PrDeliveryError, match=r"Acceptance \(enforce\) · FAIL"):
            orchestrator.approve_task(task.task_id, config=config)
        assert [call["draft"] for call in delivery.calls] == [True]
        assert (worktree / "shared.txt").read_text(encoding="utf-8") == "wrong revision\n"
    else:
        _push_change(contributor, "upstream.txt", "new upstream file\n")
        orchestrator.approve_task(task.task_id, config=config)
        assert [call["draft"] for call in delivery.calls] == [True, False]
        assert delivery.calls[-1]["existing_pr_url"] == delivery.pr_url
        assert (worktree / "upstream.txt").is_file()

    current = store.get_task(task.task_id)
    assert current is not None
    assert current.status == (
        TaskStatus.AWAITING_APPROVAL if break_after_draft else TaskStatus.COMPLETED
    )
    after = deserialize_verification_evidence(current.verification_evidence_json)
    assert after is not None and after.acceptance is not None
    assert after.acceptance.status == ("fail" if break_after_draft else "pass")
    assert after.acceptance.candidate != before.acceptance.candidate
    assert after.evidence_stale and not before.evidence_stale
    assert after.candidate_digest == before.candidate_digest == before.acceptance.candidate


def test_high_risk_draft_is_blocked_by_changes_from_pre_push_sync(tmp_path: Path) -> None:
    _, repo, contributor = _init_bare_and_clones(tmp_path)
    config = replace(_make_config(tmp_path, with_risk_gate=True), acceptance=_POLICY)
    delivery = FakePrDelivery()

    def build(request: RunRequest, _attempt: int) -> RunResult:
        (request.workspace_dir / "AGENTS.md").write_text("# Policy update\n", encoding="utf-8")
        _push_change(contributor, "shared.txt", "wrong revision\n")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="built")

    registry = RunnerRegistry()
    registry.register("agy", FakeAgentRunner("agy", build))
    orchestrator, store = _orchestrator(config, registry, delivery)

    task = orchestrator.enqueue_task(repo, "Protected change", config)
    awaiting = orchestrator.run_task(task.task_id, repo, config)
    assert awaiting.status == TaskStatus.AWAITING_APPROVAL
    assert awaiting.pr_url is None
    assert delivery.calls == []
    receipt_steps = [
        step.status for step in store.list_step_runs(task.task_id) if step.runner == "acceptance"
    ]
    assert receipt_steps == ["pass", "fail"]


def test_consolidation_invalidates_a_passing_receipt_before_delivery(tmp_path: Path) -> None:
    _, repo, _ = _init_bare_and_clones(tmp_path)
    base = _make_config(tmp_path)
    config = replace(
        base,
        acceptance=_POLICY,
        roles={
            **base.roles,
            "consolidator": RoleRoutingConfig(runner="consolidator", model="fast"),
        },
        stages=(
            *base.stages,
            PipelineStageConfig(id="consolidate", kind=StageKind.AGENT, role="consolidator"),
        ),
    )
    delivery = FakePrDelivery()

    def build(request: RunRequest, _attempt: int) -> RunResult:
        (request.workspace_dir / "feature.txt").write_text("feature\n", encoding="utf-8")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="built")

    def consolidate(request: RunRequest, _attempt: int) -> RunResult:
        (request.workspace_dir / "shared.txt").write_text("wrong revision\n", encoding="utf-8")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="consolidated")

    registry = RunnerRegistry()
    registry.register("agy", FakeAgentRunner("agy", build))
    registry.register("consolidator", FakeAgentRunner("consolidator", consolidate))
    orchestrator, store = _orchestrator(config, registry, delivery)

    task = orchestrator.enqueue_task(repo, "Finalize after consolidation", config)
    result = orchestrator.run_task(task.task_id, repo, config)
    assert result.status == TaskStatus.FAILED
    assert delivery.calls == []
    receipt_steps = [
        step.status for step in store.list_step_runs(task.task_id) if step.runner == "acceptance"
    ]
    assert receipt_steps == ["pass", "fail"]
    evidence = deserialize_verification_evidence(result.verification_evidence_json)
    assert evidence is not None and evidence.acceptance is not None
    assert evidence.all_checks_passed
    assert evidence.acceptance.status == "fail"
    assert evidence.evidence_stale
    assert evidence.candidate_digest != evidence.acceptance.candidate


@pytest.mark.parametrize("changed", [True, False])
def test_auto_merge_is_limited_to_the_reviewed_content(tmp_path: Path, changed: bool) -> None:
    _, repo, contributor = _init_bare_and_clones(tmp_path)
    base = _make_config(tmp_path, with_risk_gate=True)
    config = replace(
        base, acceptance=_POLICY, risk_policy=replace(base.risk_policy, auto_merge_low_risk=True)
    )
    delivery = FakePrDelivery()

    def build(request: RunRequest, _attempt: int) -> RunResult:
        (request.workspace_dir / "feature.txt").write_text("feature\n")
        if changed:
            _push_change(contributor, "other.txt", "compatible but unseen\n")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="built")

    registry = RunnerRegistry()
    registry.register("agy", FakeAgentRunner("agy", build))
    orchestrator, _ = _orchestrator(config, registry, delivery)
    task = orchestrator.enqueue_task(repo, "Low risk", config)
    result = orchestrator.run_task(task.task_id, repo, config)
    assert result.status == TaskStatus.COMPLETED, result.error
    assert [call["auto_merge"] for call in delivery.calls] == [not changed]
