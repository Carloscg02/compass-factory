"""TDD tests for Discovery integration in TelegramBotService and CLI (Seam 4)."""

from __future__ import annotations

import json
import os
import subprocess
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.cli import app
from compass_factory.core.discovery import DiscoveryService
from compass_factory.core.models import (
    DeliveryConfig,
    DiscoveryStatus,
    FactoryConfig,
    PipelineStageConfig,
    RiskPolicyConfig,
    RoleRoutingConfig,
    RunRequest,
    RunResult,
    RunStatus,
    StageKind,
    TaskStatus,
    TelegramInlineButton,
    TelegramUpdate,
    TimeoutConfig,
    VerificationCommands,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.core.registry import RunnerRegistry
from compass_factory.core.telegram_bot import TelegramBotService

runner = CliRunner()


class _FakeTelegramClient:
    def __init__(self, batches: list[list[TelegramUpdate]] | None = None) -> None:
        self.batches: list[list[TelegramUpdate]] = list(batches or [])
        self.sent_messages: list[dict[str, Any]] = []
        self.callback_answers: list[dict[str, Any]] = []

    def get_updates(
        self,
        *,
        offset: int | None = None,
        timeout_sec: int = 20,
    ) -> list[TelegramUpdate]:
        return self.batches.pop(0) if self.batches else []

    def send_message(
        self,
        chat_id: int,
        text: str,
        *,
        inline_keyboard: tuple[tuple[TelegramInlineButton, ...], ...] = (),
    ) -> int:
        self.sent_messages.append(
            {"chat_id": chat_id, "text": text, "inline_keyboard": inline_keyboard}
        )
        return len(self.sent_messages)

    def answer_callback_query(self, callback_query_id: str, text: str | None = None) -> None:
        self.callback_answers.append({"callback_query_id": callback_query_id, "text": text})


class _FakeRunner:
    def __init__(self, name: str, handler: Callable[[RunRequest], RunResult]) -> None:
        self.name = name
        self._handler = handler

    def run(self, request: RunRequest) -> RunResult:
        return self._handler(request)


def _init_git_repo(repo_path: Path) -> None:
    repo_path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.name", "Test User"], cwd=repo_path, check=True, capture_output=True
    )
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )
    (repo_path / "AGENTS.md").write_text("# Policy\n", encoding="utf-8")
    (repo_path / "README.md").write_text("# Demo\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "Initial commit"], cwd=repo_path, check=True, capture_output=True
    )


def _make_config(tmp_path: Path) -> FactoryConfig:
    return FactoryConfig(
        db_path=tmp_path / "factory.db",
        worktree_base_dir=tmp_path / "worktrees",
        brain_path=None,
        commands=VerificationCommands(
            worktree_setup_cmd="N/A",
            test_cmd="N/A",
            lint_cmd="N/A",
            e2e_cmd="N/A",
        ),
        roles={
            "spec_writer": RoleRoutingConfig(runner="fake-spec", model="m-spec"),
            "builder": RoleRoutingConfig(runner="fake-builder", model="m-build"),
        },
        stages=(
            PipelineStageConfig(id="spec", kind=StageKind.AGENT, role="spec_writer"),
            PipelineStageConfig(id="build", kind=StageKind.AGENT, role="builder"),
            PipelineStageConfig(id="risk_gate", kind=StageKind.GATE),
        ),
        timeouts=TimeoutConfig(agent_timeout_sec=30, command_timeout_sec=30),
        risk_policy=RiskPolicyConfig(),
        delivery=DeliveryConfig(enabled=False),
    )


def _build_stack(
    tmp_path: Path,
    *,
    repo_aliases: dict[str, Path],
    allowed_chat_ids: tuple[int, ...] = (1001, 2002),
    discovery_handler: Callable[[RunRequest], RunResult] | None = None,
) -> tuple[
    TelegramBotService,
    _FakeTelegramClient,
    SqliteTaskStore,
    SddPipelineOrchestrator,
    DiscoveryService,
]:
    cfg = _make_config(tmp_path)
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()

    def _default_spec(req: RunRequest) -> RunResult:
        return RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output=(
                "1. Should we log failed attempts?\n"
                "---DISCOVERY_BRIEF---\n"
                "Structured brief for discovery.\n"
                "---END_DISCOVERY_BRIEF---"
            ),
            runner="fake-spec",
            model=req.model,
        )

    registry = RunnerRegistry()
    registry.register("fake-spec", _FakeRunner("fake-spec", discovery_handler or _default_spec))
    registry.register(
        "fake-builder",
        _FakeRunner(
            "fake-builder",
            lambda _req: RunResult(status=RunStatus.SUCCESS, exit_code=0, output="built"),
        ),
    )
    wt = GitWorktreeManager(cfg.worktree_base_dir)
    orch = SddPipelineOrchestrator(
        store=store,
        worktree_manager=wt,
        runner_registry=registry,
        checker=SubprocessChecker(),
    )
    discovery = DiscoveryService(
        store=store,
        orchestrator=orch,
        runner_registry=registry,
        worktree_manager=wt,
    )
    client = _FakeTelegramClient()
    bot = TelegramBotService(
        client=client,
        store=store,
        orchestrator=orch,
        config_resolver=lambda _repo: cfg,
        allowed_chat_ids=allowed_chat_ids,
        repo_aliases=repo_aliases,
        default_repo=None,
        discovery_service=discovery,
    )
    return bot, client, store, orch, discovery


