"""Tests for Discovery domain models, SQLite migrations, and DiscoveryStorePort (Seam 1)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from compass_factory.adapters.sqlite_store import (
    DiscoverySessionNotFoundError,
    SqliteTaskStore,
)
from compass_factory.core.fsm import InvalidStateTransitionError
from compass_factory.core.models import (
    DiscoverySessionRecord,
    DiscoveryStatus,
    DiscoveryTurn,
    TaskRecord,
    TaskStatus,
)
from compass_factory.ports.discovery_store import DiscoveryStorePort


def test_task_record_preserves_positional_backwards_compatibility_and_defaults() -> None:
    record = TaskRecord(
        "task-1",
        "/repos/demo",
        "My title",
        TaskStatus.QUEUED,
        "spec",
        None,
        None,
        None,
        None,
        None,
        0,
        0,
        0,
        0.0,
        "2026-11-30T10:00:00+00:00",
        "2026-11-30T10:00:00+00:00",
        None,
    )
    assert record.context_brief is None
    assert record.pause_after_spec is False


def test_sqlite_store_migrates_legacy_spec05_schema_idempotently(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_factory.db"
    # Create a Spec-05 schema without context_brief, pause_after_spec, or discovery_sessions.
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
                updated_at TEXT NOT NULL,
                pr_url TEXT
            );
            INSERT INTO tasks (
                task_id, repo_path, title, status, current_stage,
                created_at, updated_at, pr_url
            ) VALUES (
                'legacy-001', '/repos/demo', 'Existing task', 'QUEUED', 'spec',
                '2026-11-01T10:00:00+00:00', '2026-11-01T10:00:00+00:00', NULL
            );
            """
        )

    store = SqliteTaskStore(db_path)
    store.initialize()
    # Calling initialize() again must be idempotent.
    store.initialize()

    legacy_task = store.get_task("legacy-001")
    assert legacy_task is not None
    assert legacy_task.title == "Existing task"
    assert legacy_task.context_brief is None
    assert legacy_task.pause_after_spec is False

    new_task = store.create_task(
        "new-002",
        repo_path="/repos/demo",
        title="Task with discovery brief",
        context_brief="Agreed brief details",
        pause_after_spec=True,
    )
    assert new_task.context_brief == "Agreed brief details"
    assert new_task.pause_after_spec is True

    fetched = store.get_task("new-002")
    assert fetched == new_task


def test_discovery_store_crud_persistence_and_state_guards(tmp_path: Path) -> None:
    db_path = tmp_path / "factory.db"
    store: DiscoveryStorePort = SqliteTaskStore(db_path)
    assert isinstance(store, SqliteTaskStore)
    store.initialize()

    created = store.create_discovery_session(
        session_id="disc-11223344",
        chat_id=12345,
        repo_alias="demo",
        repo_path="/repos/demo",
        initial_idea="Add OAuth login",
    )
    assert isinstance(created, DiscoverySessionRecord)
    assert created.status == DiscoveryStatus.ACTIVE
    assert created.turns == ()
    assert created.latest_brief is None
    assert created.created_task_id is None

    # Turn 1 (user) and Turn 2 (assistant) with metrics & brief
    s1 = store.append_discovery_turn("disc-11223344", "user", "Should we support Google OAuth?")
    assert len(s1.turns) == 1
    assert isinstance(s1.turns[0], DiscoveryTurn)
    assert s1.turns[0].role == "user"

    s2 = store.append_discovery_turn(
        "disc-11223344",
        "assistant",
        "Yes, let's support Google OAuth via PKCE.",
        latest_brief="Implement Google OAuth PKCE flow",
        input_tokens=300,
        output_tokens=120,
        cached_tokens=50,
        cost_usd=0.004,
    )
    assert len(s2.turns) == 2
    assert s2.latest_brief == "Implement Google OAuth PKCE flow"
    assert s2.total_input_tokens == 300
    assert s2.total_output_tokens == 120
    assert s2.total_cached_tokens == 50
    assert s2.total_cost_usd == pytest.approx(0.004)

    # User follow-up without latest_brief must preserve existing latest_brief
    s3 = store.append_discovery_turn(
        "disc-11223344",
        "user",
        "Also store refresh tokens encrypted.",
        input_tokens=100,
        output_tokens=0,
        cost_usd=0.001,
    )
    assert s3.latest_brief == "Implement Google OAuth PKCE flow"
    assert s3.total_input_tokens == 400
    assert s3.total_cost_usd == pytest.approx(0.005)

    # Reopen SqliteTaskStore from disk to confirm persistence across restarts
    reopened = SqliteTaskStore(db_path)
    reopened.initialize()
    active = reopened.get_active_discovery_session(12345)
    assert active is not None
    assert active.session_id == "disc-11223344"
    assert len(active.turns) == 3
    assert active.latest_brief == "Implement Google OAuth PKCE flow"

    # Invalid target status on complete_discovery_session
    with pytest.raises(InvalidStateTransitionError):
        reopened.complete_discovery_session("disc-11223344", DiscoveryStatus.ACTIVE)

    # Confirm session
    confirmed = reopened.complete_discovery_session(
        "disc-11223344",
        DiscoveryStatus.CONFIRMED,
        created_task_id="task-999",
    )
    assert confirmed.status == DiscoveryStatus.CONFIRMED
    assert confirmed.created_task_id == "task-999"
    assert reopened.get_active_discovery_session(12345) is None

    # Closed session cannot accept more turns or be completed again
    with pytest.raises(InvalidStateTransitionError):
        reopened.append_discovery_turn("disc-11223344", "user", "Late message")

    with pytest.raises(InvalidStateTransitionError):
        reopened.complete_discovery_session("disc-11223344", DiscoveryStatus.DISCARDED)

    # Non-existent session raises LookupError
    with pytest.raises(DiscoverySessionNotFoundError):
        reopened.append_discovery_turn("disc-missing", "user", "Hello")

    with pytest.raises(LookupError):
        reopened.complete_discovery_session("disc-missing", DiscoveryStatus.DISCARDED)


