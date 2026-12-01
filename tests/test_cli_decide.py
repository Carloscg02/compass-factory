"""TDD tests for CLI `factory decide` and pending decision rendering in `factory status`."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from typer.testing import CliRunner

from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.cli import app
from compass_factory.core.decision_gate import serialize_human_decision
from compass_factory.core.models import HumanDecisionPrompt, TaskStatus

runner = CliRunner()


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
    (repo_path / "README.md").write_text("# Repo\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Init"], cwd=repo_path, check=True, capture_output=True)


def test_cli_status_renders_pending_decision_and_decide_requeues_or_fails(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    db_path = tmp_path / "factory.db"
    events_file = tmp_path / "events.jsonl"

    store = SqliteTaskStore(db_path)
    store.initialize()
    payload = serialize_human_decision(
        HumanDecisionPrompt(
            summary="Confirm database strategy before build.",
            affected_adrs=("ADR-0001",),
            options=("Keep SQLite WAL", "Add Redis cache"),
        )
    )
    store.create_task("task-cli-1", str(repo), "Cache feature", initial_stage="spec")
    store.transition_task("task-cli-1", TaskStatus.RUNNING, current_stage="spec")
    store.transition_task(
        "task-cli-1",
        TaskStatus.AWAITING_APPROVAL,
        current_stage="spec",
        pending_decision_json=payload,
    )

    status_res = runner.invoke(app, ["status", "task-cli-1", "--db", str(db_path)])
    assert status_res.exit_code == 0
    assert "pending_decision" in status_res.stdout
    assert "ADR-0001" in status_res.stdout
    assert "Keep SQLite WAL" in status_res.stdout
    assert "Add Redis cache" in status_res.stdout

    bad_res = runner.invoke(
        app,
        ["decide", "task-cli-1", "9", "--db", str(db_path), "--repo", str(repo)],
    )
    assert bad_res.exit_code == 1
    assert "Error:" in bad_res.stderr

    ok_res = runner.invoke(
        app,
        [
            "decide",
            "task-cli-1",
            "2",
            "--db",
            str(db_path),
            "--repo",
            str(repo),
            "--events-file",
            str(events_file),
            "--json",
        ],
    )
    assert ok_res.exit_code == 0, ok_res.stderr
    parsed = json.loads(ok_res.stdout)
    assert parsed["status"] == "QUEUED"
    assert parsed["current_stage"] == "spec"
    assert parsed["pending_decision_json"] is None
    assert parsed["steps"][-1]["summary"] == "Human decision selected (Option 2): Add Redis cache"
    assert events_file.is_file()

    # Calling decide again when no longer AWAITING_APPROVAL exits 1
    repeat_res = runner.invoke(
        app,
        ["decide", "task-cli-1", "1", "--db", str(db_path)],
    )
    assert repeat_res.exit_code == 1
    assert "Error:" in repeat_res.stderr
