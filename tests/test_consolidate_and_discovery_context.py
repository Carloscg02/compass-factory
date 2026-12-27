"""TDD seam tests for CA-1 (consolidate verification + backlog) and CA-2 (Discovery live truth)."""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path

from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.workflow_loader import FileWorkflowLoader
from compass_factory.core.backlog import BacklogService
from compass_factory.core.fsm import DEFAULT_PIPELINE_STAGES
from compass_factory.core.models import (
    CheckEvidenceItem,
    CommandCheckResult,
    FactoryConfig,
    RiskPolicyConfig,
    RoleRoutingConfig,
    RunRequest,
    RunResult,
    RunStatus,
    StageCheckReport,
    TamperingReport,
    TimeoutConfig,
    VerificationCommands,
    VerificationEvidence,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.core.registry import RunnerRegistry
from compass_factory.core.verification import (
    deserialize_verification_evidence,
    format_consolidate_verification_context,
)


class _StageRunner:
    def __init__(self, name: str, handler: Callable[[RunRequest], RunResult]) -> None:
        self.name = name
        self._handler = handler
        self.requests: list[RunRequest] = []

    def run(self, request: RunRequest) -> RunResult:
        self.requests.append(request)
        return self._handler(request)


class _PassingChecker:
    def run_commands(
        self,
        workspace_dir: Path,
        commands,
        command_config: VerificationCommands,
        timeout_sec: int,
    ) -> StageCheckReport:
        _ = workspace_dir, command_config, timeout_sec
        results = tuple(
            CommandCheckResult(
                command=str(cmd),
                passed=True,
                exit_code=0,
                stdout="ok",
                stderr="",
                duration_sec=0.15,
            )
            for cmd in commands
        )
        return StageCheckReport(passed=True, results=results, failure_summary=None)


def _git(repo_path: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=repo_path,
        check=True,
        capture_output=True,
        text=True,
    )
    return proc.stdout.strip()


def _init_git_repo(repo_path: Path) -> None:
    repo_path.mkdir(parents=True, exist_ok=True)
    _git(repo_path, "init", "-b", "master")
    _git(repo_path, "config", "user.name", "Test User")
    _git(repo_path, "config", "user.email", "test@example.com")
    (repo_path / "docs" / "brain" / "decisions").mkdir(parents=True, exist_ok=True)
    (repo_path / "AGENTS.md").write_text("# Project\n", encoding="utf-8")
    (repo_path / "docs" / "brain" / "index.md").write_text(
        "[Decisions](decisions/index.md)\n", encoding="utf-8"
    )
    (repo_path / "docs" / "brain" / "handoff.md").write_text("# Handoff\n", encoding="utf-8")
    (repo_path / "docs" / "brain" / "architecture.md").write_text(
        "# Architecture\n", encoding="utf-8"
    )
    (repo_path / "docs" / "brain" / "decisions" / "index.md").write_text(
        "# Decisions\n", encoding="utf-8"
    )
    (repo_path / "docs" / "brain" / "backlog.md").write_text(
        (
            "# Backlog — demo\n\n"
            "## Standalone Features\n\n"
            "### [P1] Sincronizar contexto vivo [OPEN]\n"
            "<!-- key: sync-contexto-vivo -->\n"
            "Detalle del backlog.\n"
        ),
        encoding="utf-8",
    )
    (repo_path / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    _git(repo_path, "add", ".")
    _git(repo_path, "commit", "-m", "Initial commit")


def _make_config(tmp_path: Path, *, workflow: str = "sdd") -> FactoryConfig:
    return FactoryConfig(
        db_path=tmp_path / "factory.db",
        worktree_base_dir=tmp_path / "worktrees",
        brain_path=None,
        workflow=workflow,
        commands=VerificationCommands(test_cmd="true", lint_cmd="true", e2e_cmd="N/A"),
        roles={
            "spec_writer": RoleRoutingConfig(runner="writer", model="fast"),
            "builder": RoleRoutingConfig(runner="builder", model="fast"),
            "auditor": RoleRoutingConfig(runner="auditor", model="fast"),
            "discovery": RoleRoutingConfig(runner="writer", model="fast"),
        },
        stages=DEFAULT_PIPELINE_STAGES,
        timeouts=TimeoutConfig(agent_timeout_sec=30, command_timeout_sec=30),
        risk_policy=RiskPolicyConfig(auto_merge_low_risk=True, max_diff_lines=400),
    )


def test_compass_odd_consolidate_instructions_and_formatter_contract() -> None:
    profile = FileWorkflowLoader().load("compass-odd")
    by_id = {stage.id: stage for stage in profile.stages}
    instructions = (by_id["consolidate"].prompt_instructions or "").lower()
    assert "docs/brain/handoff.md" in instructions
    assert "<= 30 lines" in instructions
    assert "pendiente de mergear pr" in instructions or "pending pr merge" in instructions
    assert "docs/brain/backlog.md" in instructions
    assert "[done]" in instructions

    evidence = VerificationEvidence(
        stage_id="verify",
        checks=(
            CheckEvidenceItem(
                command="pytest -q",
                passed=True,
                exit_code=0,
                duration_sec=1.25,
            ),
            CheckEvidenceItem(
                command="compass check",
                passed=True,
                exit_code=0,
                duration_sec=0.40,
            ),
        ),
        tampering=TamperingReport(flagged=False),
        candidate_digest="abc123",
        evidence_stale=False,
    )
    rendered = format_consolidate_verification_context(
        evidence,
        backlog_source_key="sync-contexto-vivo",
        backlog_item_title="Sincronizar contexto vivo",
    )
    assert "Executed Checks (stage: verify)" in rendered
    assert "[PASS] `pytest -q` (exit_code=0" in rendered
    assert "[PASS] `compass check` (exit_code=0" in rendered
    assert "sync-contexto-vivo" in rendered
    assert "[DONE]" in rendered
    assert "docs/brain/backlog.md" in rendered
    assert "pendiente de mergear PR" in rendered
    assert "Skeptic Rule" not in rendered
    assert "Candidate Test Diff & Criteria Contrast" not in rendered
    assert "Criteria Verification Contract" not in rendered


def test_orchestrator_consolidate_receives_verify_evidence_and_existing_backlog_key(
    tmp_path: Path,
) -> None:
    repo_path = tmp_path / "repo"
    _init_git_repo(repo_path)
    cfg = _make_config(tmp_path)
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()

    consolidate_prompts: list[str] = []

    def handle_writer(req: RunRequest) -> RunResult:
        if "Stage: explore" in req.prompt:
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output=(
                    "SPEC_DECISION: PROCEED\n"
                    "## Allowed edit surfaces\n- app.py\n- docs/brain/handoff.md\n"
                ),
            )
        if "Stage: consolidate" in req.prompt:
            consolidate_prompts.append(req.prompt)
            (req.workspace_dir / "docs" / "brain" / "handoff.md").write_text(
                "# Handoff\n- sync-contexto-vivo entregado.\n",
                encoding="utf-8",
            )
            backlog_file = req.workspace_dir / "docs" / "brain" / "backlog.md"
            backlog_file.write_text(
                backlog_file.read_text(encoding="utf-8").replace("[OPEN]", "[DONE]"),
                encoding="utf-8",
            )
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output="Consolidated handoff and marked backlog [DONE].",
            )
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok")

    def handle_builder(req: RunRequest) -> RunResult:
        (req.workspace_dir / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Implemented")

    def handle_auditor(req: RunRequest) -> RunResult:
        _ = req
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED")

    registry = RunnerRegistry()
    registry.register("writer", _StageRunner("writer", handle_writer))
    registry.register("builder", _StageRunner("builder", handle_builder))
    registry.register("auditor", _StageRunner("auditor", handle_auditor))

    orchestrator = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(cfg.worktree_base_dir),
        runner_registry=registry,
        checker=_PassingChecker(),
        workflow_loader=FileWorkflowLoader(),
    )
    backlog_svc = BacklogService(store=store, orchestrator=orchestrator)
    report = backlog_svc.import_from_markdown("demo", repo_path)
    assert report.created == 1
    item = backlog_svc.list_items(repo_alias="demo")[0]
    _, task = backlog_svc.launch_item(item.item_id, config=cfg, workflow_name="compass-odd")

    final_task = orchestrator.run_task(task.task_id, repo_path, cfg)
    assert final_task.task_id == task.task_id
    assert final_task.status.value == "COMPLETED", final_task.error
    assert len(consolidate_prompts) == 1
    prompt = consolidate_prompts[0]
    assert "Executed Checks (stage: verify)" in prompt
    assert "[PASS] `test_cmd` (exit_code=0" in prompt
    assert "[PASS] `compass check` (exit_code=0" in prompt
    assert "sync-contexto-vivo" in prompt
    assert "[DONE]" in prompt
    assert "docs/brain/backlog.md" in prompt
    assert "pendiente de mergear PR" in prompt
    assert "Criteria Verification Contract" not in prompt
    assert "Candidate Test Diff & Criteria Contrast" not in prompt
    assert "Skeptic Rule" not in prompt

    evidence = deserialize_verification_evidence(final_task.verification_evidence_json)
    assert evidence is not None
    assert evidence.evidence_stale is False


