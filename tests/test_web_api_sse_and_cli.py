"""TDD tests for T3: SSE streaming (/api/events, /api/tasks/{id}/stream) and factory serve."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from compass_factory.adapters.config_loader import CascadeConfigLoader
from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.local_artifact_store import LocalArtifactStore
from compass_factory.adapters.local_live_log import JsonlLiveLogSink
from compass_factory.adapters.notifiers import JsonlFileNotifier
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.adapters.web_api import WebAppContext, create_web_app
from compass_factory.adapters.workflow_loader import FileWorkflowLoader
from compass_factory.cli import app as cli_app
from compass_factory.core.discovery import DiscoveryService
from compass_factory.core.fsm import DEFAULT_PIPELINE_STAGES
from compass_factory.core.models import (
    ArtifactsConfig,
    FactoryConfig,
    NotificationEvent,
    RiskPolicyConfig,
    RoleRoutingConfig,
    TaskStatus,
    TimeoutConfig,
    VerificationCommands,
    WebConfig,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.core.registry import RunnerRegistry

TEST_TOKEN = "sse-secret-token-0123456789abcdef"


def _init_git_repo(repo_path: Path) -> None:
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
    (repo_path / "README.md").write_text("# SSE Repo\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "Initial commit"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )


def _parse_sse_blocks(raw_text: str) -> list[dict[str, str]]:
    blocks: list[dict[str, str]] = []
    for chunk in raw_text.split("\n\n"):
        lines = [line for line in chunk.splitlines() if line and not line.startswith(":")]
        if not lines:
            continue
        parsed: dict[str, str] = {}
        data_lines: list[str] = []
        for line in lines:
            if ":" in line:
                key, val = line.split(":", 1)
                val = val.lstrip(" ")
                if key == "data":
                    data_lines.append(val)
                else:
                    parsed[key] = val
        if data_lines:
            parsed["data"] = "\n".join(data_lines)
        if parsed:
            blocks.append(parsed)
    return blocks


@pytest.mark.anyio
async def test_sse_global_events_resumption_and_partial_corrupt_tolerance(
    tmp_path: Path,
) -> None:
    repo_path = tmp_path / "repo"
    _init_git_repo(repo_path)

    state_dir = tmp_path / "state"
    db_path = state_dir / "factory.db"
    events_path = state_dir / "events.jsonl"
    live_logs_dir = state_dir / "live_logs"

    cfg = FactoryConfig(
        db_path=db_path,
        worktree_base_dir=tmp_path / "worktrees",
        brain_path=None,
        commands=VerificationCommands(test_cmd="true", lint_cmd="true", e2e_cmd="N/A"),
        roles={"spec_writer": RoleRoutingConfig(runner="agy", model="fast")},
        stages=DEFAULT_PIPELINE_STAGES,
        timeouts=TimeoutConfig(agent_timeout_sec=30, command_timeout_sec=30),
        risk_policy=RiskPolicyConfig(),
        artifacts=ArtifactsConfig(root_dir=state_dir / "artifacts"),
        web=WebConfig(
            host="127.0.0.1",
            port=8787,
            cookie_secure=False,
            events_path=events_path,
            live_logs_dir=live_logs_dir,
            repos={"alpha": repo_path},
        ),
    )

    store = SqliteTaskStore(db_path)
    store.initialize()
    notifier = JsonlFileNotifier(events_path)
    live_sink = JsonlLiveLogSink(live_logs_dir)
    registry = RunnerRegistry()
    worktree_mgr = GitWorktreeManager(cfg.worktree_base_dir)
    artifact_store = LocalArtifactStore(cfg.artifacts)
    orchestrator = SddPipelineOrchestrator(
        store=store,
        worktree_manager=worktree_mgr,
        runner_registry=registry,
        checker=SubprocessChecker(),
        notifier=notifier,
        workflow_loader=FileWorkflowLoader(),
        artifact_store=artifact_store,
        live_log_sink=live_sink,
    )
    discovery = DiscoveryService(
        store=store,
        orchestrator=orchestrator,
        runner_registry=registry,
        worktree_manager=worktree_mgr,
        notifier=notifier,
    )

    notifier.notify(
        NotificationEvent(
            event_type="stage_started",
            task_id="task-1",
            repo_path=str(repo_path),
            title="SSE Demo",
            status=TaskStatus.RUNNING,
            stage_id="spec",
            total_cost_usd=0.0,
            message="Spec started",
            created_at="2026-12-09T00:00:00Z",
        )
    )
    # Inject a corrupt line and a partial line (no trailing newline)
    with events_path.open("a", encoding="utf-8") as fh:
        fh.write("{corrupt-json\n")
        fh.write('{"event_type": "stage_completed", "task_id": "task-1"')

    ctx = WebAppContext(
        config=cfg,
        config_loader=CascadeConfigLoader(),
        store=store,
        orchestrator=orchestrator,
        discovery_service=discovery,
        artifact_store=artifact_store,
        live_log_sink=live_sink,
        workflow_loader=FileWorkflowLoader(),
        worktree_manager=worktree_mgr,
        events_path=events_path,
        auth_token=TEST_TOKEN,
    )
    app = create_web_app(
        ctx,
        sse_poll_interval_sec=0.02,
        sse_heartbeat_sec=0.05,
        sse_max_events=1,
    )

    transport = httpx.ASGITransport(app=app)
    headers = {"Authorization": f"Bearer {TEST_TOKEN}"}
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        async with client.stream("GET", "/api/events", headers=headers) as resp:
            assert resp.status_code == 200
            assert resp.headers["content-type"].startswith("text/event-stream")
            assert resp.headers["cache-control"] == "no-cache"
            assert resp.headers["x-accel-buffering"] == "no"
            body = (await resp.aread()).decode("utf-8")

        blocks = _parse_sse_blocks(body)
        assert len(blocks) == 1
        assert blocks[0]["event"] == "stage_started"
        first_id = blocks[0]["id"]

        # Finish the previously partial line and append one more event
        with events_path.open("a", encoding="utf-8") as fh:
            fh.write(', "repo_path": "r", "title": "SSE Demo", "status": "RUNNING", ')
            fh.write('"stage_id": "spec", "total_cost_usd": 0.01, "message": "Done", ')
            fh.write('"created_at": "2026-12-09T00:00:01Z"}\n')

        async with client.stream(
            "GET",
            "/api/events",
            headers={**headers, "Last-Event-ID": first_id},
        ) as resp2:
            assert resp2.status_code == 200
            body2 = (await resp2.aread()).decode("utf-8")

        blocks2 = _parse_sse_blocks(body2)
        assert len(blocks2) == 1
        assert blocks2[0]["event"] == "stage_completed"
        assert json.loads(blocks2[0]["data"])["stage_id"] == "spec"

        # MINOR-1: Unicode digits in Last-Event-ID must not crash
        async with client.stream(
            "GET",
            "/api/events",
            headers=[
                (b"authorization", f"Bearer {TEST_TOKEN}".encode("ascii")),
                (b"last-event-id", b"\xb2"),
            ],
        ) as resp3:
            assert resp3.status_code == 200

        # MAJOR-1: File truncation resets incremental reader cleanly
        events_path.write_text("", encoding="utf-8")
        notifier.notify(
            NotificationEvent(
                event_type="task_completed",
                task_id="task-1",
                repo_path=str(repo_path),
                title="After Rotate",
                status=TaskStatus.COMPLETED,
                stage_id="risk_gate",
                total_cost_usd=0.02,
                message="Rotated",
                created_at="2026-12-09T00:00:05Z",
            )
        )
        async with client.stream("GET", "/api/events", headers=headers) as resp4:
            assert resp4.status_code == 200
            body4 = (await resp4.aread()).decode("utf-8")
        blocks4 = _parse_sse_blocks(body4)
        assert blocks4[0]["event"] == "task_completed"


@pytest.mark.anyio
async def test_sse_task_stream_combines_events_and_live_logs(tmp_path: Path) -> None:
    repo_path = tmp_path / "repo"
    _init_git_repo(repo_path)

    state_dir = tmp_path / "state"
    db_path = state_dir / "factory.db"
    events_path = state_dir / "events.jsonl"
    live_logs_dir = state_dir / "live_logs"

    cfg = FactoryConfig(
        db_path=db_path,
        worktree_base_dir=tmp_path / "worktrees",
        brain_path=None,
        commands=VerificationCommands(test_cmd="true", lint_cmd="true", e2e_cmd="N/A"),
        roles={"spec_writer": RoleRoutingConfig(runner="agy", model="fast")},
        stages=DEFAULT_PIPELINE_STAGES,
        timeouts=TimeoutConfig(agent_timeout_sec=30, command_timeout_sec=30),
        risk_policy=RiskPolicyConfig(),
        artifacts=ArtifactsConfig(root_dir=state_dir / "artifacts"),
        web=WebConfig(
            host="127.0.0.1",
            port=8787,
            cookie_secure=False,
            events_path=events_path,
            live_logs_dir=live_logs_dir,
            repos={"alpha": repo_path},
        ),
    )

    store = SqliteTaskStore(db_path)
    store.initialize()
    notifier = JsonlFileNotifier(events_path)
    live_sink = JsonlLiveLogSink(live_logs_dir)
    registry = RunnerRegistry()
    worktree_mgr = GitWorktreeManager(cfg.worktree_base_dir)
    artifact_store = LocalArtifactStore(cfg.artifacts)
    orchestrator = SddPipelineOrchestrator(
        store=store,
        worktree_manager=worktree_mgr,
        runner_registry=registry,
        checker=SubprocessChecker(),
        notifier=notifier,
        workflow_loader=FileWorkflowLoader(),
        artifact_store=artifact_store,
        live_log_sink=live_sink,
    )
    discovery = DiscoveryService(
        store=store,
        orchestrator=orchestrator,
        runner_registry=registry,
        worktree_manager=worktree_mgr,
        notifier=notifier,
    )

    task = orchestrator.enqueue_task(repo_path=repo_path, title="Stream target", config=cfg)
    notifier.notify(
        NotificationEvent(
            event_type="stage_started",
            task_id=task.task_id,
            repo_path=str(repo_path),
            title="Stream target",
            status=TaskStatus.RUNNING,
            stage_id="build",
            total_cost_usd=0.0,
            message="Build started",
            created_at="2026-12-09T00:00:00Z",
        )
    )
    notifier.notify(
        NotificationEvent(
            event_type="stage_started",
            task_id="other-task",
            repo_path=str(repo_path),
            title="Ignore me",
            status=TaskStatus.RUNNING,
            stage_id="spec",
            total_cost_usd=0.0,
            message="Other task",
            created_at="2026-12-09T00:00:00Z",
        )
    )
    live_sink.append_line(task.task_id, stage_id="build", stream="stdout", text="hello stdout")

    ctx = WebAppContext(
        config=cfg,
        config_loader=CascadeConfigLoader(),
        store=store,
        orchestrator=orchestrator,
        discovery_service=discovery,
        artifact_store=artifact_store,
        live_log_sink=live_sink,
        workflow_loader=FileWorkflowLoader(),
        worktree_manager=worktree_mgr,
        events_path=events_path,
        auth_token=TEST_TOKEN,
    )
    app = create_web_app(
        ctx,
        sse_poll_interval_sec=0.02,
        sse_heartbeat_sec=0.05,
        sse_max_events=2,
    )

    transport = httpx.ASGITransport(app=app)
    headers = {"Authorization": f"Bearer {TEST_TOKEN}"}
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        async with client.stream(
            "GET",
            f"/api/tasks/{task.task_id}/stream",
            headers=headers,
        ) as resp:
            assert resp.status_code == 200
            body = (await resp.aread()).decode("utf-8")

    blocks = _parse_sse_blocks(body)
    event_names = [b["event"] for b in blocks]
    assert "stage_started" in event_names
    assert "live_log" in event_names
    assert all(
        json.loads(b["data"])["task_id"] == task.task_id for b in blocks
    )

    # MINOR-4: Unified Last-Event-ID cursor resumes both event and live_log without replay
    last_id = blocks[-1]["id"]
    assert last_id.startswith("evt:") and "|log:" in last_id
    notifier.notify(
        NotificationEvent(
            event_type="stage_completed",
            task_id=task.task_id,
            repo_path=str(repo_path),
            title="Stream target",
            status=TaskStatus.RUNNING,
            stage_id="build",
            total_cost_usd=0.01,
            message="Build finished",
            created_at="2026-12-09T00:00:01Z",
        )
    )
    live_sink.append_line(task.task_id, stage_id="build", stream="stdout", text="line two")

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        async with client.stream(
            "GET",
            f"/api/tasks/{task.task_id}/stream",
            headers={**headers, "Last-Event-ID": last_id},
        ) as resp2:
            assert resp2.status_code == 200
            body2 = (await resp2.aread()).decode("utf-8")

    blocks2 = _parse_sse_blocks(body2)
    assert [b["event"] for b in blocks2] == ["stage_completed", "live_log"]
    assert json.loads(blocks2[1]["data"])["text"] == "line two"


def test_cli_factory_serve_fail_closed_validation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo_path = tmp_path / "repo"
    _init_git_repo(repo_path)
    (repo_path / "factory.yaml").write_text(
        "web:\n  token_env: TEST_MISSING_WEB_TOKEN\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("TEST_MISSING_WEB_TOKEN", raising=False)

    runner = CliRunner()
    res_no_token = runner.invoke(
        cli_app,
        ["serve", "--repo", str(repo_path)],
    )
    assert res_no_token.exit_code != 0
    assert "token" in res_no_token.output.lower()

    res_bad_insecure = runner.invoke(
        cli_app,
        ["serve", "--repo", str(repo_path), "--host", "0.0.0.0", "--insecure-dev"],
    )
    assert res_bad_insecure.exit_code != 0
    assert "loopback" in res_bad_insecure.output.lower()


def test_serve_bounds_shutdown_for_open_sse_connections(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import uvicorn

    repo = tmp_path / "repo"
    _init_git_repo(repo)
    options = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **kwargs: options.update(kwargs))
    result = CliRunner().invoke(
        cli_app,
        ["serve", "--repo", str(repo), "--host", "127.0.0.1", "--insecure-dev"],
    )
    assert result.exit_code == 0, result.output
    assert options["timeout_graceful_shutdown"] == 10


def test_cli_module_imports_lazily_without_web_extras() -> None:
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; "
                "import compass_factory.cli; "
                "assert 'fastapi' not in sys.modules; "
                "assert 'uvicorn' not in sys.modules"
            ),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0
