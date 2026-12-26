"""TDD integration tests for SddPipelineOrchestrator with real SQLite & Git worktrees."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.core.fsm import DEFAULT_PIPELINE_STAGES
from compass_factory.core.models import (
    FactoryConfig,
    PipelineStageConfig,
    RiskPolicyConfig,
    RoleRoutingConfig,
    RunRequest,
    RunResult,
    RunStatus,
    StageKind,
    TaskStatus,
    TimeoutConfig,
    VerificationCommands,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.core.registry import RunnerRegistry


class FakeAgentRunner:
    """Deterministic fake AgentRunnerPort recording calls and running scripted handlers."""

    def __init__(
        self,
        name: str,
        handler: Callable[[RunRequest, int], RunResult],
    ) -> None:
        self.name = name
        self._handler = handler
        self.calls: list[RunRequest] = []

    def run(self, request: RunRequest) -> RunResult:
        self.calls.append(request)
        return self._handler(request, len(self.calls))


def _init_git_repo(repo_path: Path) -> None:
    """Create a real Git repository with a baseline Python module and test."""
    repo_path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.name", "Test User"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )
    (repo_path / "AGENTS.md").write_text("# Policy\n", encoding="utf-8")
    (repo_path / "app.py").write_text(
        "def add(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8"
    )
    (repo_path / "test_app.py").write_text(
        "from app import add\n\ndef test_add() -> None:\n    assert add(1, 2) == 3\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "Initial commit"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )


def _make_config(
    tmp_path: Path,
    *,
    stages: tuple[PipelineStageConfig, ...] | None = None,
    test_cmd: str = f'"{sys.executable}" -m pytest -q',
    lint_cmd: str = "N/A",
) -> FactoryConfig:
    return FactoryConfig(
        db_path=tmp_path / "factory.db",
        worktree_base_dir=tmp_path / "worktrees",
        brain_path=None,
        commands=VerificationCommands(
            worktree_setup_cmd="N/A",
            test_cmd=test_cmd,
            lint_cmd=lint_cmd,
            e2e_cmd="N/A",
        ),
        roles={
            "spec_writer": RoleRoutingConfig(runner="fake-writer", model="model-a"),
            "builder": RoleRoutingConfig(runner="fake-builder", model="model-a"),
            "auditor": RoleRoutingConfig(runner="fake-auditor", model="model-b"),
        },
        stages=stages if stages is not None else DEFAULT_PIPELINE_STAGES,
        timeouts=TimeoutConfig(agent_timeout_sec=30, command_timeout_sec=30),
        risk_policy=RiskPolicyConfig(
            auto_merge_low_risk=True,
            protected_paths=("AGENTS.md", "pyproject.toml", ".github/"),
            max_diff_lines=400,
        ),
    )


def _make_orchestrator(
    config: FactoryConfig,
    writer: FakeAgentRunner,
    builder: FakeAgentRunner,
    auditor: FakeAgentRunner,
) -> tuple[SddPipelineOrchestrator, SqliteTaskStore]:
    store = SqliteTaskStore(config.db_path)
    store.initialize()
    worktrees = GitWorktreeManager(config.worktree_base_dir)
    registry = RunnerRegistry()
    registry.register("fake-writer", writer)
    registry.register("fake-builder", builder)
    registry.register("fake-auditor", auditor)
    checker = SubprocessChecker()
    return SddPipelineOrchestrator(store, worktrees, registry, checker), store


def _default_stages_with_local_check() -> tuple[PipelineStageConfig, ...]:
    """Use default stages but run test_cmd/lint_cmd without external compass binary."""
    patched: list[PipelineStageConfig] = []
    for stage in DEFAULT_PIPELINE_STAGES:
        if stage.id == "check":
            patched.append(
                PipelineStageConfig(
                    id="check",
                    kind=StageKind.COMMAND,
                    enabled=True,
                    commands=("test_cmd", "lint_cmd"),
                    on_failure_goto="build",
                    max_retries=stage.max_retries,
                )
            )
        else:
            patched.append(stage)
    return tuple(patched)


def test_orchestrator_happy_path_completes_commits_and_accumulates_metrics(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    cfg = _make_config(
        tmp_path,
        stages=_default_stages_with_local_check(),
        test_cmd=f'"{sys.executable}" -c "import app; assert app.add(2, 3) == 5"',
    )

    def handle_writer(req: RunRequest, call_idx: int) -> RunResult:
        if call_idx == 1:
            (req.workspace_dir / "spec_notes.md").write_text("# Spec\n", encoding="utf-8")
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output="Spec created",
                input_tokens=100,
                output_tokens=50,
                cost_usd=0.01,
            )
        (req.workspace_dir / "handoff_notes.md").write_text("# Consolidated\n", encoding="utf-8")
        return RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output="Consolidated",
            input_tokens=80,
            output_tokens=20,
            cost_usd=0.005,
        )

    def handle_builder(req: RunRequest, call_idx: int) -> RunResult:
        (req.workspace_dir / "feature.py").write_text("VALUE = 123\n", encoding="utf-8")
        return RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output="Implemented feature",
            input_tokens=300,
            output_tokens=150,
            cached_tokens=40,
            cost_usd=0.03,
        )

    def handle_auditor(req: RunRequest, call_idx: int) -> RunResult:
        assert req.read_only is True
        return RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output="Looks clean.\nVERDICT: APPROVED",
            input_tokens=120,
            output_tokens=30,
            cost_usd=0.015,
        )

    orch, store = _make_orchestrator(
        cfg,
        FakeAgentRunner("fake-writer", handle_writer),
        FakeAgentRunner("fake-builder", handle_builder),
        FakeAgentRunner("fake-auditor", handle_auditor),
    )

    queued = orch.enqueue_task(repo, "Add feature module", cfg, task_id="happy-01")
    assert queued.status == TaskStatus.QUEUED

    final = orch.run_task("happy-01", repo, cfg)
    assert final.status == TaskStatus.COMPLETED
    assert final.branch_name == "factory/happy-01"
    assert final.total_input_tokens == 600
    assert final.total_output_tokens == 250
    assert final.total_cached_tokens == 40
    assert abs(final.total_cost_usd - 0.06) < 1e-9

    steps = store.list_step_runs("happy-01")
    assert [s.stage_id for s in steps] == [
        "spec",
        "build",
        "check",
        "code_audit",
        "consolidate",
        "risk_gate",
    ]

    # Commit landed on factory/happy-01 without touching main repo
    assert not (repo / "feature.py").exists()
    wt_status = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=Path(final.worktree_path or ""),
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    assert wt_status == ""


def test_orchestrator_self_corrects_on_check_and_audit_request_changes(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    cfg = _make_config(
        tmp_path,
        stages=_default_stages_with_local_check(),
        test_cmd=f'"{sys.executable}" -c "import flag; assert flag.OK"',
    )

    writer = FakeAgentRunner(
        "fake-writer",
        lambda req, idx: RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok"),
    )

    def handle_builder(req: RunRequest, call_idx: int) -> RunResult:
        if call_idx == 1:
            # Fails check on attempt 1
            (req.workspace_dir / "flag.py").write_text("OK = False\n", encoding="utf-8")
        elif call_idx == 2:
            # Receives check failure feedback and fixes flag.py, but missing doc comment for audit
            assert "Command" in req.prompt or "failed" in req.prompt.lower()
            (req.workspace_dir / "flag.py").write_text("OK = True\n", encoding="utf-8")
        else:
            # Receives audit REQUEST_CHANGES feedback and adds comment
            assert "missing docstring" in req.prompt.lower()
            (req.workspace_dir / "flag.py").write_text(
                '"""Flag module."""\nOK = True\n', encoding="utf-8"
            )
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output=f"build #{call_idx}")

    def handle_auditor(req: RunRequest, call_idx: int) -> RunResult:
        if call_idx == 1:
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output="Missing docstring in flag.py.\nVERDICT: REQUEST_CHANGES",
            )
        return RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output="All fixed.\nVERDICT: APPROVED",
        )

    builder = FakeAgentRunner("fake-builder", handle_builder)
    auditor = FakeAgentRunner("fake-auditor", handle_auditor)
    orch, store = _make_orchestrator(cfg, writer, builder, auditor)

    orch.enqueue_task(repo, "Self-correcting task", cfg, task_id="retry-01")
    paused = orch.run_task("retry-01", repo, cfg)
    # A broken check and a rejected audit reject two builds of the same order (Spec 38).
    assert paused.status == TaskStatus.FAILED and len(builder.calls) == 2
    pause = orch.diagnose_retry("retry-01", config=cfg).pause
    orch.retry_task("retry-01", pause_id=pause["id"], config=cfg)
    final = orch.run_task("retry-01", repo, cfg)

    assert final.status == TaskStatus.COMPLETED
    assert len(builder.calls) == 3
    assert len(auditor.calls) == 2
    steps = [s for s in store.list_step_runs("retry-01") if s.role or "checker" in s.runner
             or s.runner == "risk_gate"]
    assert [s.stage_id for s in steps] == [
        "spec",
        "build",
        "check",
        "build",
        "check",
        "code_audit",
        "build",
        "check",
        "code_audit",
        "consolidate",
        "risk_gate",
    ]


def test_orchestrator_escalates_to_spec_and_fails_when_max_retries_exceeded(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    stages = tuple(
        PipelineStageConfig(
            id=s.id,
            kind=s.kind,
            enabled=s.enabled,
            role=s.role,
            skills=s.skills,
            commands=("test_cmd",) if s.id == "check" else s.commands,
            read_only=s.read_only,
            on_failure_goto=s.on_failure_goto,
            on_escalate_goto=s.on_escalate_goto,
            max_retries=1 if s.id == "code_audit" else s.max_retries,
        )
        for s in DEFAULT_PIPELINE_STAGES
    )
    cfg = _make_config(
        tmp_path,
        stages=stages,
        test_cmd=f'"{sys.executable}" -c "print(\'ok\')"',
    )

    writer = FakeAgentRunner(
        "fake-writer",
        lambda req, idx: RunResult(status=RunStatus.SUCCESS, exit_code=0, output=f"spec #{idx}"),
    )
    builder = FakeAgentRunner(
        "fake-builder",
        lambda req, idx: RunResult(status=RunStatus.SUCCESS, exit_code=0, output=f"build #{idx}"),
    )
    # Audit always escalates -> attempt 1 escalates to spec, attempt 2 exceeds max_retries=1
    auditor = FakeAgentRunner(
        "fake-auditor",
        lambda req, idx: RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output="Architecture gap.\nVERDICT: ESCALATE_SPEC",
        ),
    )

    orch, store = _make_orchestrator(cfg, writer, builder, auditor)
    orch.enqueue_task(repo, "Escalate then fail", cfg, task_id="esc-01")
    final = orch.run_task("esc-01", repo, cfg)

    assert final.status == TaskStatus.FAILED
    assert final.current_stage == "code_audit"
    assert len(writer.calls) == 2
    assert "Architecture gap." in writer.calls[1].prompt
    assert len(auditor.calls) == 2
    steps = store.list_step_runs("esc-01")
    assert [s.stage_id for s in steps] == [
        "spec",
        "build",
        "check",
        "code_audit",
        "spec",
        "build",
        "check",
        "code_audit",
        "code_audit",
    ]
    assert steps[-1].runner == "review_breaker"


def test_orchestrator_reverts_read_only_violation_and_forces_failure(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    cfg = _make_config(
        tmp_path,
        stages=_default_stages_with_local_check(),
        test_cmd=f'"{sys.executable}" -c "print(\'ok\')"',
    )

    writer = FakeAgentRunner(
        "fake-writer",
        lambda req, idx: RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok"),
    )
    builder = FakeAgentRunner(
        "fake-builder",
        lambda req, idx: (
            (req.workspace_dir / "app.py").write_text(
                "def add(a: int, b: int) -> int:\n    return a + b + 0\n",
                encoding="utf-8",
            ),
            RunResult(status=RunStatus.SUCCESS, exit_code=0, output="built"),
        )[1],
    )

    def rogue_auditor(req: RunRequest, call_idx: int) -> RunResult:
        if call_idx == 1:
            # Illegally mutates file despite returning APPROVED
            (req.workspace_dir / "illegal.txt").write_text("tamper\n", encoding="utf-8")
            (req.workspace_dir / "app.py").write_text("# tampered\n", encoding="utf-8")
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output="VERDICT: APPROVED",
            )
        return RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output="Clean.\nVERDICT: APPROVED",
        )

    auditor = FakeAgentRunner("fake-auditor", rogue_auditor)
    orch, store = _make_orchestrator(cfg, writer, builder, auditor)

    orch.enqueue_task(repo, "Read-only guard", cfg, task_id="ro-01")
    final = orch.run_task("ro-01", repo, cfg)

    assert final.status == TaskStatus.COMPLETED
    wt = Path(final.worktree_path or "")
    assert not (wt / "illegal.txt").exists()
    assert "return a + b + 0" in (wt / "app.py").read_text(encoding="utf-8")

    audit_steps = [s for s in store.list_step_runs("ro-01") if s.stage_id == "code_audit"]
    assert len(audit_steps) == 2
    assert audit_steps[0].status == "failure"
    assert audit_steps[0].error is not None
    assert "Read-only stage violation" in audit_steps[0].error
    assert audit_steps[1].status == "success"


def test_orchestrator_pauses_on_cooldown_and_resumes_exact_stage(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    cfg = _make_config(
        tmp_path,
        stages=_default_stages_with_local_check(),
        test_cmd=f'"{sys.executable}" -c "print(\'ok\')"',
    )

    writer = FakeAgentRunner(
        "fake-writer",
        lambda req, idx: RunResult(status=RunStatus.SUCCESS, exit_code=0, output="writer ok"),
    )

    def cooldown_then_ok_builder(req: RunRequest, call_idx: int) -> RunResult:
        if call_idx == 1:
            return RunResult(
                status=RunStatus.COOLDOWN,
                exit_code=1,
                output="",
                retry_after_sec=60,
                error="429 Too Many Requests",
            )
        (req.workspace_dir / "resumed.py").write_text("RESUMED = True\n", encoding="utf-8")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="builder ok")

    builder = FakeAgentRunner("fake-builder", cooldown_then_ok_builder)
    auditor = FakeAgentRunner(
        "fake-auditor",
        lambda req, idx: RunResult(
            status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED"
        ),
    )

    orch, store = _make_orchestrator(cfg, writer, builder, auditor)
    orch.enqueue_task(repo, "Cooldown resume", cfg, task_id="cd-01")

    paused = orch.run_task("cd-01", repo, cfg)
    assert paused.status == TaskStatus.PAUSED_COOLDOWN
    assert paused.paused_from_stage == "build"
    assert paused.retry_after is not None
    assert len(writer.calls) == 1  # spec ran once

    # Before retry_after expires, run_next_from_queue must not claim it
    not_yet = orch.run_next_from_queue(
        repo,
        cfg,
        now_iso=(datetime.now(UTC) - timedelta(minutes=5)).isoformat(),
    )
    assert not_yet is None

    # After retry_after expires, run_next_from_queue resumes directly at build (not spec!)
    resumed = orch.run_next_from_queue(
        repo,
        cfg,
        now_iso=(datetime.now(UTC) + timedelta(minutes=5)).isoformat(),
    )
    assert resumed is not None
    assert resumed.status == TaskStatus.COMPLETED
    # spec ran once before cooldown, consolidate ran once after audit -> total 2 writer calls
    assert len(writer.calls) == 2
    assert len(builder.calls) == 2
    step_stages = [s.stage_id for s in store.list_step_runs("cd-01")]
    assert step_stages == [
        "spec",
        "build",
        "build",
        "check",
        "code_audit",
        "consolidate",
        "risk_gate",
    ]


def test_orchestrator_blocks_awaiting_approval_on_high_risk_protected_path(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    cfg = _make_config(
        tmp_path,
        stages=_default_stages_with_local_check(),
        test_cmd=f'"{sys.executable}" -c "print(\'ok\')"',
    )

    writer = FakeAgentRunner(
        "fake-writer",
        lambda req, idx: RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok"),
    )
    builder = FakeAgentRunner(
        "fake-builder",
        lambda req, idx: (
            (req.workspace_dir / "AGENTS.md").write_text("# Altered policy\n", encoding="utf-8"),
            RunResult(status=RunStatus.SUCCESS, exit_code=0, output="touched protected path"),
        )[1],
    )
    auditor = FakeAgentRunner(
        "fake-auditor",
        lambda req, idx: RunResult(
            status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED"
        ),
    )

    orch, _ = _make_orchestrator(cfg, writer, builder, auditor)
    orch.enqueue_task(repo, "Protected path touch", cfg, task_id="risk-01")
    final = orch.run_task("risk-01", repo, cfg)

    assert final.status == TaskStatus.AWAITING_APPROVAL
    assert final.current_stage == "risk_gate"
    assert final.branch_name == "factory/risk-01"