def test_orchestrator_consolidate_omits_backlog_sync_for_nonexistent_source_key(
    tmp_path: Path,
) -> None:
    repo_path = tmp_path / "repo"
    _init_git_repo(repo_path)
    cfg = _make_config(tmp_path)
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()

    consolidate_prompts: list[str] = []

    def handle_writer(req: RunRequest) -> RunResult:
        if "Stage: explore" in req.prompt:
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output="SPEC_DECISION: PROCEED\n## Allowed edit surfaces\n- app.py\n",
            )
        if "Stage: consolidate" in req.prompt:
            consolidate_prompts.append(req.prompt)
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok")

    registry = RunnerRegistry()
    registry.register("writer", _StageRunner("writer", handle_writer))
    registry.register(
        "builder",
        _StageRunner(
            "builder",
            lambda req: (
                (req.workspace_dir / "app.py").write_text("VALUE = 3\n", encoding="utf-8"),
                RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok"),
            )[1],
        ),
    )
    registry.register(
        "auditor",
        _StageRunner(
            "auditor",
            lambda _req: RunResult(
                status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED"
            ),
        ),
    )

    orchestrator = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(cfg.worktree_base_dir),
        runner_registry=registry,
        checker=_PassingChecker(),
        workflow_loader=FileWorkflowLoader(),
    )
    task = orchestrator.enqueue_task(
        repo_path=repo_path,
        title="Task without matching key",
        config=cfg,
        context_brief="<!-- key: does-not-exist-in-backlog -->\nJust do the change.",
        workflow_name="compass-odd",
    )
    final_task = orchestrator.run_task(task.task_id, repo_path, cfg)
    assert final_task.task_id == task.task_id
    assert final_task.status.value == "COMPLETED", final_task.error
    assert len(consolidate_prompts) == 1
    assert "does-not-exist-in-backlog" not in consolidate_prompts[0]
    assert "Backlog Sync Rule:" not in consolidate_prompts[0]