def test_telegram_discovery_commands_inline_buttons_security_and_ownership(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "demo-repo"
    _init_git_repo(repo)
    bot, client, store, _orch, discovery = _build_stack(tmp_path, repo_aliases={"demo": repo})

    # 1. /help documents discovery commands and /new rejects path traversal & unauthorized chat
    client.batches.append(
        [
            TelegramUpdate(update_id=1, chat_id=9999, text="/new demo Unauthorized"),
            TelegramUpdate(update_id=2, chat_id=1001, text="/help"),
            TelegramUpdate(update_id=3, chat_id=1001, text="/new /etc/passwd Hack"),
            TelegramUpdate(update_id=4, chat_id=1001, text="/new ../escape Hack"),
            TelegramUpdate(update_id=5, chat_id=1001, text="/new demo Add audit logging"),
        ]
    )
    s1 = bot.poll_once()
    assert s1.unauthorized_ignored == 1
    assert s1.errors == 2  # path traversal attempts rejected
    assert s1.commands_executed == 2  # /help and /new

    help_text = client.sent_messages[0]["text"]
    assert "/new" in help_text
    assert "/confirm" in help_text
    assert "/discard" in help_text

    disc_msg = client.sent_messages[3]
    assert "Should we log failed attempts?" in disc_msg["text"]
    keyboard = disc_msg["inline_keyboard"]
    assert len(keyboard) == 2
    assert len(keyboard[0]) == 2
    assert len(keyboard[1]) == 1
    assert keyboard[0][0].text == "🚀 Lanzar"
    assert keyboard[0][0].callback_data.startswith("disc_launch:disc-")
    assert keyboard[0][1].text == "⏸️ Lanzar + pausa Spec"
    assert keyboard[0][1].callback_data.startswith("disc_launch_pause:disc-")
    assert keyboard[1][0].text == "🗑️ Descartar"
    assert keyboard[1][0].callback_data.startswith("disc_discard:disc-")

    active = discovery.get_active_session(1001)
    assert active is not None
    session_id = active.session_id

    # 2. Free text continues active discovery session
    client.sent_messages.clear()
    client.batches.append(
        [TelegramUpdate(update_id=6, chat_id=1001, text="Yes, log IP and timestamp.")]
    )
    s2 = bot.poll_once(offset=6)
    assert s2.commands_executed == 1
    assert len(client.sent_messages) == 1
    assert client.sent_messages[0]["inline_keyboard"][0][0].callback_data == (
        f"disc_launch:{session_id}"
    )
    updated_session = discovery.get_active_session(1001)
    assert updated_session is not None
    assert len(updated_session.turns) == 4

    # 3. Another allowed chat_id (2002) CANNOT hijack session via callback
    client.sent_messages.clear()
    client.batches.append(
        [
            TelegramUpdate(
                update_id=7,
                chat_id=2002,
                callback_query_id="cb-hijack",
                callback_data=f"disc_launch:{session_id}",
            )
        ]
    )
    s3 = bot.poll_once(offset=7)
    assert s3.errors == 1
    assert s3.callbacks_executed == 0
    assert discovery.get_active_session(1001) is not None

    # 4. Owner triggers disc_launch_pause:<session_id>
    client.sent_messages.clear()
    client.batches.append(
        [
            TelegramUpdate(
                update_id=8,
                chat_id=1001,
                callback_query_id="cb-launch-pause",
                callback_data=f"disc_launch_pause:{session_id}",
            )
        ]
    )
    s4 = bot.poll_once(offset=8)
    assert s4.callbacks_executed == 1
    assert discovery.get_active_session(1001) is None

    tasks = store.list_tasks()
    assert len(tasks) == 1
    assert tasks[0].pause_after_spec is True
    assert tasks[0].context_brief is not None
    assert "Yes, log IP and timestamp." in tasks[0].context_brief
    assert tasks[0].task_id in client.sent_messages[0]["text"]


def test_telegram_pending_feedback_takes_precedence_over_active_discovery_and_commands(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "demo-repo"
    _init_git_repo(repo)
    bot, client, store, orch, discovery = _build_stack(tmp_path, repo_aliases={"demo": repo})
    cfg = _make_config(tmp_path)

    # Create a task in AWAITING_APPROVAL
    task = orch.enqueue_task(repo, "Awaiting feedback task", cfg, task_id="task-fb-1")
    store.transition_task(task.task_id, TaskStatus.RUNNING)
    store.transition_task(task.task_id, TaskStatus.AWAITING_APPROVAL, current_stage="risk_gate")

    # Start an active Discovery session AND click feedback button on task-fb-1 in same chat
    client.batches.append(
        [
            TelegramUpdate(update_id=10, chat_id=1001, text="/discover demo Build cache layer"),
            TelegramUpdate(
                update_id=11,
                chat_id=1001,
                callback_query_id="cb-fb",
                callback_data="feedback:task-fb-1",
            ),
            TelegramUpdate(update_id=12, chat_id=1001, text="Add unit tests for edge cases."),
        ]
    )
    summary = bot.poll_once()
    assert summary.commands_executed == 2  # /discover + feedback reply
    assert summary.callbacks_executed == 1

    # Free text went to _pending_feedback (task-fb-1 -> QUEUED), NOT to Discovery session
    fb_task = store.get_task("task-fb-1")
    assert fb_task is not None
    assert fb_task.status == TaskStatus.QUEUED
    active = discovery.get_active_session(1001)
    assert active is not None
    assert len(active.turns) == 2  # Only initial turn

    # Next free text now routes to Discovery, then /confirm --pause-after-spec launches it
    client.batches.append(
        [
            TelegramUpdate(update_id=13, chat_id=1001, text="Use LRU with maxsize=256."),
            TelegramUpdate(update_id=14, chat_id=1001, text="/confirm --pause-after-spec"),
            TelegramUpdate(update_id=15, chat_id=1001, text="/new demo Second idea"),
            TelegramUpdate(update_id=16, chat_id=1001, text="/discard"),
        ]
    )
    s2 = bot.poll_once(offset=13)
    assert s2.commands_executed == 4
    assert s2.errors == 0
    assert discovery.get_active_session(1001) is None

    all_tasks = store.list_tasks()
    confirmed_tasks = [t for t in all_tasks if t.task_id != "task-fb-1"]
    assert len(confirmed_tasks) == 1
    assert confirmed_tasks[0].pause_after_spec is True
    assert confirmed_tasks[0].context_brief is not None
    assert "Use LRU with maxsize=256." in confirmed_tasks[0].context_brief

    # Verify the first session was CONFIRMED and the second session was DISCARDED
    confirmed = store.get_discovery_session(active.session_id)
    assert confirmed is not None
    assert confirmed.status == DiscoveryStatus.CONFIRMED

    # Test disc_launch (pause_after_spec=False) and disc_discard callbacks
    client.batches.append(
        [TelegramUpdate(update_id=17, chat_id=1001, text="/new demo Third idea")]
    )
    bot.poll_once(offset=17)
    s_third = discovery.get_active_session(1001)
    assert s_third is not None
    client.batches.append(
        [
            TelegramUpdate(
                update_id=18,
                chat_id=1001,
                callback_query_id="cb-disc-only",
                callback_data=f"disc_discard:{s_third.session_id}",
            ),
            TelegramUpdate(update_id=19, chat_id=1001, text="/new demo Fourth idea"),
        ]
    )
    bot.poll_once(offset=18)
    discarded_cb = store.get_discovery_session(s_third.session_id)
    assert discarded_cb is not None
    assert discarded_cb.status == DiscoveryStatus.DISCARDED

    s_fourth = discovery.get_active_session(1001)
    assert s_fourth is not None
    client.batches.append(
        [
            TelegramUpdate(
                update_id=20,
                chat_id=1001,
                callback_query_id="cb-launch-now",
                callback_data=f"disc_launch:{s_fourth.session_id}",
            )
        ]
    )
    bot.poll_once(offset=20)
    launched_fourth = store.get_discovery_session(s_fourth.session_id)
    assert launched_fourth is not None
    assert launched_fourth.status == DiscoveryStatus.CONFIRMED
    assert launched_fourth.created_task_id is not None
    fourth_task = store.get_task(launched_fourth.created_task_id)
    assert fourth_task is not None
    assert fourth_task.pause_after_spec is False


@contextmanager
def _local_telegram_server() -> (
    Iterator[tuple[str, list[tuple[str, dict[str, Any]]], dict[str, Any]]]
):
    requests: list[tuple[str, dict[str, Any]]] = []
    state: dict[str, Any] = {"updates": []}

    class _Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8") if length else "{}"
            payload = json.loads(raw)
            requests.append((self.path, payload))

            if self.path.endswith("/getUpdates"):
                result = list(state["updates"])
                state["updates"] = []
                body = {"ok": True, "result": result}
            elif self.path.endswith("/sendMessage"):
                body = {"ok": True, "result": {"message_id": len(requests)}}
            else:
                body = {"ok": True, "result": True}

            encoded = json.dumps(body).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def log_message(self, format: str, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        host, port = server.server_address
        yield f"http://{host}:{port}", requests, state
    finally:
        server.shutdown()
        server.server_close()


def _write_executable(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!{os.sys.executable}\n{body.lstrip()}", encoding="utf-8")
    path.chmod(0o755)


def test_cli_telegram_wires_discovery_and_status_shows_pause_and_brief(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    bin_dir = tmp_path / "bin"
    _write_executable(
        bin_dir / "agy",
        """
import json
brief = (
    "Scope clear?\\n"
    "---DISCOVERY_BRIEF---\\n"
    "CLI brief summary.\\n"
    "---END_DISCOVERY_BRIEF---"
)
print(json.dumps({"output": brief}))
""",
    )
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setenv("COMPASS_TELEGRAM_BOT_TOKEN", "777:DISC_CLI_TOKEN")

    db_path = tmp_path / "factory.db"
    with _local_telegram_server() as (base_url, requests, tg_state):
        (repo / "factory.yaml").write_text(
            f"""
commands:
  test_cmd: "N/A"
  lint_cmd: "N/A"
  e2e_cmd: "N/A"
telegram:
  enabled: true
  allowed_chat_ids: [1001]
  api_base_url: "{base_url}"
  repos:
    demo: "{repo}"
""",
            encoding="utf-8",
        )
        tg_state["updates"] = [
            {
                "update_id": 500,
                "message": {
                    "message_id": 1,
                    "chat": {"id": 1001},
                    "text": "/new demo Add structured audit log",
                },
            }
        ]
        res = runner.invoke(
            app,
            [
                "telegram",
                "--repo",
                str(repo),
                "--db",
                str(db_path),
                "--once",
                "--poll-timeout",
                "0",
                "--json",
            ],
        )
        assert res.exit_code == 0, res.output
        summary = json.loads(res.output)
        assert summary["commands_executed"] == 1

        send_calls = [payload for path, payload in requests if path.endswith("/sendMessage")]
        assert len(send_calls) == 1
        assert "Scope clear?" in send_calls[0]["text"]
        assert "reply_markup" in send_calls[0]
        kb = send_calls[0]["reply_markup"]["inline_keyboard"]
        assert kb[0][0]["callback_data"].startswith("disc_launch:disc-")

    store = SqliteTaskStore(db_path)
    store.initialize()
    active = store.get_active_discovery_session(1001)
    assert active is not None
    assert active.latest_brief == "CLI brief summary."

    # Verify factory status <task_id> renders pause_after_spec and truncated context_brief
    long_brief = "B" * 700
    store.create_task(
        "task-status-01",
        repo_path=str(repo),
        title="Inspect brief task",
        context_brief=long_brief,
        pause_after_spec=True,
    )
    status_res = runner.invoke(
        app,
        ["status", "task-status-01", "--db", str(db_path)],
    )
    assert status_res.exit_code == 0, status_res.output
    assert "pause_after_spec" in status_res.output
    assert "True" in status_res.output
    assert "context_brief" in status_res.output
    assert "..." in status_res.output


def test_format_task_launched_is_compact_without_brief_dump(tmp_path: Path) -> None:
    repo = tmp_path / "sandbox"
    _init_git_repo(repo)
    bot, client, store, _orch, discovery = _build_stack(tmp_path, repo_aliases={"sandbox": repo})

    client.batches.append(
        [
            TelegramUpdate(update_id=1, chat_id=1001, text="/new sandbox Add calculator multiply"),
            TelegramUpdate(update_id=2, chat_id=1001, text="/confirm"),
        ]
    )
    bot.poll_once()
    launch_msg = client.sent_messages[1]["text"]
    tasks = store.list_tasks()
    assert len(tasks) == 1
    assert f"🚀 Encolada: {tasks[0].task_id} (sandbox)" in launch_msg
    assert "📌 " in launch_msg
    assert "⏸️ Pausa tras spec: No" in launch_msg
    assert "Initial Idea:" not in launch_msg
    assert "Latest Structured Brief:" not in launch_msg
    assert discovery.get_active_session(1001) is None
