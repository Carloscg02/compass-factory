"""TDD tests for Spec 31: Quota fail-fast, cooldown retry cap, and CANCELLED recovery."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import patch

import pytest

from compass_factory.adapters.config_loader import CascadeConfigLoader, ConfigLoadError
from compass_factory.adapters.docker_runner import DockerAgentRunner
from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.runner_common import (
    SubprocessOutcome,
    execute_subprocess,
    normalize_subprocess_outcome,
)
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.core.models import (
    BudgetConfig,
    DockerRunnerConfig,
    FactoryConfig,
    PipelineStageConfig,
    RoleRoutingConfig,
    RunRequest,
    RunResult,
    RunStatus,
    StageKind,
    TaskStatus,
    VerificationCommands,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.core.quota import is_hard_quota_exhausted
from compass_factory.core.registry import RunnerRegistry


def _write_stub(script_path: Path, body: str) -> Path:
    script_path.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
    script_path.chmod(0o755)
    return script_path


def _init_git_repo(repo: Path) -> str:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    (repo / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True
    ).stdout.strip()


def _sdd_stages() -> tuple[PipelineStageConfig, ...]:
    return (
        PipelineStageConfig(id="spec", kind=StageKind.AGENT, role="spec_writer", max_retries=2),
        PipelineStageConfig(id="build", kind=StageKind.AGENT, role="builder", max_retries=2),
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


def _make_config(
    tmp_path: Path,
    *,
    max_cooldown_retries: int = 3,
) -> FactoryConfig:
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
        budget=BudgetConfig(max_cooldown_retries=max_cooldown_retries),
    )


class _ScriptedRunner:
    def __init__(self, name: str, handler) -> None:
        self.name = name
        self._handler = handler
        self.requests: list[RunRequest] = []

    def run(self, request: RunRequest) -> RunResult:
        self.requests.append(request)
        return self._handler(request)


def _noop_parser(stdout: str):
    from compass_factory.adapters.runner_common import ParsedCliPayload

    return ParsedCliPayload(stdout.strip(), 0, 0, 0, 0.0, False, None)


def test_is_hard_quota_exhausted_distinguishes_hard_vs_transient() -> None:
    for hard_msg in (
        "Error: quota exceeded for this billing period",
        "Quota exhausted — please upgrade your plan",
        "You hit your usage limit for today",
        "insufficient_quota: You exceeded your current quota",
        "out of quota for model",
        "Your credit balance is too low to access the API",
        "Daily limit reached",
        "Plan limit reached",
    ):
        assert is_hard_quota_exhausted(hard_msg) is True, hard_msg

    for transient_msg in (
        "429 Too Many Requests",
        "429 RESOURCE_EXHAUSTED: try again in 3 minutes",
        "rate limit exceeded, retry after 30s",
        "Normal response mentioning tests passed",
        "Context exceeds max token limit of prompt",
    ):
        assert is_hard_quota_exhausted(transient_msg) is False, transient_msg
    assert is_hard_quota_exhausted("token limit reached") is True


def test_execute_subprocess_aborts_quota_loop_and_json_prose_is_safe(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()

    # 1) Infinite stderr quota loop is aborted well before timeout_sec=30
    stderr_loop = _write_stub(
        tmp_path / "stderr_quota_loop.py",
        """
import sys, time
while True:
    sys.stderr.write("429 Too Many Requests: try again in 10s\\n")
    sys.stderr.flush()
    time.sleep(0.02)
""",
    )
    t0 = time.monotonic()
    outcome = execute_subprocess(
        [str(stderr_loop)],
        cwd=workspace,
        timeout_sec=30,
        abort_on_quota_loop=True,
    )
    elapsed = time.monotonic() - t0
    assert elapsed < 2.0
    assert outcome.aborted_early is True
    assert outcome.timed_out is False

    res = normalize_subprocess_outcome(
        outcome=outcome,
        runner_name="fake",
        binary=str(stderr_loop),
        request=RunRequest(workspace_dir=workspace, prompt="run", timeout_sec=30),
        parser=_noop_parser,
    )
    assert res.status == RunStatus.COOLDOWN
    assert res.quota_exhausted is True
    assert "429" in (res.error or "")

    # 2) Infinite NDJSON explicit error stdout loop (hard quota) is aborted immediately
    ndjson_loop = _write_stub(
        tmp_path / "ndjson_quota_loop.py",
        """
