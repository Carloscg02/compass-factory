"""Enforced acceptance follows the candidate through Git sync and delivery."""

from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from order_contract_support import confirmed
from test_orchestrator_git_sync import (
    _git,
    _init_bare_and_clones,
    _make_config,
    _NormalizedRemoteWorktreeManager,
)
from test_orchestrator_pr_delivery import FakeAgentRunner, FakePrDelivery

from compass_factory.adapters.config_loader import CascadeConfigLoader
from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.local_artifact_store import LocalArtifactStore
from compass_factory.adapters.local_live_log import JsonlLiveLogSink
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.adapters.web_api import WebAppContext, create_web_app
from compass_factory.adapters.workflow_loader import FileWorkflowLoader
from compass_factory.core.discovery import DiscoveryService
from compass_factory.core.models import (
    AcceptanceConfig,
    AcceptanceScenario,
    ArtifactsConfig,
    FactoryConfig,
    PipelineStageConfig,
    RiskPolicyConfig,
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
            _NormalizedRemoteWorktreeManager(config.worktree_base_dir),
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
    task = orchestrator.enqueue_task(repo, "Low risk", config, **confirmed("Low risk", config))
    result = orchestrator.run_task(task.task_id, repo, config)
    assert result.status == TaskStatus.COMPLETED, result.error
    assert [call["auto_merge"] for call in delivery.calls] == [not changed]


def _run_consolidate_evidence_fixture(
    tmp_path: Path,
    consolidate_fn,
    *,
    setup_repo_fn=None,
    acceptance_mode: str = "shadow",
) -> tuple[
    FactoryConfig,
    SqliteTaskStore,
    GitWorktreeManager,
    RunnerRegistry,
    LocalArtifactStore,
    SddPipelineOrchestrator,
    str,
]:
    _, repo, _ = _init_bare_and_clones(tmp_path)
    if setup_repo_fn is not None:
        setup_repo_fn(repo)
        _git(repo, "add", "-A")
        _git(repo, "commit", "-m", "Add fixture docs/links")
        _git(repo, "push", "origin", "main")
    base = _make_config(tmp_path, with_risk_gate=True)
    artifacts_cfg = ArtifactsConfig(root_dir=tmp_path / "artifacts")
    config = replace(
        base,
        commands=VerificationCommands(
            worktree_setup_cmd="N/A",
            test_cmd="true",
            lint_cmd="true",
            e2e_cmd=(
                'cd "$COMPASS_ARTIFACTS_DIR" && '
                'printf PNG > demo-movil.png && '
                'printf %064d 1 > demo-movil.png.sha256'
            ),
        ),
        acceptance=AcceptanceConfig(acceptance_mode, _POLICY.scenarios),
        artifacts=artifacts_cfg,
        risk_policy=RiskPolicyConfig(auto_merge_low_risk=False, protected_paths=("feature.py",)),
        roles={
            **base.roles,
            "consolidator": RoleRoutingConfig(runner="consolidator", model="fast"),
        },
        stages=(
            PipelineStageConfig(id="build", kind=StageKind.AGENT, role="builder"),
            PipelineStageConfig(
                id="verify", kind=StageKind.COMMAND, commands=("test_cmd", "e2e_cmd")
            ),
            PipelineStageConfig(id="consolidate", kind=StageKind.AGENT, role="consolidator"),
            PipelineStageConfig(id="risk_gate", kind=StageKind.GATE),
        ),
    )
    delivery = FakePrDelivery()
    artifact_store = LocalArtifactStore(artifacts_cfg)

    def build(request: RunRequest, _attempt: int) -> RunResult:
        (request.workspace_dir / "feature.py").write_text("ok = True\n", encoding="utf-8")
        return RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output="[capture:demo-movil] built feature",
        )

    registry = RunnerRegistry()
    registry.register("agy", FakeAgentRunner("agy", build))
    registry.register("consolidator", FakeAgentRunner("consolidator", consolidate_fn))
    store = SqliteTaskStore(config.db_path)
    store.initialize()
    wt_mgr = GitWorktreeManager(config.worktree_base_dir)
    orchestrator = SddPipelineOrchestrator(
        store,
        wt_mgr,
        registry,
        SubprocessChecker(),
        artifact_store=artifact_store,
        pr_delivery=delivery,
    )
    task = orchestrator.enqueue_task(repo, "UI change [capture:demo-movil]", config)
    awaiting = orchestrator.run_task(task.task_id, repo, config)
    assert awaiting.status == TaskStatus.AWAITING_APPROVAL
    assert awaiting.current_stage == "risk_gate"
    return config, store, wt_mgr, registry, artifact_store, orchestrator, awaiting.task_id


