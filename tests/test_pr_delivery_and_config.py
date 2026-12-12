from __future__ import annotations

import json
import sqlite3
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from compass_factory.adapters.config_loader import ConfigLoadError, load_factory_config
from compass_factory.adapters.gh_pr_delivery import GhPrDelivery, PrDeliveryError
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.core.models import (
    AcceptanceReceipt,
    AcceptanceResult,
    DeliveryConfig,
    NotificationEvent,
    PrDeliveryResult,
    TaskStatus,
    TelegramConfig,
    TelegramInlineButton,
    TelegramPollSummary,
    TelegramUpdate,
    VerificationEvidence,
)
from compass_factory.core.verification import format_pr_evidence_markdown


def test_delivery_and_telegram_config_defaults_and_cascade(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    default_cfg = load_factory_config(repo)
    assert default_cfg.delivery == DeliveryConfig()
    assert default_cfg.delivery.enabled is False
    assert default_cfg.delivery.merge_method == "squash"
    assert default_cfg.telegram == TelegramConfig()
    assert default_cfg.telegram.enabled is False
    assert default_cfg.telegram.allowed_chat_ids == ()

    repo_a = tmp_path / "repo-a"
    repo_b = tmp_path / "repo-b"
    repo_a.mkdir()
    repo_b.mkdir()

    global_cfg = tmp_path / "global.yaml"
    global_cfg.write_text(
        f"""
delivery:
  enabled: true
  remote: "upstream"
  base_branch: "main"
  draft_on_high_risk: false
  merge_method: "rebase"
  delete_branch_on_merge: false
telegram:
  enabled: true
  bot_token_env: "CUSTOM_TG_TOKEN"
  allowed_chat_ids: [101, "202"]
  poll_timeout_sec: 15
  api_base_url: "http://127.0.0.1:8081"
  default_repo: "{repo_a}"
  repos:
    alpha: "{repo_a}"
""",
        encoding="utf-8",
    )

    (repo / "factory.yaml").write_text(
        f"""
delivery:
  merge_method: "merge"
telegram:
  repos:
    beta: "{repo_b}"
""",
        encoding="utf-8",
    )

    cfg = load_factory_config(repo, global_config_path=global_cfg)
    assert cfg.delivery.enabled is True
    assert cfg.delivery.remote == "upstream"
    assert cfg.delivery.base_branch == "main"
    assert cfg.delivery.draft_on_high_risk is False
    assert cfg.delivery.merge_method == "merge"
    assert cfg.delivery.delete_branch_on_merge is False

    assert cfg.telegram.enabled is True
    assert cfg.telegram.bot_token_env == "CUSTOM_TG_TOKEN"
    assert cfg.telegram.allowed_chat_ids == (101, 202)
    assert cfg.telegram.poll_timeout_sec == 15
    assert cfg.telegram.api_base_url == "http://127.0.0.1:8081"
    assert cfg.telegram.default_repo == repo_a
    assert cfg.telegram.repos == {"alpha": repo_a, "beta": repo_b}


def test_invalid_merge_method_raises_config_load_error(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "factory.yaml").write_text(
        """
delivery:
  merge_method: "fast-forward"
""",
        encoding="utf-8",
    )

    with pytest.raises(ConfigLoadError, match="merge_method"):
        load_factory_config(repo)


def test_invalid_telegram_allowed_chat_ids_raises_config_load_error(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "factory.yaml").write_text(
        """
telegram:
  allowed_chat_ids: ["not-an-int"]
""",
        encoding="utf-8",
    )

    with pytest.raises(ConfigLoadError):
        load_factory_config(repo)


def test_sqlite_store_migrates_legacy_db_and_persists_pr_url(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.db"
    with sqlite3.connect(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE tasks (
                task_id TEXT PRIMARY KEY,
                repo_path TEXT NOT NULL,
                title TEXT NOT NULL,
                status TEXT NOT NULL,
                current_stage TEXT NOT NULL,
                paused_from_stage TEXT,
                retry_after TEXT,
                worktree_path TEXT,
                branch_name TEXT,
                error TEXT,
                total_input_tokens INTEGER NOT NULL DEFAULT 0,
                total_output_tokens INTEGER NOT NULL DEFAULT 0,
                total_cached_tokens INTEGER NOT NULL DEFAULT 0,
                total_cost_usd REAL NOT NULL DEFAULT 0.0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            INSERT INTO tasks (
                task_id, repo_path, title, status, current_stage, created_at, updated_at
            ) VALUES (
                'legacy-001', '/tmp/repo', 'Legacy task', 'QUEUED', 'spec',
                '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00'
            );
            """
        )

    store = SqliteTaskStore(db_path)
    store.initialize()
    store.initialize()  # idempotent

    legacy_task = store.get_task("legacy-001")
    assert legacy_task is not None
    assert legacy_task.pr_url is None

    running = store.transition_task(
        "legacy-001",
        TaskStatus.RUNNING,
        worktree_path="/tmp/wt",
        branch_name="factory/legacy-001",
    )
    updated = store.update_task_progress(
        running.task_id,
        current_stage="risk_gate",
        pr_url="https://github.com/org/repo/pull/42",
    )
    assert updated.pr_url == "https://github.com/org/repo/pull/42"

    # Passing pr_url=None preserves existing pr_url
    awaiting = store.transition_task(
        "legacy-001",
        TaskStatus.AWAITING_APPROVAL,
        current_stage="risk_gate",
    )
    assert awaiting.pr_url == "https://github.com/org/repo/pull/42"

    completed = store.transition_task(
        "legacy-001",
        TaskStatus.COMPLETED,
        pr_url="https://github.com/org/repo/pull/42",
    )
    assert completed.pr_url == "https://github.com/org/repo/pull/42"


def test_new_domain_models_instantiation() -> None:
    res = PrDeliveryResult(branch_name="factory/t-1", pr_url="https://example.com/pr/1")
    btn = TelegramInlineButton(text="Approve", callback_data="approve:t-1")
    upd = TelegramUpdate(update_id=10, chat_id=99, text="/status")
    summary = TelegramPollSummary(cycles=1, updates_processed=1)
    evt = NotificationEvent(
        event_type="task_completed",
        task_id="t-1",
        repo_path="/tmp/repo",
        title="Demo",
        status=TaskStatus.COMPLETED,
        stage_id="risk_gate",
        total_cost_usd=0.0,
        message="Done",
        created_at="2026-01-01T00:00:00+00:00",
        pr_url="https://example.com/pr/1",
    )
    assert res.action == "noop"
    assert btn.callback_data == "approve:t-1"
    assert upd.chat_id == 99
    assert summary.cycles == 1
    assert evt.pr_url == "https://example.com/pr/1"


@pytest.mark.parametrize(
    "bad_branch",
    ["main", "master", "feature/login", "factory/", "factory/bad branch", "factory/a..b"],
)
def test_gh_pr_delivery_rejects_unsafe_branch_names(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    bad_branch: str,
) -> None:
    called = False

    def fake_run(*args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        nonlocal called
        called = True
        return subprocess.CompletedProcess(args[0], 0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    delivery = GhPrDelivery()
    with pytest.raises(PrDeliveryError):
        delivery.deliver_pr(
            worktree_path=tmp_path,
            branch_name=bad_branch,
            title="Test",
            body="Body",
            delivery_config=DeliveryConfig(enabled=True),
            draft=False,
            auto_merge=False,
        )
    assert called is False


def test_gh_pr_delivery_creates_draft_pr_without_force_push(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[list[str]] = []

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        assert kwargs.get("stdin") is subprocess.DEVNULL
        if cmd[:3] == ["git", "-C", str(tmp_path)]:
            assert "--force" not in cmd
            assert "-f" not in cmd
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[:3] == ["gh", "pr", "view"]:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="no pull requests found")
        if cmd[:3] == ["gh", "pr", "create"]:
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout="https://github.com/org/repo/pull/17\n",
                stderr="",
            )
        raise AssertionError(f"Unexpected command: {cmd}")

    monkeypatch.setattr(subprocess, "run", fake_run)
    delivery = GhPrDelivery()
    result = delivery.deliver_pr(
        worktree_path=tmp_path,
        branch_name="factory/task-17",
        title="Add feature",
        body="Details",
        delivery_config=DeliveryConfig(enabled=True, remote="origin", base_branch="main"),
        draft=True,
        auto_merge=True,  # Must NOT merge when draft=True
    )

    assert result == PrDeliveryResult(
        branch_name="factory/task-17",
        pr_url="https://github.com/org/repo/pull/17",
        draft=True,
        merged=False,
        action="draft_created",
    )
    assert calls[0] == ["git", "-C", str(tmp_path), "push", "-u", "origin", "factory/task-17"]
    assert "--draft" in calls[2]
    assert "--base" in calls[2]
    assert "main" in calls[2]
    assert not any(c[:3] == ["gh", "pr", "merge"] for c in calls)


def test_gh_pr_delivery_promotes_existing_draft_pr_to_ready(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[list[str]] = []

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        if cmd[0] == "git":
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[:3] == ["gh", "pr", "view"]:
            payload = json.dumps({"url": "https://github.com/org/repo/pull/21", "isDraft": True})
            return subprocess.CompletedProcess(cmd, 0, stdout=payload, stderr="")
        if cmd[:3] == ["gh", "pr", "ready"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        raise AssertionError(f"Unexpected command: {cmd}")

    monkeypatch.setattr(subprocess, "run", fake_run)
    delivery = GhPrDelivery()
    result = delivery.deliver_pr(
        worktree_path=tmp_path,
        branch_name="factory/task-21",
        title="Promote PR",
        body="Ready now",
        delivery_config=DeliveryConfig(enabled=True),
        draft=False,
        auto_merge=False,
    )

    assert result == PrDeliveryResult(
        branch_name="factory/task-21",
        pr_url="https://github.com/org/repo/pull/21",
        draft=False,
        merged=False,
        action="pr_ready",
    )
    assert ["gh", "pr", "ready", "https://github.com/org/repo/pull/21"] in calls


@pytest.mark.parametrize(
    ("body_state", "comment_state", "known_url", "should_comment"),
    [
        ("manual", None, True, True),
        ("stale", None, False, True),
        ("current", None, True, False),
        ("stale", "current", True, False),
        ("current", "stale", True, True),
    ],
)
def test_gh_pr_delivery_posts_updated_acceptance_without_editing_pr_body(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    body_state: str,
    comment_state: str | None,
    known_url: bool,
    should_comment: bool,
) -> None:
    pr_url = "https://github.com/org/repo/pull/21"
    marker = "<!-- compass-factory-acceptance -->"
    calls: list[list[str]] = []

    def evidence(candidate: str) -> str:
        receipt = AcceptanceReceipt(
            "enforce",
            "pass",
            "suite-id",
            (AcceptanceResult("revision", "Expected revision", "pass", 0.1, "matched"),),
            candidate,
        )
        return format_pr_evidence_markdown(VerificationEvidence("verify", acceptance=receipt))

    pr_body = "Manual description"
    if body_state != "manual":
        pr_body += f"\n\n{evidence(body_state)}\n\nManual notes"
    comments = []
    if comment_state is not None:
        section = evidence(comment_state).partition("\n### Acceptance")[2]
        comments.append({"body": f"{marker}\nAcceptance evidence\n\n### Acceptance{section}"})
    comments.append({"body": "Manual review comment."})

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        if cmd[:3] == ["gh", "pr", "view"]:
            payload = (
                {"body": pr_body, "comments": comments}
                if cmd[3] == pr_url
                else {"url": pr_url, "isDraft": True}
            )
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload), stderr="")
        if cmd[0] == "git" or cmd[:3] in (["gh", "pr", "comment"], ["gh", "pr", "ready"]):
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        raise AssertionError(f"Unexpected command: {cmd}")

    monkeypatch.setattr(subprocess, "run", fake_run)
    result = GhPrDelivery().deliver_pr(
        worktree_path=tmp_path,
        branch_name="factory/task-21",
        title="Promote PR",
        body=f"Task summary\n\n{evidence('current')}",
        delivery_config=DeliveryConfig(enabled=True),
        draft=False,
        auto_merge=False,
        existing_pr_url=pr_url if known_url else None,
    )

    assert result.action == "pr_ready"
    assert calls[-1] == ["gh", "pr", "ready", pr_url]
    comment_calls = [cmd for cmd in calls if cmd[:3] == ["gh", "pr", "comment"]]
    if should_comment:
        assert len(comment_calls) == 1
        cmd = comment_calls[0]
        assert cmd[:5] == ["gh", "pr", "comment", pr_url, "--body"]
        assert marker in cmd[5]
        assert datetime.now(UTC).date().isoformat() in cmd[5]
        assert "Acceptance (enforce) · PASS" in cmd[5]
        assert "**Evaluated candidate**: `current`" in cmd[5]
        assert "Manual description" not in cmd[5]
    else:
        assert comment_calls == []


def test_gh_pr_delivery_creates_and_merges_when_auto_merge_allowed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[list[str]] = []

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        if cmd[0] == "git":
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[:3] == ["gh", "pr", "view"]:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="none")
        if cmd[:3] == ["gh", "pr", "create"]:
            return subprocess.CompletedProcess(
                cmd, 0, stdout="https://github.com/org/repo/pull/99\n", stderr=""
            )
        if cmd[:3] == ["gh", "pr", "merge"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        raise AssertionError(f"Unexpected command: {cmd}")

    monkeypatch.setattr(subprocess, "run", fake_run)
    delivery = GhPrDelivery()
    result = delivery.deliver_pr(
        worktree_path=tmp_path,
        branch_name="factory/task-99",
        title="Low risk change",
        body="Auto merge",
        delivery_config=DeliveryConfig(
            enabled=True,
            merge_method="squash",
            delete_branch_on_merge=True,
        ),
        draft=False,
        auto_merge=True,
    )

    assert result == PrDeliveryResult(
        branch_name="factory/task-99",
        pr_url="https://github.com/org/repo/pull/99",
        draft=False,
        merged=True,
        action="pr_merged",
    )
    assert [
        "gh",
        "pr",
        "merge",
        "https://github.com/org/repo/pull/99",
        "--squash",
        "--delete-branch",
    ] in calls


def test_gh_pr_delivery_updates_existing_pr_when_still_draft_and_fails_on_push_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_run_updated(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if cmd[0] == "git":
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        raise AssertionError(f"Unexpected command: {cmd}")

    monkeypatch.setattr(subprocess, "run", fake_run_updated)
    delivery = GhPrDelivery()
    res = delivery.deliver_pr(
        worktree_path=tmp_path,
        branch_name="factory/task-55",
        title="Still draft",
        body="Body",
        delivery_config=DeliveryConfig(enabled=True),
        draft=True,
        auto_merge=False,
        existing_pr_url="https://github.com/org/repo/pull/55",
    )
    assert res == PrDeliveryResult(
        branch_name="factory/task-55",
        pr_url="https://github.com/org/repo/pull/55",
        draft=True,
        merged=False,
        action="pr_updated",
    )

    def fake_run_fail(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="remote rejected")

    monkeypatch.setattr(subprocess, "run", fake_run_fail)
    with pytest.raises(PrDeliveryError, match="remote rejected"):
        delivery.deliver_pr(
            worktree_path=tmp_path,
            branch_name="factory/task-55",
            title="Fail push",
            body="Body",
            delivery_config=DeliveryConfig(enabled=True),
            draft=False,
            auto_merge=False,
        )
