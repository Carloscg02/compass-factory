"""TDD integration tests for TelegramBotService and CLI Telegram/PR integration."""

from __future__ import annotations

import json
import os
import subprocess
import sys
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
from compass_factory.core.models import (
    DeliveryConfig,
    FactoryConfig,
    PipelineStageConfig,
    PrDeliveryResult,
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
from compass_factory.ports.telegram import TelegramApiError

runner = CliRunner()


class FakeTelegramClient:
    def __init__(
        self,
        scripted_batches: list[list[TelegramUpdate] | Exception] | None = None,
    ) -> None:
        self.batches: list[list[TelegramUpdate] | Exception] = list(scripted_batches or [])
        self.get_updates_calls: list[dict[str, Any]] = []
        self.sent_messages: list[dict[str, Any]] = []
        self.callback_answers: list[dict[str, Any]] = []

    def get_updates(
        self,
        *,
        offset: int | None = None,
        timeout_sec: int = 20,
    ) -> list[TelegramUpdate]:
        self.get_updates_calls.append({"offset": offset, "timeout_sec": timeout_sec})
        if not self.batches:
            return []
        nxt = self.batches.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt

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


class FakePrDelivery:
    def __init__(self, pr_url: str = "https://github.com/org/repo/pull/77") -> None:
        self.pr_url = pr_url
        self.calls: list[dict[str, Any]] = []

    def deliver_pr(
        self,
        *,
        worktree_path: Path,
        branch_name: str,
        title: str,
        body: str,
        delivery_config: DeliveryConfig,
        draft: bool,
        auto_merge: bool,
        existing_pr_url: str | None = None,
        merge_authorization: Any = None,
        require_explicit_merge_authorization: bool = False,
        **_governance: object,
    ) -> PrDeliveryResult:
        _ = (merge_authorization, require_explicit_merge_authorization)
        self.calls.append(
            {
                "worktree_path": worktree_path,
                "branch_name": branch_name,
                "draft": draft,
                "auto_merge": auto_merge,
                "existing_pr_url": existing_pr_url,
            }
        )
        return PrDeliveryResult(
            branch_name=branch_name,
            pr_url=self.pr_url,
            draft=draft,
            merged=auto_merge and not draft,
            action="pr_ready" if not draft else "draft_created",
        )


class FakeAgentRunner:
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


def _make_config(
    tmp_path: Path,
    *,
    delivery: DeliveryConfig | None = None,
) -> FactoryConfig:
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
        roles={"builder": RoleRoutingConfig(runner="fake-builder", model="m1")},
        stages=(
            PipelineStageConfig(id="build", kind=StageKind.AGENT, role="builder"),
            PipelineStageConfig(id="risk_gate", kind=StageKind.GATE),
        ),
        timeouts=TimeoutConfig(agent_timeout_sec=30, command_timeout_sec=30),
        risk_policy=RiskPolicyConfig(),
        delivery=delivery or DeliveryConfig(enabled=True),
    )


def _build_bot_stack(
    tmp_path: Path,
    *,
    repo_aliases: dict[str, Path] | None = None,
    default_repo: Path | None = None,
    allowed_chat_ids: list[int] | tuple[int, ...] = (1001,),
    scripted_batches: list[list[TelegramUpdate] | Exception] | None = None,
    cfg: FactoryConfig | None = None,
    config_resolver: Callable[[Path], FactoryConfig] | None = None,
) -> tuple[TelegramBotService, FakeTelegramClient, SqliteTaskStore, SddPipelineOrchestrator]:
    effective_cfg = cfg or _make_config(tmp_path)
    store = SqliteTaskStore(effective_cfg.db_path)
    store.initialize()

    call_count = 0

    def _run_builder(req: RunRequest) -> RunResult:
        nonlocal call_count
        call_count += 1
        target = req.workspace_dir / "AGENTS.md"
        existing = target.read_text(encoding="utf-8") if target.exists() else ""
        target.write_text(f"{existing}# changed {call_count}\n", encoding="utf-8")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok")

    registry = RunnerRegistry()
    registry.register("fake-builder", FakeAgentRunner("fake-builder", _run_builder))
    pr_delivery = FakePrDelivery()
    orch = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(effective_cfg.worktree_base_dir),
        runner_registry=registry,
        checker=SubprocessChecker(),
        pr_delivery=pr_delivery,
    )
    client = FakeTelegramClient(scripted_batches=scripted_batches)
    bot = TelegramBotService(
        client=client,
        store=store,
        orchestrator=orch,
        config_resolver=config_resolver or (lambda _repo: effective_cfg),
        allowed_chat_ids=allowed_chat_ids,
        repo_aliases=repo_aliases,
        default_repo=default_repo,
    )
    return bot, client, store, orch