def test_git_worktree_list_recent_commits_and_discovery_live_context_seam(
    tmp_path: Path,
) -> None:
    import pytest

    from compass_factory.core.discovery import DiscoveryService
    from compass_factory.core.models import GitSyncConfig
    from compass_factory.ports.worktree_manager import WorktreeError

    bare = tmp_path / "remote.git"
    subprocess.run(
        ["git", "init", "--bare", "-b", "master", str(bare)],
        check=True,
        capture_output=True,
    )
    seed = tmp_path / "seed"
    _init_git_repo(seed)
    _git(seed, "remote", "add", "origin", str(bare))
    _git(seed, "push", "-u", "origin", "master")

    local = tmp_path / "local"
    subprocess.run(["git", "clone", str(bare), str(local)], check=True, capture_output=True)
    _git(local, "config", "user.name", "Local")
    _git(local, "config", "user.email", "local@example.com")

    wt_mgr = GitWorktreeManager(tmp_path / "worktrees")
    log_result = wt_mgr.list_recent_commits(
        local,
        remote="origin",
        default_branch="master",
        limit=5,
    )
    assert log_result.target_ref == "origin/master"
    assert len(log_result.commits) == 1
    assert "Initial commit" in log_result.commits[0]

    with pytest.raises(WorktreeError):
        wt_mgr.list_recent_commits(local, ref="--exec=bad")

    # DiscoveryService injects live commits + tasks + backlog_items prioritizing them over handoff
    (local / "docs" / "brain" / "handoff.md").write_text(
        "# Handoff\n- PR #5 pendiente de mergear.\n",
        encoding="utf-8",
    )
    _git(local, "add", "docs/brain/handoff.md")
    _git(local, "commit", "-m", "feat: PR #5 delivered on master")
    _git(local, "push", "origin", "master")

    cfg = _make_config(tmp_path)
    cfg = FactoryConfig(
        db_path=cfg.db_path,
        worktree_base_dir=cfg.worktree_base_dir,
        brain_path=None,
        workflow="compass-odd",
        commands=cfg.commands,
        roles=cfg.roles,
        stages=cfg.stages,
        timeouts=cfg.timeouts,
        risk_policy=cfg.risk_policy,
        git_sync=GitSyncConfig(remote="origin", default_branch="master"),
    )
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()

    prompts: list[str] = []

    def handle_writer(req: RunRequest) -> RunResult:
        prompts.append(req.prompt)
        return RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output=(
                "Listo.\n---DISCOVERY_BRIEF---\nTitle: Next\nDetails.\n---END_DISCOVERY_BRIEF---"
            ),
        )

    registry = RunnerRegistry()
    registry.register("writer", _StageRunner("writer", handle_writer))
    registry.register("builder", _StageRunner("builder", handle_writer))
    registry.register("auditor", _StageRunner("auditor", handle_writer))

    orchestrator = SddPipelineOrchestrator(
        store=store,
        worktree_manager=wt_mgr,
        runner_registry=registry,
        checker=_PassingChecker(),
        workflow_loader=FileWorkflowLoader(),
    )
    backlog_svc = BacklogService(store=store, orchestrator=orchestrator)
    backlog_svc.import_from_markdown("demo", local)

    t = store.create_task("task-pr5", str(local), "PR #5 task")
    store.transition_task(t.task_id, store.get_task(t.task_id).status.__class__.RUNNING, "verify")
    store.transition_task(
        t.task_id,
        store.get_task(t.task_id).status.__class__.COMPLETED,
        "risk_gate",
        pr_url="https://github.com/org/repo/pull/5",
    )

    discovery = DiscoveryService(
        store=store,
        orchestrator=orchestrator,
        runner_registry=registry,
        worktree_manager=wt_mgr,
    )
    discovery.start_session(
        chat_id=11,
        repo_alias="demo",
        repo_path=local,
        initial_idea="Evaluate next step",
        config=cfg,
    )
    assert len(prompts) == 1
    assert "feat: PR #5 delivered on master" in prompts[0]
    assert "task-pr5" in prompts[0]
    assert "sync-contexto-vivo" in prompts[0]
    assert "handoff.md" in prompts[0]