def test_prune_discovery_sessions_deletes_old_closed_and_preserves_recent_and_active(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "factory.db"
    store = SqliteTaskStore(db_path)
    store.initialize()

    # Create 4 sessions:
    # 1. old CONFIRMED (45 days old) -> deleted
    # 2. old DISCARDED (31 days old) -> deleted
    # 3. recent CONFIRMED (10 days old) -> preserved
    # 4. old ACTIVE (90 days old) -> ALWAYS preserved
    store.create_discovery_session("disc-old-conf", 1, "a", "/r/a", "Old confirmed")
    store.complete_discovery_session(
        "disc-old-conf", DiscoveryStatus.CONFIRMED, created_task_id="t1"
    )

    store.create_discovery_session("disc-old-disc", 2, "a", "/r/a", "Old discarded")
    store.complete_discovery_session("disc-old-disc", DiscoveryStatus.DISCARDED)

    store.create_discovery_session("disc-rec-conf", 3, "a", "/r/a", "Recent confirmed")
    store.complete_discovery_session(
        "disc-rec-conf", DiscoveryStatus.CONFIRMED, created_task_id="t2"
    )

    store.create_discovery_session("disc-old-actv", 4, "a", "/r/a", "Old active")

    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE discovery_sessions SET updated_at = ? WHERE session_id = ?;",
            ("2026-10-15T12:00:00+00:00", "disc-old-conf"),
        )
        conn.execute(
            "UPDATE discovery_sessions SET updated_at = ? WHERE session_id = ?;",
            ("2026-10-29T12:00:00Z", "disc-old-disc"),
        )
        conn.execute(
            "UPDATE discovery_sessions SET updated_at = ? WHERE session_id = ?;",
            ("2026-11-20T12:00:00+00:00", "disc-rec-conf"),
        )
        conn.execute(
            "UPDATE discovery_sessions SET updated_at = ? WHERE session_id = ?;",
            ("2026-09-01T12:00:00+00:00", "disc-old-actv"),
        )
        conn.commit()

    deleted = store.prune_discovery_sessions(
        older_than_days=30,
        now_iso="2026-11-30T12:00:00+00:00",
    )
    assert deleted == 2

    assert store.get_discovery_session("disc-old-conf") is None
    assert store.get_discovery_session("disc-old-disc") is None
    assert store.get_discovery_session("disc-rec-conf") is not None
    assert store.get_discovery_session("disc-old-actv") is not None
    assert store.get_active_discovery_session(4) is not None

    with pytest.raises(ValueError):
        store.prune_discovery_sessions(older_than_days=-1)