def _artifacts_client(
    tmp_path: Path,
    config: FactoryConfig,
    store: SqliteTaskStore,
    wt_mgr: GitWorktreeManager,
    registry: RunnerRegistry,
    artifact_store: LocalArtifactStore,
    orchestrator: SddPipelineOrchestrator,
) -> TestClient:
    app = create_web_app(
        WebAppContext(
            config=config,
            config_loader=CascadeConfigLoader(),
            store=store,
            orchestrator=orchestrator,
            discovery_service=DiscoveryService(
                store=store,
                orchestrator=orchestrator,
                runner_registry=registry,
                worktree_manager=wt_mgr,
            ),
            artifact_store=artifact_store,
            live_log_sink=JsonlLiveLogSink(tmp_path / "logs"),
            workflow_loader=FileWorkflowLoader(),
            worktree_manager=wt_mgr,
            events_path=tmp_path / "events.jsonl",
            insecure_dev=True,
        )
    )
    return TestClient(app)


@pytest.mark.parametrize("acceptance_mode", ["shadow", "enforce"])
def test_consolidation_docs_only_preserves_passing_evidence_and_screenshots(
    tmp_path: Path,
    acceptance_mode: str,
) -> None:
    def consolidate(request: RunRequest, _attempt: int) -> RunResult:
        (request.workspace_dir / "docs/brain").mkdir(parents=True, exist_ok=True)
        (request.workspace_dir / "docs/brain/handoff.md").write_text(
            "# Handoff\n", encoding="utf-8"
        )
        (request.workspace_dir / "odd/tasks").mkdir(parents=True, exist_ok=True)
        (request.workspace_dir / "odd/tasks/task-1.md").write_text(
            "# Tracker\n", encoding="utf-8"
        )
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="consolidated docs")

    config, store, wt_mgr, registry, artifact_store, orchestrator, task_id = (
        _run_consolidate_evidence_fixture(
            tmp_path, consolidate, acceptance_mode=acceptance_mode
        )
    )
    awaiting = store.get_task(task_id)
    assert awaiting is not None
    evidence = deserialize_verification_evidence(awaiting.verification_evidence_json)
    assert evidence is not None
    assert evidence.all_checks_passed is True
    assert evidence.evidence_stale is False
    assert "demo-movil.png" in [a.path for a in evidence.artifacts]
    assert awaiting.worktree_path is not None
    assert evidence.candidate_digest == wt_mgr.candidate_digest(Path(awaiting.worktree_path))

    client = _artifacts_client(
        tmp_path, config, store, wt_mgr, registry, artifact_store, orchestrator
    )
    resp = client.get(f"/api/tasks/{task_id}/artifacts")
    assert resp.status_code == 200
    body = resp.json()
    assert body["evidence_stale"] is False
    assert "demo-movil.png" in [a["path"] for a in body["artifacts"]]
    img_resp = client.get(f"/api/tasks/{task_id}/artifacts/demo-movil.png")
    assert img_resp.status_code == 200
    assert img_resp.content == b"PNG"


