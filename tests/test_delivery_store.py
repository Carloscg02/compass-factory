"""Delivery telemetry persistence at the SQLite store boundary."""

import sqlite3
from pathlib import Path

import pytest

from compass_factory import __version__
from compass_factory.adapters.sqlite_store import SqliteTaskStore, TaskNotFoundError


def test_read_legacy_without_migration_and_initialize_twice(tmp_path: Path) -> None:
    db = tmp_path / "legacy.db"
    with sqlite3.connect(db) as conn:
        conn.executescript("""
            CREATE TABLE tasks (
                task_id TEXT PRIMARY KEY, repo_path TEXT NOT NULL, title TEXT NOT NULL,
                status TEXT NOT NULL, current_stage TEXT NOT NULL, paused_from_stage TEXT,
                retry_after TEXT, worktree_path TEXT, branch_name TEXT, error TEXT,
                total_input_tokens INTEGER NOT NULL DEFAULT 0,
                total_output_tokens INTEGER NOT NULL DEFAULT 0,
                total_cached_tokens INTEGER NOT NULL DEFAULT 0,
                total_cost_usd REAL NOT NULL DEFAULT 0, created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            INSERT INTO tasks(
                task_id, repo_path, title, status, current_stage, created_at, updated_at
            )
            VALUES ('old', '/repo', 'Old', 'COMPLETED', 'done', '2025', '2025');
        """)
    store = SqliteTaskStore(db)
    before = store.delivery_records("/repo")
    assert len(before) == 1
    assert before[0][0].task_id == "old"
    assert before[0][1:] == ([], [], [])
    with sqlite3.connect(db) as conn:
        assert (
            conn.execute("SELECT name FROM sqlite_master WHERE name='delivery_events'").fetchone()
            is None
        )
    store.initialize()
    store.initialize()
    assert store.delivery_records("/repo")[0][3] == []


def test_events_are_idempotent_and_task_must_exist(tmp_path: Path) -> None:
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()
    store.create_task("a", "/repo", "A")
    assert store.record_delivery_event(
        "a", kind="merge_requested", source="operator", observed_at="2099-02-01T00:00:00+00:00"
    )
    assert not store.record_delivery_event(
        "a", kind="merge_requested", source="operator", observed_at="2099-02-01T00:00:00+00:00"
    )
    assert store.record_delivery_event(
        "a",
        kind="deployed",
        source="operator",
        observed_at="2099-03-01T00:00:00+00:00",
        revision="a" * 40,
        value=None,
    )
    with pytest.raises(TaskNotFoundError):
        store.record_delivery_event(
            "missing",
            kind="merge_requested",
            source="operator",
            observed_at="2099-02-01T00:00:00+00:00",
        )
    events = store.delivery_records("/repo")[0][3]
    assert events[0]["kind"] == "version"
    assert events[0]["value"] == __version__
    assert events[1:] == [
        dict(
            kind="merge_requested",
            source="operator",
            observed_at="2099-02-01T00:00:00+00:00",
            revision=None,
            value=None,
        ),
        dict(
            kind="deployed",
            source="operator",
            observed_at="2099-03-01T00:00:00+00:00",
            revision="a" * 40,
            value=None,
        ),
    ]


def test_repository_filter_preserves_acceptance_and_other_steps(tmp_path: Path) -> None:
    from compass_factory.core.models import StepRunInput

    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()
    store.create_task("a", "/repo", "A")
    store.create_task("b", "/other", "B")
    store.record_step_run(
        "a", StepRunInput(stage_id="verify", runner="acceptance", summary='{"ok":true}')
    )
    records = store.delivery_records("/repo/")
    assert [r[0].task_id for r in records] == ["a"]
    assert records[0][1][0].summary == '{"ok":true}'
    assert records[0][1][0].runner == "acceptance"


def test_store_cannot_claim_deployment_without_a_revision(tmp_path: Path) -> None:
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()
    store.create_task("a", "/repo", "A")
    with pytest.raises(ValueError):
        store.record_delivery_event(
            "a", kind="deployed", source="operator", observed_at="2026-01-01T00:00:00Z"
        )
