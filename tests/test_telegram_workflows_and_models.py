from __future__ import annotations

from pathlib import Path

from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.adapters.workflow_loader import FileWorkflowLoader
from compass_factory.core.models import (
    FactoryConfig,
    ModelPresetConfig,
    RoleRoutingConfig,
    RunRequest,
    RunResult,
    RunStatus,
    StepRunInput,
    TaskStatus,
    TelegramInlineButton,
    TelegramUpdate,
    VerificationCommands,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.core.registry import RunnerRegistry
from compass_factory.core.telegram_bot import TelegramBotService


class FakeTelegramClient:
    def __init__(self, updates: list[TelegramUpdate]) -> None:
        self._updates = list(updates)
        self.sent_messages: list[tuple[int, str, tuple[tuple[TelegramInlineButton, ...], ...]]] = []
        self.callback_answers: list[tuple[str, str | None]] = []

    def get_updates(
        self,
        *,
        offset: int | None = None,
        timeout_sec: int = 20,
    ) -> list[TelegramUpdate]:
        batch = list(self._updates)
        self._updates.clear()
        return batch

    def send_message(
        self,
        chat_id: int,
        text: str,
        *,
        inline_keyboard: tuple[tuple[TelegramInlineButton, ...], ...] = (),
    ) -> None:
        self.sent_messages.append((chat_id, text, inline_keyboard))

    def answer_callback_query(
        self,
        callback_query_id: str,
        *,
        text: str | None = None,
    ) -> None:
        self.callback_answers.append((callback_query_id, text))


class DummyRunner:
    def __init__(self, name: str) -> None:
        self.name = name

    def run(self, request: RunRequest) -> RunResult:
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok")


def _make_service(tmp_path: Path, updates: list[TelegramUpdate]) -> tuple[
    FakeTelegramClient,
    SqliteTaskStore,
    TelegramBotService,
    Path,
]:
    repo = tmp_path / "demo"
    (repo / "workflows").mkdir(parents=True)
    (repo / "workflows" / "fast.yaml").write_text(
        """
name: fast
description: Fast custom flow
stages:
  - id: patch
    kind: agent
    role: builder
  - id: risk_gate
    kind: gate
    read_only: true
""",
        encoding="utf-8",
    )

    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()

    registry = RunnerRegistry()
    registry.register("agy", DummyRunner("agy"))
    registry.register("opencode", DummyRunner("opencode"))

    wf_loader = FileWorkflowLoader()
    cfg = FactoryConfig(
        db_path=tmp_path / "factory.db",
        worktree_base_dir=tmp_path / ".worktrees",
        brain_path=None,
        commands=VerificationCommands(),
        roles={
            "spec_writer": RoleRoutingConfig("agy", "gemini-2.5-pro"),
            "builder": RoleRoutingConfig("agy", "claude-sonnet"),
            "auditor": RoleRoutingConfig("opencode", "default"),
        },
        stages=wf_loader.load("sdd").stages,
        workflow="sdd",
        active_preset="balanced",
        presets={
            "cheap": ModelPresetConfig(
                name="cheap",
                description="Free tier models",
                roles={
                    "spec_writer": RoleRoutingConfig("opencode", "opencode/deepseek:free"),
                    "builder": RoleRoutingConfig("opencode", "opencode/qwen:free"),
                },
            ),
            "balanced": ModelPresetConfig(
                name="balanced",
                description="Balanced cost/quality",
                roles={
                    "builder": RoleRoutingConfig("agy", "claude-sonnet"),
                },
            ),
        },
        model_catalog={
            "agy": ("gemini-2.5-pro", "claude-sonnet"),
            "opencode": ("opencode/deepseek:free", "opencode/qwen:free"),
        },
    )

    orchestrator = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(tmp_path / ".worktrees"),
        runner_registry=registry,
        checker=SubprocessChecker(),
        workflow_loader=wf_loader,
    )
    client = FakeTelegramClient(updates)
    service = TelegramBotService(
        client=client,
        store=store,
        orchestrator=orchestrator,
        config_resolver=lambda _p: cfg,
        allowed_chat_ids=[100],
        repo_aliases={"demo": repo},
        default_repo=repo,
        workflow_loader=wf_loader,
    )
    return client, store, service, repo