def test_orchestrator_consolidate_resolves_backlog_key_from_confirmed_discovery_session(
    tmp_path: Path,
) -> None:
    from compass_factory.core.discovery import DiscoveryService

    repo_path = tmp_path / "repo"
    _init_git_repo(repo_path)
    cfg = _make_config(tmp_path)
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()

    consolidate_prompts: list[str] = []

    def handle_writer(req: RunRequest) -> RunResult:
        if "Stage: explore" in req.prompt:
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output=(
                    "SPEC_DECISION: PROCEED\n"
                    "## Allowed edit surfaces\n- app.py\n- docs/brain/handoff.md\n"
                ),
            )
        if "Stage: consolidate" in req.prompt:
            consolidate_prompts.append(req.prompt)
            (req.workspace_dir / "docs" / "brain" / "handoff.md").write_text(
                "# Handoff\n- sync-contexto-vivo entregado.\n",
                encoding="utf-8",
            )
            backlog_file = req.workspace_dir / "docs" / "brain" / "backlog.md"
            backlog_file.write_text(
                backlog_file.read_text(encoding="utf-8").replace("[OPEN]", "[DONE]"),
                encoding="utf-8",
            )
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Consolidated.")
        if "Stage:" not in req.prompt:
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output=(
                    "Plan ready.\n"
                    "---DISCOVERY_BRIEF---\n"
                    "Title: Sync live context\n"
                    "Agreed brief without explicit backlog key tag.\n"
                    "---END_DISCOVERY_BRIEF---"
                ),
            )
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok")

    registry = RunnerRegistry()
    registry.register("writer", _StageRunner("writer", handle_writer))
    registry.register(
        "builder",
        _StageRunner(
            "builder",
            lambda req: (
                (req.workspace_dir / "app.py").write_text("VALUE = 4\n", encoding="utf-8"),
                RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Implemented"),
            )[1],
        ),
    )
    registry.register(
        "auditor",
        _StageRunner(
            "auditor",
            lambda _req: RunResult(
                status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED"
            ),
        ),
    )

    orchestrator = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(cfg.worktree_base_dir),
        runner_registry=registry,
        checker=_PassingChecker(),
        workflow_loader=FileWorkflowLoader(),
    )
    discovery_svc = DiscoveryService(
        store=store,
        orchestrator=orchestrator,
        runner_registry=registry,
    )
    backlog_svc = BacklogService(
        store=store,
        orchestrator=orchestrator,
        discovery_service=discovery_svc,
    )
    backlog_svc.import_from_markdown("demo", repo_path)
    item = backlog_svc.list_items(repo_alias="demo")[0]
    assert item.source_key == "sync-contexto-vivo"

    _, session, _ = backlog_svc.start_discovery_from_item(item.item_id, config=cfg)
    _, task = discovery_svc.confirm_session(
        session_id=session.session_id,
        config=cfg,
        workflow_name="compass-odd",
    )
    assert backlog_svc.get_item(item.item_id).task_id == task.task_id
    assert "sync-contexto-vivo" in (task.context_brief or "")

    final_task = orchestrator.run_task(task.task_id, repo_path, cfg)
    assert final_task.status.value == "COMPLETED", final_task.error
    assert len(consolidate_prompts) == 1
    prompt = consolidate_prompts[0]
    assert "sync-contexto-vivo" in prompt
    assert "Backlog Sync Rule:" in prompt
    assert "docs/brain/backlog.md" in prompt
    assert "[DONE]" in prompt