import json, sys, time
while True:
    sys.stdout.write(json.dumps({"type": "error", "error": "quota exhausted"}) + "\\n")
    sys.stdout.flush()
    time.sleep(0.02)
""",
    )
    t1 = time.monotonic()
    outcome_ndjson = execute_subprocess(
        [str(ndjson_loop)],
        cwd=workspace,
        timeout_sec=30,
        abort_on_quota_loop=True,
    )
    assert time.monotonic() - t1 < 2.0
    assert outcome_ndjson.aborted_early is True
    res_ndjson = normalize_subprocess_outcome(
        outcome=outcome_ndjson,
        runner_name="fake",
        binary=str(ndjson_loop),
        request=RunRequest(workspace_dir=workspace, prompt="run", timeout_sec=30),
        parser=_noop_parser,
    )
    assert res_ndjson.status == RunStatus.COOLDOWN
    assert res_ndjson.quota_exhausted is True

    # 3) Normal JSON response citing "quota exhausted" in prose MUST NOT abort
    prose_ok = _write_stub(
        tmp_path / "prose_ok.py",
        """
import json
print(json.dumps({"type": "result", "response": "Fixed quota exhausted handling."}))
""",
    )
    ok_outcome = execute_subprocess(
        [str(prose_ok)],
        cwd=workspace,
        timeout_sec=10,
        abort_on_quota_loop=True,
    )
    assert ok_outcome.aborted_early is False
    ok_res = normalize_subprocess_outcome(
        outcome=ok_outcome,
        runner_name="fake",
        binary=str(prose_ok),
        request=RunRequest(workspace_dir=workspace, prompt="run", timeout_sec=10),
        parser=_noop_parser,
    )
    assert ok_res.status == RunStatus.SUCCESS
    assert json.loads(ok_res.output)["response"] == "Fixed quota exhausted handling."

    # 4) Timed-out subprocess that emitted 429 is normalized to COOLDOWN (not TIMEOUT)
    timed_out_429 = _write_stub(
        tmp_path / "timeout_429.py",
        """
import sys, time
sys.stderr.write("429 Too Many Requests: try again in 2m\\n")
sys.stderr.flush()
time.sleep(5)
""",
    )
    to_outcome = execute_subprocess(
        [str(timed_out_429)],
        cwd=workspace,
        timeout_sec=1,
        abort_on_quota_loop=False,
    )
    assert to_outcome.timed_out is True
    to_res = normalize_subprocess_outcome(
        outcome=to_outcome,
        runner_name="fake",
        binary=str(timed_out_429),
        request=RunRequest(workspace_dir=workspace, prompt="run", timeout_sec=1),
        parser=_noop_parser,
    )
    assert to_res.status == RunStatus.COOLDOWN
    assert to_res.retry_after_sec == 120

    # 5) Valid JSON stdout mentioning hard quota + transient 429 stderr MUST stay non-hard cooldown
    json_prose_429 = SubprocessOutcome(
        exit_code=1,
        stdout=json.dumps({"type": "result", "response": "Fixed quota exhausted handling."}),
        stderr="429 Too Many Requests: retry after 60s\n",
        duration_sec=0.3,
        timed_out=False,
        not_found=False,
        error=None,
    )
    jp_res = normalize_subprocess_outcome(
        outcome=json_prose_429,
        runner_name="fake",
        binary="fake",
        request=RunRequest(workspace_dir=workspace, prompt="run", timeout_sec=10),
        parser=_noop_parser,
    )
    assert jp_res.status == RunStatus.COOLDOWN
    assert jp_res.quota_exhausted is False

    # 6) Pretty-printed multi-line JSON & JSON array on stdout mentioning quota MUST NOT abort
    multiline_json = _write_stub(
        tmp_path / "multiline_json.py",
        """
