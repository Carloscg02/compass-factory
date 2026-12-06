"""TDD tests for claude and codex support across CascadeConfigLoader, CLI, and Telegram."""

from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from compass_factory.adapters.config_loader import CascadeConfigLoader
from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.runner_factory import build_default_runner_registry
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.adapters.workflow_loader import FileWorkflowLoader
from compass_factory.cli import app
from compass_factory.core.models import (
    TelegramInlineButton,
    TelegramUpdate,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.core.telegram_bot import TelegramBotService

cli_runner = CliRunner()


class _FakeTelegramClient:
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


def _create_repo_with_extra_runners(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "factory.yaml").write_text(
        """
roles:
  spec_writer:
    runner: claude
    model: claude-sonnet-4-5
  builder:
    runner: codex
    model: gpt-5-codex
  auditor:
    runner: claude
    model: claude-opus-4
presets:
  claude_heavy:
    description: Claude spec and audit with Codex builder
    roles:
      spec_writer:
        runner: claude
        model: claude-opus-4
      builder:
        runner: codex
        model: gpt-5-codex
model_catalog:
  claude:
    - claude-sonnet-4-5
    - claude-opus-4
  codex:
    - gpt-5-codex
    - o4-mini
""",
        encoding="utf-8",
    )
    return repo


def test_cascade_config_and_cli_models_support_claude_and_codex(tmp_path: Path) -> None:
    repo = _create_repo_with_extra_runners(tmp_path)
    db_path = tmp_path / "factory.db"

    cfg = CascadeConfigLoader().load(repo_path=repo)
    assert cfg.roles["spec_writer"].runner == "claude"
    assert cfg.roles["spec_writer"].model == "claude-sonnet-4-5"
    assert cfg.roles["builder"].runner == "codex"
    assert cfg.roles["builder"].model == "gpt-5-codex"
    assert cfg.presets["claude_heavy"].roles["spec_writer"].runner == "claude"
    assert cfg.model_catalog["claude"] == ("claude-sonnet-4-5", "claude-opus-4")
    assert cfg.model_catalog["codex"] == ("gpt-5-codex", "o4-mini")

    inspect_res = cli_runner.invoke(
        app, ["models", "--repo", str(repo), "--db", str(db_path), "--json"]
    )
    assert inspect_res.exit_code == 0, inspect_res.output
    payload = json.loads(inspect_res.stdout)
    assert payload["registered_runners"] == ["agy", "claude", "codex", "opencode"]
    assert payload["model_catalog"]["claude"] == ["claude-sonnet-4-5", "claude-opus-4"]
    assert payload["model_catalog"]["codex"] == ["gpt-5-codex", "o4-mini"]

    set_res = cli_runner.invoke(
        app,
        [
            "models",
            "--repo",
            str(repo),
            "--db",
            str(db_path),
            "--set",
            "builder=claude:claude-sonnet-4-5",
            "--set",
            "auditor=codex:gpt-5-codex",
            "--json",
        ],
    )
    assert set_res.exit_code == 0, set_res.output
    set_payload = json.loads(set_res.stdout)
    assert set_payload["roles"]["builder"]["runner"] == "claude"
    assert set_payload["roles"]["builder"]["model"] == "claude-sonnet-4-5"
    assert set_payload["roles"]["auditor"]["runner"] == "codex"
    assert set_payload["roles"]["auditor"]["model"] == "gpt-5-codex"

    bad_res = cli_runner.invoke(
        app,
        [
            "models",
            "--repo",
            str(repo),
            "--db",
            str(db_path),
            "--set",
            "builder=nonexistent:model",
        ],
    )
    assert bad_res.exit_code != 0


def test_telegram_models_lists_and_sets_claude_and_codex(tmp_path: Path) -> None:
    repo = _create_repo_with_extra_runners(tmp_path)
    cfg = CascadeConfigLoader().load(repo_path=repo)
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()

    registry = build_default_runner_registry()
    orchestrator = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(tmp_path / ".worktrees"),
        runner_registry=registry,
        checker=SubprocessChecker(),
        workflow_loader=FileWorkflowLoader(),
    )
    client = _FakeTelegramClient(
        [
            TelegramUpdate(update_id=1, chat_id=100, text="/models"),
            TelegramUpdate(
                update_id=2,
                chat_id=100,
                text="/models set builder claude claude-opus-4",
            ),
            TelegramUpdate(update_id=3, chat_id=100, text="/models set auditor=codex:gpt-5-codex"),
            TelegramUpdate(update_id=4, chat_id=100, text="/models set builder unknown x"),
        ]
    )
    service = TelegramBotService(
        client=client,
        store=store,
        orchestrator=orchestrator,
        config_resolver=lambda _p: cfg,
        allowed_chat_ids=[100],
        repo_aliases={"demo": repo},
        default_repo=repo,
    )

    summary = service.poll_once()
    assert summary.commands_executed == 3
    assert summary.errors == 1

    list_msg = client.sent_messages[0][1]
    assert "agy, claude, codex, opencode" in list_msg
    assert "claude-sonnet-4-5" in list_msg
    assert "gpt-5-codex" in list_msg
    assert "claude" in client.sent_messages[1][1]
    assert "codex:gpt-5-codex" in client.sent_messages[2][1]
    assert "Error:" in client.sent_messages[3][1]