def test_telegram_workflows_metrics_models_and_preset_commands(tmp_path: Path) -> None:
    updates = [
        TelegramUpdate(update_id=1, chat_id=999, text="/workflows"),
        TelegramUpdate(update_id=2, chat_id=100, text="/help"),
        TelegramUpdate(update_id=3, chat_id=100, text="/workflows"),
        TelegramUpdate(update_id=4, chat_id=100, text="/models"),
        TelegramUpdate(
            update_id=5,
            chat_id=100,
            text="/models set builder opencode opencode/deepseek:v4",
        ),
        TelegramUpdate(update_id=6, chat_id=100, text="/models set builder bogus badmodel"),
        TelegramUpdate(update_id=7, chat_id=100, text="/preset"),
        TelegramUpdate(update_id=8, chat_id=100, text="/preset cheap"),
        TelegramUpdate(
            update_id=9,
            chat_id=100,
            callback_query_id="cb-1",
            callback_data="preset:__clear__",
        ),
        TelegramUpdate(
            update_id=10,
            chat_id=100,
            callback_query_id="cb-2",
            callback_data="preset:cheap",
        ),
    ]
    client, store, service, _repo = _make_service(tmp_path, updates)

    # Seed metrics data
    store.create_task("m-1", "/repo", "Task 1", initial_stage="explore", workflow_name="odd")
    store.transition_task("m-1", TaskStatus.RUNNING)
    store.record_step_run(
        "m-1",
        StepRunInput(stage_id="explore", duration_sec=4.0, cost_usd=0.25),
    )
    store.transition_task("m-1", TaskStatus.COMPLETED)

    summary = service.poll_once()
    assert summary.unauthorized_ignored == 1
    assert summary.commands_executed == 6
    assert summary.callbacks_executed == 2
    assert summary.errors == 1

    texts = [m[1] for m in client.sent_messages]
    assert "/workflows" in texts[0]
    assert "/models" in texts[0]
    assert "/preset" in texts[0]
    assert "sdd" in texts[1] and "odd" in texts[1] and "fast" in texts[1]
    assert "agy" in texts[2] and "opencode" in texts[2]
    assert "builder" in texts[3] and "opencode/deepseek:v4" in texts[3]
    assert "Error:" in texts[4]

    # /preset returned inline buttons
    preset_kb = client.sent_messages[5][2]
    flat_callbacks = {btn.callback_data for row in preset_kb for btn in row}
    assert {"preset:cheap", "preset:balanced", "preset:__clear__"}.issubset(flat_callbacks)

    # Callback cleared then set 'cheap'
    assert store.get_runtime_setting("global", "active_preset") == '"cheap"'

    # Test /metrics and /models reset
    client._updates.extend(
        [
            TelegramUpdate(update_id=11, chat_id=100, text="/metrics odd"),
            TelegramUpdate(update_id=12, chat_id=100, text="/models reset builder"),
            TelegramUpdate(update_id=13, chat_id=100, text="/preset reset"),
        ]
    )
    client.sent_messages.clear()
    summary2 = service.poll_once()
    assert summary2.commands_executed == 3
    assert "odd" in client.sent_messages[0][1]
    assert "0.2500" in client.sent_messages[0][1]
    assert store.get_runtime_setting("global", "role_overrides") is None
    assert store.get_runtime_setting("global", "active_preset") is None


def test_telegram_run_flags_and_status_logs_visibility(tmp_path: Path) -> None:
    updates = [
        TelegramUpdate(
            update_id=1,
            chat_id=100,
            text=(
                "/run demo --workflow odd --preset cheap "
                "--model builder=opencode:deepseek:v4 Fix webhook retry"
            ),
        ),
        TelegramUpdate(update_id=2, chat_id=100, text="/status"),
    ]
    client, store, service, _repo = _make_service(tmp_path, updates)
    summary = service.poll_once()
    assert summary.commands_executed == 2
    assert summary.errors == 0

    tasks = store.list_tasks()
    assert len(tasks) == 1
    task = tasks[0]
    assert task.workflow_name == "odd"
    assert task.current_stage == "explore"
    assert task.model_preset == "cheap"
    assert task.title == "Fix webhook retry"
    assert "deepseek:v4" in (task.role_overrides_json or "")

    assert "odd" in client.sent_messages[0][1]
    assert "odd" in client.sent_messages[1][1]

    client._updates.append(
        TelegramUpdate(update_id=3, chat_id=100, text=f"/logs {task.task_id}")
    )
    client.sent_messages.clear()
    service.poll_once()
    logs_text = client.sent_messages[0][1]
    assert "Workflow: odd" in logs_text
    assert "Preset: cheap" in logs_text