import json
print(json.dumps([
    {"type": "progress", "text": "checking"},
    {"type": "result", "response": "Handled quota exhausted and usage limit cases."}
], indent=2))
""",
    )
    ml_outcome = execute_subprocess(
        [str(multiline_json)],
        cwd=workspace,
        timeout_sec=10,
        abort_on_quota_loop=True,
    )
    assert ml_outcome.aborted_early is False
    ml_res = normalize_subprocess_outcome(
        outcome=ml_outcome,
        runner_name="fake",
        binary=str(multiline_json),
        request=RunRequest(workspace_dir=workspace, prompt="run", timeout_sec=10),
        parser=_noop_parser,
    )
    assert ml_res.status == RunStatus.SUCCESS

    # 7) Scattered non-consecutive 429 lines in stderr MUST NOT trigger loop abort
    scattered_429 = _write_stub(
        tmp_path / "scattered_429.py",
        """
import sys
for i in range(4):
    sys.stderr.write("429 Too Many Requests\\n")
    sys.stderr.write(f"Progress step {i} completed\\n")
    sys.stderr.flush()
sys.stdout.write("ok\\n")
""",
    )
    sc_outcome = execute_subprocess(
        [str(scattered_429)],
        cwd=workspace,
        timeout_sec=10,
        abort_on_quota_loop=True,
    )
    assert sc_outcome.aborted_early is False
    assert sc_outcome.exit_code == 0


_READ_NOTES = json.dumps(
    {
        "type": "tool_use",
        "part": {"tool": "bash", "state": {"output": "Notes: usage limit, HTTP 429, retry in 5m"}},
    }
)
_RATE_ERROR = json.dumps({"type": "error", "error": {"message": "429 rate limit, retry in 45s"}})


def _finished(stdout: str, *, timed_out: bool, stderr: str = "") -> RunResult:
    return normalize_subprocess_outcome(
        outcome=SubprocessOutcome(
            exit_code=-1 if timed_out else 1,
            stdout=stdout,
            stderr=stderr,
            duration_sec=1.0,
            timed_out=timed_out,
            not_found=False,
            error="Command timed out after 1800s" if timed_out else None,
        ),
        runner_name="fake",
        binary="fake",
        request=RunRequest(workspace_dir=Path("."), prompt="run", timeout_sec=1800),
        parser=_noop_parser,
    )


@pytest.mark.parametrize(
    "stdout",
    [
        _READ_NOTES,
        f"{_READ_NOTES}\n{_READ_NOTES}\n",
        f"{_READ_NOTES}\n{_READ_NOTES[:-20]}",  # The cut leaves the last event halfway.
        _READ_NOTES[:-20],
        f"starting agent\n{_READ_NOTES}\n",
        f"{_READ_NOTES}\n{_READ_NOTES.replace('Notes: ', 'Notes:' + chr(0x2028))}\n",
        json.dumps([json.loads(_READ_NOTES)], indent=2),
        json.dumps(json.loads(_READ_NOTES), indent=2)[:-4],
    ],
)
def test_what_the_agent_read_about_limits_is_not_a_limit(stdout: str) -> None:
    cut = _finished(stdout, timed_out=True)
    assert cut.status == RunStatus.TIMEOUT
    assert cut.retry_after_sec is None and cut.quota_exhausted is False
    assert cut.error == "Command timed out after 1800s"
    assert _finished(stdout, timed_out=False).status == RunStatus.ERROR


@pytest.mark.parametrize("timed_out", [True, False])
@pytest.mark.parametrize(
    ("stdout", "stderr", "wait"),
    [
        (f"{_READ_NOTES}\n{_RATE_ERROR}\n", "", 45),
        (f"starting agent\n{_READ_NOTES}\n{_RATE_ERROR}\n", "", 45),
        (_READ_NOTES, "429 Too Many Requests: retry in 45s", 45),
        (f"{_READ_NOTES}\nError: 429 Too Many Requests, retry in 45s\n", "", 45),
        (f"{_READ_NOTES}\n{_RATE_ERROR.replace(', retry', chr(0x2028) + 'retry')}\n", "", 45),
        ("[error] 429 Too Many Requests, retry in 45s", "", 45),
    ],
)
def test_what_the_provider_reports_is_still_a_limit(
    stdout: str, stderr: str, wait: int, timed_out: bool
) -> None:
    result = _finished(stdout, timed_out=timed_out, stderr=stderr)
    assert result.status == RunStatus.COOLDOWN
    assert result.retry_after_sec == wait and result.quota_exhausted is False
    # The orchestrator reads this reason again to tell a brief limit from an exhausted quota.
    assert "429" in (result.error or "") and "Notes" not in (result.error or "")


def test_docker_runner_cleans_up_container_on_early_quota_abort(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()

    class _Inner:
        name = "codex"
        default_cooldown_sec = 900

        def build_command(self, request: RunRequest) -> list[str]:
            return ["codex", "exec", request.prompt]

        def parse_stdout(self, stdout: str):
            return _noop_parser(stdout)

        def run(self, request: RunRequest) -> RunResult:
            raise AssertionError("not called directly")

    runner = DockerAgentRunner(
        inner=_Inner(),
        config=DockerRunnerConfig(enabled=True, image="demo:latest"),
        docker_binary="docker",
    )
    calls: list[list[str]] = []

    def fake_exec(cmd, cwd, timeout_sec, env_overrides=None, on_output_line=None, **kwargs):
        _ = (cwd, timeout_sec, env_overrides, on_output_line)
        calls.append(list(cmd))
        if cmd[:2] == ["docker", "run"]:
            assert kwargs.get("abort_on_quota_loop") is True
            return SubprocessOutcome(
                exit_code=-9,
                stdout="",
                stderr="quota exhausted for current plan\n",
                duration_sec=0.2,
                timed_out=False,
                not_found=False,
                error="Aborted early: quota/rate-limit loop detected",
                aborted_early=True,
            )
        return SubprocessOutcome(
            exit_code=0,
            stdout="",
            stderr="",
            duration_sec=0.1,
            timed_out=False,
            not_found=False,
            error=None,
        )

    with patch("compass_factory.adapters.docker_runner.execute_subprocess", side_effect=fake_exec):
        res = runner.run(RunRequest(workspace_dir=workspace, prompt="hello", timeout_sec=60))

    assert res.status == RunStatus.COOLDOWN
    assert res.quota_exhausted is True
    assert len(calls) == 2
    assert calls[1][:3] == ["docker", "rm", "-f"]


def test_budget_max_cooldown_retries_config_cascade(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    assert CascadeConfigLoader().load(repo).budget.max_cooldown_retries == 3

    global_cfg = tmp_path / "global.yaml"
    global_cfg.write_text("budget:\n  max_cooldown_retries: 5\n", encoding="utf-8")
    assert (
        CascadeConfigLoader().load(repo, global_config_path=global_cfg).budget.max_cooldown_retries
        == 5
    )

    (repo / "factory.yaml").write_text("budget:\n  max_cooldown_retries: 1\n", encoding="utf-8")
    assert (
        CascadeConfigLoader().load(repo, global_config_path=global_cfg).budget.max_cooldown_retries
        == 1
    )

    (repo / "factory.yaml").write_text("budget:\n  max_cooldown_retries: -1\n", encoding="utf-8")
    with pytest.raises(ConfigLoadError):
        CascadeConfigLoader().load(repo)

    (repo / "factory.yaml").write_text("budget:\n  max_cooldown_retries: true\n", encoding="utf-8")
    with pytest.raises(ConfigLoadError):
        CascadeConfigLoader().load(repo)


def test_orchestrator_hard_quota_fails_fast_and_transient_cooldown_respects_cap(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()
    wm = GitWorktreeManager(tmp_path / ".worktrees")

    # 1) Hard quota exhaustion -> immediately FAILED (recoverable, no PAUSED_COOLDOWN)
    def handle_hard_quota(req: RunRequest) -> RunResult:
        if "Stage: spec" in req.prompt:
            return RunResult(
                status=RunStatus.COOLDOWN,
                exit_code=1,
                output="",
                retry_after_sec=900,
                error="quota exhausted: upgrade plan",
                quota_exhausted=True,
            )
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok")

    cfg = _make_config(tmp_path, max_cooldown_retries=2)
    reg1 = RunnerRegistry()
    reg1.register("fake", _ScriptedRunner("fake", handle_hard_quota))
    orch1 = SddPipelineOrchestrator(
        store=store,
        worktree_manager=wm,
        runner_registry=reg1,
        checker=SubprocessChecker(),
    )
    t_hard = orch1.enqueue_task(repo, "Hard quota task", cfg)
    failed_hard = orch1.run_task(t_hard.task_id, repo, cfg)
    assert failed_hard.status == TaskStatus.FAILED
    assert failed_hard.current_stage == "spec"
    assert failed_hard.worktree_path is not None
    assert "quota" in (failed_hard.error or "").lower()
    diag = orch1.diagnose_retry(t_hard.task_id, config=cfg)
    assert diag.can_retry is True

    # 2) Transient 429 cooldown -> pauses twice without consuming attempts, 3rd -> FAILED
    call_count = 0

    def handle_transient(req: RunRequest) -> RunResult:
        nonlocal call_count
        if "Stage: spec" in req.prompt:
            call_count += 1
            return RunResult(
                status=RunStatus.COOLDOWN,
                exit_code=1,
                output="",
                retry_after_sec=60,
                error="429 Too Many Requests",
                quota_exhausted=False,
            )
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok")

    reg2 = RunnerRegistry()
    reg2.register("fake", _ScriptedRunner("fake", handle_transient))
    orch2 = SddPipelineOrchestrator(
        store=store,
        worktree_manager=wm,
        runner_registry=reg2,
        checker=SubprocessChecker(),
    )
    t_cd = orch2.enqueue_task(repo, "Transient cooldown cap task", cfg)

    p1 = orch2.run_task(t_cd.task_id, repo, cfg)
    assert p1.status == TaskStatus.PAUSED_COOLDOWN
    p2 = orch2.run_task(t_cd.task_id, repo, cfg)
    assert p2.status == TaskStatus.PAUSED_COOLDOWN
    f3 = orch2.run_task(t_cd.task_id, repo, cfg)
    assert f3.status == TaskStatus.FAILED
    assert call_count == 3
    assert "cooldown" in (f3.error or "").lower()

    # Cooldown steps MUST NOT inflate previous_attempts in diagnostics
    diag_cd = orch2.diagnose_retry(t_cd.task_id, config=cfg)
    assert diag_cd.previous_attempts.get("spec", 0) == 1
    assert diag_cd.can_retry is True


def test_cancelled_task_supports_retry_park_resolve_cli_and_rest(tmp_path: Path) -> None:
    from fastapi.testclient import TestClient
    from typer.testing import CliRunner

    from compass_factory.adapters.config_loader import CascadeConfigLoader
    from compass_factory.adapters.local_artifact_store import LocalArtifactStore
    from compass_factory.adapters.local_live_log import JsonlLiveLogSink
    from compass_factory.adapters.notifiers import JsonlFileNotifier
    from compass_factory.adapters.web_api import WebAppContext, create_web_app
    from compass_factory.adapters.workflow_loader import FileWorkflowLoader
    from compass_factory.cli import app as cli_app
    from compass_factory.core.backlog import BacklogService
    from compass_factory.core.discovery import DiscoveryService
    from compass_factory.core.models import (
        ArtifactsConfig,
        BacklogItemStatus,
        WebConfig,
    )

    repo = tmp_path / "repo"
    head_sha = _init_git_repo(repo)
    state_dir = tmp_path / "state"
    events_path = state_dir / "events.jsonl"
    cfg = FactoryConfig(
        db_path=state_dir / "factory.db",
        worktree_base_dir=tmp_path / "worktrees",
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
        artifacts=ArtifactsConfig(root_dir=state_dir / "artifacts"),
        web=WebConfig(
            host="127.0.0.1",
            port=8787,
            cookie_secure=False,
            events_path=events_path,
            live_logs_dir=state_dir / "live",
            repos={"alpha": repo},
        ),
    )

    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    wm = GitWorktreeManager(cfg.worktree_base_dir)
    models_seen: list[str] = []

    def handle(req: RunRequest) -> RunResult:
        if "Stage: spec" in req.prompt:
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="SPEC_DECISION: PROCEED")
        if "Stage: build" in req.prompt:
            models_seen.append(req.model)
            (req.workspace_dir / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Built.")
        if "Stage: code_audit" in req.prompt:
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok")

    reg = RunnerRegistry()
    reg.register("fake", _ScriptedRunner("fake", handle))
    notifier = JsonlFileNotifier(events_path)
    orch = SddPipelineOrchestrator(
        store=store,
        worktree_manager=wm,
        runner_registry=reg,
        checker=SubprocessChecker(),
        notifier=notifier,
        workflow_loader=FileWorkflowLoader(),
    )
    discovery = DiscoveryService(store=store, orchestrator=orch, runner_registry=reg)
    backlog = BacklogService(
        store=store, orchestrator=orch, discovery_service=discovery, notifier=notifier
    )

    # 1) Domain: cancel -> diagnose -> park -> retry with model override -> COMPLETED
    task = orch.enqueue_task(repo, "Cancel then recover", cfg)
    wt = wm.create_worktree(repo, task.task_id)
    store.transition_task(
        task.task_id,
        TaskStatus.RUNNING,
        current_stage="build",
        worktree_path=str(wt.worktree_path),
        branch_name=wt.branch_name,
    )
    (wt.worktree_path / "draft.txt").write_text("keep me\n", encoding="utf-8")
    store.create_backlog_item(
        "bl-cancel-1",
        "alpha",
        str(repo),
        "Recuperar cancelada",
        status=BacklogItemStatus.QUEUED,
        task_id=task.task_id,
    )

    cancelled = orch.cancel_task(task.task_id, reason="Quota loop stopped by user")
    assert cancelled.status == TaskStatus.CANCELLED
    backlog.sync_task_status(task.task_id)
    item_after_cancel = store.get_backlog_item("bl-cancel-1")
    assert item_after_cancel is not None and item_after_cancel.status == BacklogItemStatus.OPEN

    diag = orch.diagnose_retry(task.task_id, config=cfg)
    assert diag.can_retry is True
    assert diag.recommended_stage == "build"

    parked = orch.park_task(task.task_id, reason="Waiting for quota reset", requested_by="kband")
    assert parked.parked_at is not None

    # 2) REST: GET task/backlog expose diagnostics on CANCELLED, POST retry syncs backlog
    token = "test-secret-token-0123456789abcdef"
    ctx = WebAppContext(
        config=cfg,
        config_loader=CascadeConfigLoader(),
        store=store,
        orchestrator=orch,
        discovery_service=discovery,
        backlog_service=backlog,
        artifact_store=LocalArtifactStore(cfg.artifacts),
        live_log_sink=JsonlLiveLogSink(cfg.web.live_logs_dir or state_dir / "live"),
        workflow_loader=FileWorkflowLoader(),
        worktree_manager=wm,
        events_path=events_path,
        auth_token=token,
    )
    client = TestClient(create_web_app(ctx))
    headers = {"Authorization": f"Bearer {token}"}

    t_resp = client.get(f"/api/tasks/{task.task_id}", headers=headers)
    assert t_resp.status_code == 200
    assert t_resp.json()["retry_diagnostics"]["can_retry"] is True

    bl_resp = client.get("/api/backlog/bl-cancel-1", headers=headers)
    assert bl_resp.status_code == 200
    assert bl_resp.json()["linked_task_diagnostics"]["can_retry"] is True

    retry_resp = client.post(
        f"/api/tasks/{task.task_id}/retry",
        headers=headers,
        json={
            "target_stage": "build",
            "role_overrides": {"builder": {"runner": "fake", "model": "alt-builder"}},
        },
    )
    assert retry_resp.status_code == 200, retry_resp.text
    assert retry_resp.json()["task"]["status"] == "QUEUED"
    synced_q = store.get_backlog_item("bl-cancel-1")
    assert synced_q is not None and synced_q.status == BacklogItemStatus.QUEUED
    assert (wt.worktree_path / "draft.txt").read_text(encoding="utf-8") == "keep me\n"

    completed = orch.run_task(task.task_id, repo, cfg)
    assert completed.status == TaskStatus.COMPLETED
    assert models_seen == ["alt-builder"]

    # 3) Cancel -> resolve_task_manually via REST + CLI retry on CANCELLED
    t_res = orch.enqueue_task(repo, "Cancel then resolve", cfg)
    store.transition_task(t_res.task_id, TaskStatus.RUNNING, current_stage="build")
    orch.cancel_task(t_res.task_id, reason="Fixed manually")
    store.create_backlog_item(
        "bl-cancel-res",
        "alpha",
        str(repo),
        "Resolver cancelada",
        status=BacklogItemStatus.OPEN,
        task_id=t_res.task_id,
    )
    res_resp = client.post(
        f"/api/tasks/{t_res.task_id}/resolve",
        headers=headers,
        json={"commit_ref": head_sha[:8], "note": "Manual fix"},
    )
    assert res_resp.status_code == 200, res_resp.text
    assert res_resp.json()["task"]["status"] == "COMPLETED"
    bl_done = store.get_backlog_item("bl-cancel-res")
    assert bl_done is not None and bl_done.status == BacklogItemStatus.DONE

    t_cli = orch.enqueue_task(repo, "Cancel then CLI retry", cfg)
    wt_cli = wm.create_worktree(repo, t_cli.task_id)
    store.transition_task(
        t_cli.task_id,
        TaskStatus.RUNNING,
        current_stage="build",
        worktree_path=str(wt_cli.worktree_path),
        branch_name=wt_cli.branch_name,
    )
    orch.cancel_task(t_cli.task_id, reason="Stopped from CLI")
    store.create_backlog_item(
        "bl-cancel-cli",
        "alpha",
        str(repo),
        "Reintentar cancelada desde CLI",
        status=BacklogItemStatus.OPEN,
        task_id=t_cli.task_id,
    )
    cli_res = CliRunner().invoke(
        cli_app,
        [
            "retry",
            t_cli.task_id,
            "--stage",
            "build",
            "--repo",
            str(repo),
            "--db",
            str(cfg.db_path),
            "--json",
        ],
    )
    assert cli_res.exit_code == 0, cli_res.stderr
    assert json.loads(cli_res.stdout)["status"] == "QUEUED"
    bl_cli = store.get_backlog_item("bl-cancel-cli")
    assert bl_cli is not None and bl_cli.status == BacklogItemStatus.QUEUED


def test_auditor_hard_quota_classifies_agent_without_paused_cooldown_log(tmp_path: Path) -> None:
    from compass_factory.adapters.local_live_log import JsonlLiveLogSink
    from compass_factory.adapters.notifiers import JsonlFileNotifier
    from compass_factory.core.models import FailureCause

    repo = tmp_path / "repo"
    _init_git_repo(repo)
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()
    wm = GitWorktreeManager(tmp_path / ".worktrees")
    events_path = tmp_path / "events.jsonl"
    live_sink = JsonlLiveLogSink(tmp_path / "live")

    def handle(req: RunRequest) -> RunResult:
        if "Stage: spec" in req.prompt:
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="SPEC_DECISION: PROCEED")
        if "Stage: build" in req.prompt:
            (req.workspace_dir / "app.py").write_text("VALUE = 3\n", encoding="utf-8")
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Built.")
        if "Stage: code_audit" in req.prompt:
            return RunResult(
                status=RunStatus.COOLDOWN,
                exit_code=1,
                output="",
                retry_after_sec=900,
                error="quota exhausted: billing limit reached",
                quota_exhausted=True,
            )
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok")

    cfg = _make_config(tmp_path, max_cooldown_retries=2)
    reg = RunnerRegistry()
    reg.register("fake", _ScriptedRunner("fake", handle))
    orch = SddPipelineOrchestrator(
        store=store,
        worktree_manager=wm,
        runner_registry=reg,
        checker=SubprocessChecker(),
        notifier=JsonlFileNotifier(events_path),
        live_log_sink=live_sink,
    )
    task = orch.enqueue_task(repo, "Auditor quota fail-fast", cfg)
    failed = orch.run_task(task.task_id, repo, cfg)
    assert failed.status == TaskStatus.FAILED
    assert failed.current_stage == "code_audit"

    # Must classify as AGENT (retry code_audit / swap model), NOT AUDIT (jump back to build)
    diag = orch.diagnose_retry(task.task_id, config=cfg)
    assert diag.failure_cause == FailureCause.AGENT
    assert diag.recommended_stage == "code_audit"

    # Events and live logs MUST NOT emit bogus "paused (cooldown)"
    events_text = events_path.read_text(encoding="utf-8")
    assert "paused (cooldown)" not in events_text
    log_entries = live_sink.read_lines(task.task_id, since_seq=0)
    assert all("paused (cooldown)" not in e.text for e in log_entries)


def test_git_sync_cooldown_respects_hard_quota_fail_fast(tmp_path: Path) -> None:
    from compass_factory.core.models import GitSyncConfig

    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", "-b", "main", str(remote)], check=True)
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    subprocess.run(["git", "remote", "add", "origin", str(remote)], cwd=repo, check=True)
    subprocess.run(["git", "push", "-u", "origin", "main"], cwd=repo, check=True)

    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()
    wm = GitWorktreeManager(tmp_path / ".worktrees")
    wt = wm.create_worktree(repo, "task-sync-cd")
    (wt.worktree_path / "app.py").write_text("VALUE = 100\n", encoding="utf-8")
    wm.commit_changes(wt.worktree_path, "candidate change")

    # Advance origin/main with conflicting edit
    (repo / "app.py").write_text("VALUE = 200\n", encoding="utf-8")
    subprocess.run(["git", "add", "app.py"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "conflict"], cwd=repo, check=True)
    subprocess.run(["git", "push", "origin", "main"], cwd=repo, check=True)

    def handle(_req: RunRequest) -> RunResult:
        return RunResult(
            status=RunStatus.COOLDOWN,
            exit_code=1,
            output="",
            retry_after_sec=900,
            error="quota exhausted during conflict resolve",
            quota_exhausted=True,
        )

    cfg = FactoryConfig(
        db_path=tmp_path / "factory.db",
        worktree_base_dir=tmp_path / ".worktrees",
        brain_path=None,
        commands=VerificationCommands(test_cmd="true", lint_cmd="N/A", e2e_cmd="N/A"),
        roles={
            "spec_writer": RoleRoutingConfig("fake", "m"),
            "builder": RoleRoutingConfig("fake", "m"),
            "auditor": RoleRoutingConfig("fake", "m"),
        },
        stages=_sdd_stages(),
        git_sync=GitSyncConfig(merge_before_push=True, max_conflict_resolve_attempts=2),
        budget=BudgetConfig(max_cooldown_retries=2),
    )
    reg = RunnerRegistry()
    reg.register("fake", _ScriptedRunner("fake", handle))
    orch = SddPipelineOrchestrator(
        store=store,
        worktree_manager=wm,
        runner_registry=reg,
        checker=SubprocessChecker(),
    )
    store.create_task("task-sync-cd", str(repo), "Sync conflict quota", initial_stage="risk_gate")
    store.transition_task(
        "task-sync-cd",
        TaskStatus.RUNNING,
        current_stage="risk_gate",
        worktree_path=str(wt.worktree_path),
        branch_name=wt.branch_name,
    )
    task = store.get_task("task-sync-cd")
    assert task is not None
    ok, paused, err = orch._sync_before_push(
        task, wt.worktree_path, cfg, allow_cooldown_pause=True
    )
    assert ok is False
    assert paused is None
    assert err and "quota exhausted" in err.lower()
    steps = store.list_step_runs("task-sync-cd")
    assert steps[-1].status == "failure"