def test_bot_service_rejects_empty_allowed_chat_ids(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="allowed_chat_ids"):
        _build_bot_stack(tmp_path, allowed_chat_ids=())


def test_bot_service_ignores_unauthorized_chats_silently(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    updates = [
        TelegramUpdate(update_id=1, chat_id=9999, text="/run alpha Hack"),
        TelegramUpdate(
            update_id=2,
            chat_id=8888,
            callback_query_id="cb-unauth",
            callback_data="approve:t-1",
        ),
    ]
    bot, client, store, _orch = _build_bot_stack(
        tmp_path,
        repo_aliases={"alpha": repo},
        allowed_chat_ids=(1001,),
        scripted_batches=[updates],
    )

    summary = bot.poll_once()
    assert summary.unauthorized_ignored == 2
    assert summary.commands_executed == 0
    assert summary.callbacks_executed == 0
    assert summary.last_update_id == 2
    assert client.sent_messages == []
    assert client.callback_answers == []
    assert store.list_tasks() == []


def test_bot_service_commands_help_run_status_logs_approve_feedback_cancel(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "alpha-repo"
    _init_git_repo(repo)
    cfg = _make_config(tmp_path)

    updates = [
        TelegramUpdate(update_id=10, chat_id=1001, text="/help"),
        TelegramUpdate(update_id=11, chat_id=1001, text="/run alpha Add endpoint"),
        TelegramUpdate(update_id=12, chat_id=1001, text="/run /tmp/arbitrary-repo Hack"),
        TelegramUpdate(update_id=13, chat_id=1001, text="/status 5"),
    ]
    bot, client, store, orch = _build_bot_stack(
        tmp_path,
        repo_aliases={"alpha": repo},
        default_repo=None,
        allowed_chat_ids=(1001,),
        scripted_batches=[updates],
        cfg=cfg,
    )

    summary = bot.poll_once()
    assert summary.commands_executed == 3
    assert summary.errors == 1  # /run /tmp/arbitrary-repo rejected
    assert "alpha" in client.sent_messages[0]["text"]
    assert "Enqueued" in client.sent_messages[1]["text"]
    assert "Error:" in client.sent_messages[2]["text"]

    tasks = store.list_tasks()
    assert len(tasks) == 1
    task_id = tasks[0].task_id
    assert task_id in client.sent_messages[3]["text"]

    # Run task to AWAITING_APPROVAL (touches AGENTS.md -> HIGH_RISK -> Draft PR)
    awaiting = orch.run_task(task_id, repo, cfg)
    assert awaiting.status == TaskStatus.AWAITING_APPROVAL
    assert awaiting.pr_url == "https://github.com/org/repo/pull/77"

    # Test /logs and /feedback and /approve and /cancel via second poll
    t2 = orch.enqueue_task(repo, "Second task", cfg, task_id="t-cancel")
    client.sent_messages.clear()
    client.batches.append(
        [
            TelegramUpdate(update_id=14, chat_id=1001, text=f"/logs {task_id}"),
            TelegramUpdate(
                update_id=15, chat_id=1001, text=f"/feedback {task_id} Please add tests"
            ),
            TelegramUpdate(
                update_id=16, chat_id=1001, text=f"/cancel {t2.task_id} No longer needed"
            ),
        ]
    )
    s2 = bot.poll_once(offset=14)
    assert s2.commands_executed == 3
    assert "risk_gate" in client.sent_messages[0]["text"]
    requeued = store.get_task(task_id)
    assert requeued is not None and requeued.status == TaskStatus.QUEUED
    cancelled = store.get_task(t2.task_id)
    assert cancelled is not None and cancelled.status == TaskStatus.CANCELLED

    # Re-run task_id to AWAITING_APPROVAL, then /approve via text command
    orch.run_task(task_id, repo, cfg)
    client.sent_messages.clear()
    client.batches.append(
        [TelegramUpdate(update_id=17, chat_id=1001, text=f"/approve {task_id} ok")]
    )
    bot.poll_once(offset=17)
    completed = store.get_task(task_id)
    assert completed is not None and completed.status == TaskStatus.COMPLETED
    assert "https://github.com/org/repo/pull/77" in client.sent_messages[0]["text"]


def test_bot_service_callbacks_and_two_step_feedback_and_abort(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    cfg = _make_config(tmp_path)
    bot, client, store, orch = _build_bot_stack(
        tmp_path,
        repo_aliases={"main": repo},
        default_repo=repo,
        allowed_chat_ids=(1001,),
        cfg=cfg,
    )

    t1 = orch.enqueue_task(repo, "Task approve cb", cfg, task_id="t-cb-1")
    orch.run_task(t1.task_id, repo, cfg)

    t2 = orch.enqueue_task(repo, "Task feedback cb", cfg, task_id="t-cb-2")
    orch.run_task(t2.task_id, repo, cfg)

    t3 = orch.enqueue_task(repo, "Task cancel cb", cfg, task_id="t-cb-3")

    # 1. feedback:<id> -> /abort cancels pending feedback
    # 2. feedback:<id> -> free text applies feedback
    # 3. approve:<id> approves and promotes PR
    # 4. cancel:<id> cancels task
    client.batches.append(
        [
            TelegramUpdate(
                update_id=1,
                chat_id=1001,
                callback_query_id="cb-1",
                callback_data=f"feedback:{t2.task_id}",
            ),
            TelegramUpdate(update_id=2, chat_id=1001, text="/abort"),
            TelegramUpdate(
                update_id=3,
                chat_id=1001,
                callback_query_id="cb-2",
                callback_data=f"feedback:{t2.task_id}",
            ),
            TelegramUpdate(update_id=4, chat_id=1001, text="Refactor helper function"),
            TelegramUpdate(
                update_id=5,
                chat_id=1001,
                callback_query_id="cb-3",
                callback_data=f"approve:{t1.task_id}",
            ),
            TelegramUpdate(
                update_id=6,
                chat_id=1001,
                callback_query_id="cb-4",
                callback_data=f"cancel:{t3.task_id}",
            ),
        ]
    )

    summary = bot.poll_once()
    assert summary.callbacks_executed == 4
    assert summary.commands_executed == 2  # /abort + free-text feedback
    assert len(client.callback_answers) == 4

    assert store.get_task(t1.task_id).status == TaskStatus.COMPLETED  # type: ignore[union-attr]
    assert store.get_task(t2.task_id).status == TaskStatus.QUEUED  # type: ignore[union-attr]
    assert store.get_task(t3.task_id).status == TaskStatus.CANCELLED  # type: ignore[union-attr]


@pytest.mark.parametrize(
    "resolver_error",
    [OSError("repo inaccessible"), RuntimeError("corrupt factory.yaml")],
    ids=["oserror", "runtime-error"],
)
def test_cancel_command_and_callback_cancel_succeed_when_config_resolution_fails(
    tmp_path: Path, resolver_error: Exception
) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    cfg = _make_config(tmp_path)

    def _broken_resolver(_repo: Path) -> FactoryConfig:
        raise resolver_error

    bot, client, store, orch = _build_bot_stack(
        tmp_path,
        repo_aliases={"main": repo},
        default_repo=repo,
        allowed_chat_ids=(1001,),
        cfg=cfg,
        config_resolver=_broken_resolver,
    )
    t_text = orch.enqueue_task(repo, "Cancel text", cfg, task_id="t-cancel-text")
    t_cb = orch.enqueue_task(repo, "Cancel callback", cfg, task_id="t-cancel-cb")
    client.batches.append(
        [
            TelegramUpdate(update_id=1, chat_id=1001, text=f"/cancel {t_text.task_id} Stop"),
            TelegramUpdate(
                update_id=2,
                chat_id=1001,
                callback_query_id="cb-cancel",
                callback_data=f"cancel:{t_cb.task_id}",
            ),
        ]
    )

    summary = bot.poll_once()

    assert summary.errors == 0
    assert summary.commands_executed == 1
    assert summary.callbacks_executed == 1
    assert store.get_task(t_text.task_id).status == TaskStatus.CANCELLED  # type: ignore[union-attr]
    assert store.get_task(t_cb.task_id).status == TaskStatus.CANCELLED  # type: ignore[union-attr]
    assert any(t_text.task_id in msg["text"] for msg in client.sent_messages)
    assert any(
        callback["text"] == f"Cancelled {t_cb.task_id}"
        for callback in client.callback_answers
    )


def test_bot_service_run_loop_offset_backoff_and_stop(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    bot, client, _store, _orch = _build_bot_stack(
        tmp_path,
        default_repo=repo,
        allowed_chat_ids=(1001,),
        scripted_batches=[
            [TelegramUpdate(update_id=50, chat_id=1001, text="/run My default task")],
            TelegramApiError("temporary network glitch"),
            [TelegramUpdate(update_id=51, chat_id=1001, text="/status")],
        ],
    )
    sleeps: list[float] = []
    summary = bot.run_loop(
        max_cycles=3,
        error_backoff_sec=1.5,
        sleep_fn=sleeps.append,
    )
    assert summary.cycles == 3
    assert summary.commands_executed == 2
    assert summary.errors == 1
    assert summary.last_update_id == 51
    assert sleeps == [1.5]
    assert [c["offset"] for c in client.get_updates_calls] == [None, 51, 51]


@contextmanager
def _local_telegram_server() -> Iterator[
    tuple[str, list[tuple[str, dict[str, Any]]], dict[str, Any]]
]:
    requests: list[tuple[str, dict[str, Any]]] = []
    state: dict[str, Any] = {"updates": []}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            _ = (format, args)

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8") if length else "{}"
            payload = json.loads(raw)
            requests.append((self.path, payload))
            if self.path.endswith("/getUpdates"):
                body = {"ok": True, "result": state["updates"]}
            elif self.path.endswith("/sendMessage"):
                body = {"ok": True, "result": {"message_id": 1}}
            else:
                body = {"ok": True, "result": True}
            encoded = json.dumps(body).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        host, port = server.server_address
        yield f"http://{host}:{port}", requests, state
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def _write_executable(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
    path.chmod(0o755)


def test_cli_telegram_and_worker_fail_closed_when_missing_token_or_chat_ids(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    (repo / "factory.yaml").write_text("telegram:\n  allowed_chat_ids: []\n", encoding="utf-8")
    monkeypatch.delenv("COMPASS_TELEGRAM_BOT_TOKEN", raising=False)

    res_tg = runner.invoke(app, ["telegram", "--repo", str(repo), "--once"])
    assert res_tg.exit_code == 1

    res_worker = runner.invoke(
        app, ["worker", "--repo", str(repo), "--once", "--telegram-notify"]
    )
    assert res_worker.exit_code == 1

    # With allowed_chat_ids set but missing env token -> still fail-closed exit code 1
    (repo / "factory.yaml").write_text("telegram:\n  allowed_chat_ids: [1001]\n", encoding="utf-8")
    res_tg2 = runner.invoke(app, ["telegram", "--repo", str(repo), "--once"])
    assert res_tg2.exit_code == 1


def test_cli_telegram_once_json_and_run_pr_and_worker_telegram_notify(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    remote_bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", str(remote_bare)], check=True, capture_output=True)

    repo = tmp_path / "repo"
    _init_git_repo(repo)
    subprocess.run(
        ["git", "remote", "add", "origin", str(remote_bare)],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "push", "-u", "origin", "main"],
        cwd=repo,
        check=True,
        capture_output=True,
    )

    bin_dir = tmp_path / "bin"
    _write_executable(
        bin_dir / "agy",
        """
import json, sys
from pathlib import Path
prompt = sys.argv[2] if len(sys.argv) > 2 else ""
if "Stage: build" in prompt:
    Path("feature_cli.py").write_text("VAL = 1\\n", encoding="utf-8")
print(json.dumps({"output": "ok"}))
""",
    )
    _write_executable(
        bin_dir / "opencode",
        """
import json
print(json.dumps({"output": "VERDICT: APPROVED"}))
""",
    )
    _write_executable(
        bin_dir / "gh",
        """
import sys
args = sys.argv[1:]
if args[:2] == ["pr", "view"]:
    sys.exit(1)
if args[:2] == ["pr", "create"]:
    print("https://github.com/org/repo/pull/505")
    sys.exit(0)
sys.exit(0)
""",
    )
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setenv("COMPASS_TELEGRAM_BOT_TOKEN", "777:CLI_TEST_TOKEN")

    db_path = tmp_path / "factory.db"
    with _local_telegram_server() as (base_url, requests, tg_state):
        (repo / "factory.yaml").write_text(
            f"""
commands:
  test_cmd: "N/A"
  lint_cmd: "N/A"
  e2e_cmd: "N/A"
stage_overrides:
  spec:
    enabled: false
  check:
    enabled: false
  code_audit:
    enabled: false
  consolidate:
    enabled: false
telegram:
  enabled: true
  allowed_chat_ids: [1001]
  api_base_url: "{base_url}"
  default_repo: "{repo}"
  repos:
    demo: "{repo}"
""",
            encoding="utf-8",
        )

        # 1. factory run --pr --json: local bare remote is unnormalizable, so merge governance
        #    must fail closed and pause in AWAITING_APPROVAL after opening the PR.
        run_res = runner.invoke(
            app,
            [
                "run",
                "--repo",
                str(repo),
                "--db",
                str(db_path),
                "--task",
                "CLI PR delivery",
                "--pr",
                "--json",
            ],
        )
        assert run_res.exit_code == 0, run_res.output
        payload = json.loads(run_res.output)
        assert payload["status"] == "AWAITING_APPROVAL"
        assert payload["pr_url"] == "https://github.com/org/repo/pull/505"

        # 2. factory telegram --once --json enqueues a task via /run demo
        tg_state["updates"] = [
            {
                "update_id": 900,
                "message": {
                    "message_id": 1,
                    "chat": {"id": 1001},
                    "text": "/run demo Remote queued task",
                },
            }
        ]
        tg_res = runner.invoke(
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
        assert tg_res.exit_code == 0, tg_res.output
        tg_summary = json.loads(tg_res.output)
        assert tg_summary["commands_executed"] == 1
        assert any(path.endswith("/sendMessage") for path, _ in requests)

        # 3. factory worker --once --telegram-notify processes task & sends Telegram notify
        requests.clear()
        events_file = tmp_path / "events.jsonl"
        trusted = tmp_path / "trusted.yaml"
        trusted.write_text("budget: {max_order_calls: 20, max_month_calls: 100}")
        worker_res = runner.invoke(
            app,
            [
                "worker",
                "--global-config",
                str(trusted),
                "--repo",
                str(repo),
                "--db",
                str(db_path),
                "--once",
                "--telegram-notify",
                "--events-file",
                str(events_file),
                "--json",
            ],
        )
        assert worker_res.exit_code == 0, worker_res.output
        worker_summary = json.loads(worker_res.output)
        assert worker_summary["processed_tasks"] == 1
        assert worker_summary["awaiting_approval_tasks"] == 1
        assert any(path.endswith("/sendMessage") for path, _ in requests)
        assert events_file.is_file()
        assert len(events_file.read_text(encoding="utf-8").splitlines()) >= 1
