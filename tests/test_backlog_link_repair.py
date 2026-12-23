"""Repair historical Discovery links using persisted provenance, without inference."""

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.cli import app
from compass_factory.core.models import (
    BacklogItemKind,
    BacklogItemStatus,
    DiscoveryStatus,
    TaskStatus,
)


def historical_store(root: Path, *, wrong_path: bool = False) -> SqliteTaskStore:
    store = SqliteTaskStore(root / "factory.db")
    store.initialize()
    store.create_backlog_item(
        "child",
        "project",
        str(root),
        "Child",
        source_key="child",
        status=BacklogItemStatus.IN_DISCOVERY,
        discovery_session_id="disc",
    )
    store.create_task(
        "original", str(root / "another" if wrong_path else root), "Parent Phase: Example"
    )
    store.transition_task("original", TaskStatus.RUNNING, current_stage="build")
    store.transition_task("original", TaskStatus.FAILED, current_stage="build", error="failed")
    store.create_discovery_session("disc", 1, "project", str(root), "idea", backlog_item_id="child")
    store.complete_discovery_session("disc", DiscoveryStatus.CONFIRMED, created_task_id="original")
    return store


def repair(root: Path, *flags: str, ok: bool = True) -> dict:
    result = CliRunner().invoke(
        app, ["backlog", "repair-link", "child", "--db", str(root / "factory.db"), "--json", *flags]
    )
    assert result.exit_code == (0 if ok else 1), result.output
    return json.loads(result.output)


def test_diagnose_then_repair_revalidates_and_keeps_failed_attempt(tmp_path: Path) -> None:
    store = historical_store(tmp_path)
    original = store.get_task("original")
    item = store.get_backlog_item("child")
    preview = repair(tmp_path)
    assert preview["action"] == "would_link" and preview["task_id"] == "original"
    assert preview["task_status"] == "FAILED"
    assert store.get_backlog_item("child") == item
    assert repair(tmp_path, "--apply")["action"] == "linked"
    linked = store.get_backlog_item("child")
    assert linked.task_id == "original" and linked.status == BacklogItemStatus.QUEUED
    assert repair(tmp_path, "--apply")["action"] == "unchanged"
    assert store.get_backlog_item("child") == linked
    assert store.get_task("original") == original
    assert store.get_discovery_session("disc").created_task_id == "original"


@pytest.mark.parametrize("state", [BacklogItemStatus.DONE, BacklogItemStatus.ARCHIVED])
def test_repair_keeps_closed_state(tmp_path: Path, state: BacklogItemStatus) -> None:
    store = historical_store(tmp_path)
    store.update_backlog_item("child", status=state)
    assert repair(tmp_path, "--apply")["action"] == "linked"
    assert store.get_backlog_item("child").status == state


@pytest.mark.parametrize(
    "conflict",
    [
        "task",
        "session",
        "active_session",
        "other_item",
        "wrong_path",
        "wrong_alias",
        "unrelated",
        "phase",
        "wrong_session",
    ],
)
def test_apply_rechecks_ambiguity_after_preview(tmp_path: Path, conflict: str) -> None:
    store = historical_store(tmp_path, wrong_path=conflict == "wrong_path")
    if conflict != "wrong_path":
        assert repair(tmp_path)["action"] == "would_link"
    store.create_task("other", str(tmp_path), "Parent Phase: Example")
    if conflict == "task":
        store.update_backlog_item("child", task_id="other")
    elif conflict == "other_item":
        store.create_backlog_item("other", "project", str(tmp_path), "Child", task_id="original")
    elif conflict == "session":
        store.create_discovery_session(
            "second", 2, "project", str(tmp_path), "idea", backlog_item_id="child"
        )
        store.complete_discovery_session(
            "second", DiscoveryStatus.CONFIRMED, created_task_id="other"
        )
    elif conflict == "active_session":
        store.create_discovery_session(
            "second-active", 2, "project", str(tmp_path), "idea", backlog_item_id="child"
        )
    elif conflict == "wrong_alias":
        import sqlite3

        with sqlite3.connect(tmp_path / "factory.db") as conn:
            conn.execute("UPDATE backlog_items SET repo_alias = 'other' WHERE item_id = 'child'")
            conn.commit()
    elif conflict == "unrelated":
        store.set_discovery_backlog_item("disc", None)
    elif conflict == "phase":
        store.update_backlog_item("child", kind=BacklogItemKind.PHASE)
    else:
        store.update_backlog_item("child", discovery_session_id="missing")
    before = store.get_backlog_item("child")
    result = repair(tmp_path, "--apply", ok=False)
    assert result["action"] == "blocked" and result["reason"]
    assert store.get_backlog_item("child") == before


def test_homonymous_tasks_without_link_stay_blocked(tmp_path: Path) -> None:
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()
    store.create_backlog_item(
        "child", "project", str(tmp_path), "Same Title", status=BacklogItemStatus.OPEN
    )
    store.create_task("t1", str(tmp_path), "Same Title")
    store.create_task("t2", str(tmp_path), "Same Title")
    result = repair(tmp_path, "--apply", ok=False)
    assert result["action"] == "blocked" and result["reason"]
    assert store.get_backlog_item("child").task_id is None


def test_empty_corrupt_and_readonly_databases(tmp_path: Path) -> None:
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    (empty_dir / "factory.db").write_bytes(b"")
    assert repair(empty_dir, ok=False)["action"] == "blocked"

    corrupt_dir = tmp_path / "corrupt"
    corrupt_dir.mkdir()
    (corrupt_dir / "factory.db").write_text("not a sqlite db", encoding="utf-8")
    assert repair(corrupt_dir, ok=False)["action"] == "blocked"

    ro_dir = tmp_path / "ro"
    ro_dir.mkdir()
    historical_store(ro_dir)
    db_file = ro_dir / "factory.db"
    db_file.chmod(0o444)
    try:
        preview = repair(ro_dir)
        assert preview["action"] == "would_link"
    finally:
        db_file.chmod(0o644)


def test_dry_run_never_creates_a_database(tmp_path: Path) -> None:
    assert repair(tmp_path, ok=False)["action"] == "blocked"
    assert not (tmp_path / "factory.db").exists()