@pytest.mark.parametrize(
    "violation",
    [
        "code",
        "non_md_doc",
        "symlink",
        "retargeted_symlink",
        "architecture_md",
        "decision_md",
        "deleted_doc",
        "git_commit",
    ],
)
def test_consolidation_non_doc_or_symlink_edit_still_invalidates_evidence(
    tmp_path: Path,
    violation: str,
) -> None:
    def setup_repo(repo: Path) -> None:
        (repo / "docs/brain").mkdir(parents=True, exist_ok=True)
        (repo / "docs/brain/handoff.md").write_text("# Old handoff\n", encoding="utf-8")
        (repo / "docs/brain/link.md").symlink_to("existing.txt")
        (repo / "existing.txt").write_text("target\n", encoding="utf-8")

    def consolidate(request: RunRequest, _attempt: int) -> RunResult:
        ws = request.workspace_dir
        if violation == "code":
            (ws / "feature.py").write_text("ok = False\n", encoding="utf-8")
        elif violation == "non_md_doc":
            (ws / "docs/brain").mkdir(parents=True, exist_ok=True)
            (ws / "docs/brain/helper.py").write_text("x = 1\n", encoding="utf-8")
        elif violation == "symlink":
            (ws / "docs/brain").mkdir(parents=True, exist_ok=True)
            (ws / "docs/brain/new-link.md").symlink_to(ws / "shared.txt")
        elif violation == "retargeted_symlink":
            (ws / "docs/brain/link.md").unlink()
            (ws / "docs/brain/link.md").symlink_to("shared.txt")
        elif violation == "architecture_md":
            (ws / "docs/brain").mkdir(parents=True, exist_ok=True)
            (ws / "docs/brain/architecture.md").write_text(
                "- **test_cmd**: `true`\n", encoding="utf-8"
            )
        elif violation == "decision_md":
            (ws / "docs/brain/decisions").mkdir(parents=True, exist_ok=True)
            (ws / "docs/brain/decisions/0001-new.md").write_text("# ADR\n", encoding="utf-8")
        elif violation == "deleted_doc":
            (ws / "docs/brain/handoff.md").unlink()
        elif violation == "git_commit":
            (ws / "docs/brain").mkdir(parents=True, exist_ok=True)
            (ws / "docs/brain/handoff.md").write_text("# Committed\n", encoding="utf-8")
            _git(ws, "add", "docs/brain/handoff.md")
            _git(ws, "commit", "-m", "consolidate committed")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="touched files")

    setup_arg = setup_repo if violation in {"retargeted_symlink", "deleted_doc"} else None
    config, store, wt_mgr, registry, artifact_store, orchestrator, task_id = (
        _run_consolidate_evidence_fixture(tmp_path, consolidate, setup_repo_fn=setup_arg)
    )
    awaiting = store.get_task(task_id)
    assert awaiting is not None
    evidence = deserialize_verification_evidence(awaiting.verification_evidence_json)
    assert evidence is not None
    assert evidence.evidence_stale is True
    client = _artifacts_client(
        tmp_path, config, store, wt_mgr, registry, artifact_store, orchestrator
    )
    assert client.get(f"/api/tasks/{task_id}/artifacts/demo-movil.png").status_code == 409


def test_consolidation_without_prior_verify_does_not_fabricate_candidate_digest(
    tmp_path: Path,
) -> None:
    _, repo, _ = _init_bare_and_clones(tmp_path)
    base = _make_config(tmp_path, with_risk_gate=True)
    config = replace(
        base,
        roles={
            "spec_writer": RoleRoutingConfig(runner="spec", model="fast"),
            "consolidator": RoleRoutingConfig(runner="consolidator", model="fast"),
        },
        stages=(
            PipelineStageConfig(id="explore", kind=StageKind.AGENT, role="spec_writer"),
            PipelineStageConfig(id="consolidate", kind=StageKind.AGENT, role="consolidator"),
            PipelineStageConfig(id="risk_gate", kind=StageKind.GATE),
        ),
    )

    def explore(_req: RunRequest, _attempt: int) -> RunResult:
        return RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output=(
                "SPEC_DECISION: PROCEED\n"
                "## Criterios observables\n"
                "- **CA-1 · Uno**: algo pasa (`existing-test`, `tests/test_a.py`, esencial=sí)\n"
            ),
        )

    def consolidate(req: RunRequest, _attempt: int) -> RunResult:
        (req.workspace_dir / "docs/brain").mkdir(parents=True, exist_ok=True)
        (req.workspace_dir / "docs/brain/handoff.md").write_text("# No verify\n", encoding="utf-8")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="docs only")

    registry = RunnerRegistry()
    registry.register("spec", FakeAgentRunner("spec", explore))
    registry.register("consolidator", FakeAgentRunner("consolidator", consolidate))
    orchestrator, store = _orchestrator(config, registry, FakePrDelivery())
    task = orchestrator.enqueue_task(repo, "No verify before consolidate", config)
    done = orchestrator.run_task(task.task_id, repo, config)
    assert done.status == TaskStatus.COMPLETED
    ev = deserialize_verification_evidence(done.verification_evidence_json)
    assert ev is not None
    assert ev.checks == ()
    assert ev.candidate_digest is None
