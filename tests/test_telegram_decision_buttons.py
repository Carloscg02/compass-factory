"""TDD tests for Telegram 1-touch decision buttons, decide: callbacks, and /decide command."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any

from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.notifiers import TelegramNotifier
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.core.decision_gate import serialize_human_decision
from compass_factory.core.fsm import DEFAULT_PIPELINE_STAGES
from compass_factory.core.models import (
    FactoryConfig,
    HumanDecisionPrompt,
    NotificationEvent,
    PipelineStageConfig,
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


class FakeTelegramClient:
    """In-memory TelegramClientPort recording outbound messages and callback answers."""

    def __init__(self, batches: list[list[TelegramUpdate]] | None = None) -> None:
        self.batches = list(batches or [])
        self.sent_messages: list[dict[str, Any]] = []
        self.callback_answers: list[dict[str, Any]] = []

    def get_updates(
        self,
        *,
        offset: int | None = None,
        timeout_sec: int = 20,
    ) -> list[TelegramUpdate]:
        _ = (offset, timeout_sec)
        if not self.batches:
            return []
        return self.batches.pop(0)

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
    (repo_path / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Init"], cwd=repo_path, check=True, capture_output=True)


def _make_config(tmp_path: Path) -> FactoryConfig:
    stages = tuple(
        PipelineStageConfig(
            id="check",
            kind=StageKind.COMMAND,
            enabled=True,
            commands=("test_cmd",),
            on_failure_goto="build",
        )
        if s.id == "check"
        else s
        for s in DEFAULT_PIPELINE_STAGES
    )
    return FactoryConfig(
        db_path=tmp_path / "factory.db",
        worktree_base_dir=tmp_path / "worktrees",
        brain_path=None,
        commands=VerificationCommands(
            worktree_setup_cmd="N/A",
            test_cmd=f'"{sys.executable}" -c "import app; assert app.VALUE == 1"',
            lint_cmd="N/A",
            e2e_cmd="N/A",
        ),
        roles={
            "spec_writer": RoleRoutingConfig(runner="fake", model="m"),
            "builder": RoleRoutingConfig(runner="fake", model="m"),
            "auditor": RoleRoutingConfig(runner="fake", model="m"),
        },
        stages=stages,
        timeouts=TimeoutConfig(agent_timeout_sec=30, command_timeout_sec=30),
    )


def test_telegram_notifier_two_row_decision_keyboard_and_legacy_fallback() -> None:
    client = FakeTelegramClient()
    notifier = TelegramNotifier(client, chat_ids=(1001,))

    event_with_options = NotificationEvent(
        event_type="task_awaiting_approval",
        task_id="task-1234567890",
        repo_path="/tmp/repo",
        title="Cache architecture",
        status=TaskStatus.AWAITING_APPROVAL,
        stage_id="spec",
        total_cost_usd=0.02,
        message="Elige opción",
        created_at="2026-01-01T00:00:00+00:00",
        decision_options=("SQLite", "Redis", "Skip"),
    )
    notifier.notify(event_with_options)

    kb = client.sent_messages[0]["inline_keyboard"]
    assert len(kb) == 2
    assert [btn.text for btn in kb[0]] == ["1️⃣ Opción 1", "2️⃣ Opción 2", "3️⃣ Opción 3"]
    assert [btn.callback_data for btn in kb[0]] == [
        "decide:1:task-1234567890",
        "decide:2:task-1234567890",
        "decide:3:task-1234567890",
    ]
    assert all(len(btn.callback_data.encode("utf-8")) <= 64 for row in kb for btn in row)
    assert [btn.text for btn in kb[1]] == [
        "✅ Aprobar recomendada",
        "💬 Responder",
        "❌ Cancelar",
    ]
    assert [btn.callback_data for btn in kb[1]] == [
        "approve:task-1234567890",
        "feedback:task-1234567890",
        "cancel:task-1234567890",
    ]

    # Empty decision_options preserves classic 1-row keyboard from Spec 05
    legacy_event = NotificationEvent(
        event_type="task_awaiting_approval",
        task_id="task-legacy",
        repo_path="/tmp/repo",
        title="Risk gate",
        status=TaskStatus.AWAITING_APPROVAL,
        stage_id="risk_gate",
        total_cost_usd=0.05,
        message="High risk",
        created_at="2026-01-01T00:00:00+00:00",
    )
    notifier.notify(legacy_event)
    legacy_kb = client.sent_messages[1]["inline_keyboard"]
    assert len(legacy_kb) == 1
    assert [btn.text for btn in legacy_kb[0]] == ["✅ Aprobar", "💬 Feedback", "❌ Cancelar"]


def test_telegram_bot_handles_decide_callback_command_errors_and_allowlist(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    cfg = _make_config(tmp_path)

    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    registry = RunnerRegistry()

    class _NoopRunner:
        name = "fake"

        def run(self, request: RunRequest) -> RunResult:
            _ = request
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok")

    registry.register("fake", _NoopRunner())
    orchestrator = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(cfg.worktree_base_dir),
        runner_registry=registry,
        checker=SubprocessChecker(),
    )

    payload = serialize_human_decision(
        HumanDecisionPrompt(
            summary="Elige backend",
            affected_adrs=("ADR-0001",),
            options=("SQLite WAL", "Redis"),
        )
    )
    store.create_task("task-cb", str(repo), "Test callback", initial_stage="spec")
    store.transition_task("task-cb", TaskStatus.RUNNING, current_stage="spec")
    store.transition_task(
        "task-cb",
        TaskStatus.AWAITING_APPROVAL,
        current_stage="spec",
        pending_decision_json=payload,
    )

    store.create_task("task-cmd", str(repo), "Test command", initial_stage="spec")
    store.transition_task("task-cmd", TaskStatus.RUNNING, current_stage="spec")
    store.transition_task(
        "task-cmd",
        TaskStatus.AWAITING_APPROVAL,
        current_stage="spec",
        pending_decision_json=payload,
    )

    client = FakeTelegramClient(
        batches=[
            [
                # Unauthorized chat must be ignored
                TelegramUpdate(
                    update_id=1,
                    chat_id=9999,
                    callback_query_id="cb-unauth",
                    callback_data="decide:1:task-cb",
                ),
                # Invalid option index -> error message
                TelegramUpdate(
                    update_id=2,
                    chat_id=1001,
                    callback_query_id="cb-bad",
                    callback_data="decide:3:task-cb",
                ),
                # Valid 1-touch callback
                TelegramUpdate(
                    update_id=3,
                    chat_id=1001,
                    callback_query_id="cb-ok",
                    callback_data="decide:2:task-cb",
                ),
                # Valid /decide command
                TelegramUpdate(
                    update_id=4,
                    chat_id=1001,
                    text="/decide task-cmd 1",
                ),
                # /help mentions /decide
                TelegramUpdate(
                    update_id=5,
                    chat_id=1001,
                    text="/help",
                ),
            ]
        ]
    )

    bot = TelegramBotService(
        client=client,
        store=store,
        orchestrator=orchestrator,
        config_resolver=lambda _p: cfg,
        allowed_chat_ids=(1001,),
    )
    summary = bot.poll_once()
    assert summary.unauthorized_ignored == 1
    assert summary.callbacks_executed == 1
    assert summary.commands_executed == 2
    assert summary.errors == 1

    cb_task = store.get_task("task-cb")
    assert cb_task is not None
    assert cb_task.status == TaskStatus.QUEUED
    assert cb_task.pending_decision_json is None
    cb_steps = store.list_step_runs("task-cb")
    assert cb_steps[-1].summary == "Human decision selected (Option 2): Redis"

    cmd_task = store.get_task("task-cmd")
    assert cmd_task is not None
    assert cmd_task.status == TaskStatus.QUEUED
    assert cmd_task.pending_decision_json is None
    cmd_steps = store.list_step_runs("task-cmd")
    assert cmd_steps[-1].summary == "Human decision selected (Option 1): SQLite WAL"

    texts = [msg["text"] for msg in client.sent_messages]
    assert any("Error:" in text and "out of range" in text for text in texts)
    assert any("/decide" in text for text in texts)


def test_telegram_notifier_formats_decision_card_header() -> None:
    client = FakeTelegramClient()
    notifier = TelegramNotifier(client, chat_ids=(1001,))
    notifier.notify(
        NotificationEvent(
            event_type="task_awaiting_approval",
            task_id="task-dec99",
            repo_path="/tmp/sandbox",
            title="Persist history",
            status=TaskStatus.AWAITING_APPROVAL,
            stage_id="spec",
            total_cost_usd=0.0,
            message="Elige almacenamiento.\n\nOpciones:\n1. SQLite\n2. JSON",
            created_at="2026-12-01T00:00:00+00:00",
            decision_options=("SQLite", "JSON"),
        )
    )
    sent = client.sent_messages[0]["text"]
    assert "⏸️ Decisión requerida · sandbox" in sent
    assert "[task_awaiting_approval]" not in sent
    assert "Status: AWAITING_APPROVAL" not in sent
    assert "task-dec99" in sent
