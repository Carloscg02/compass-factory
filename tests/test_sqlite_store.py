import sqlite3
from pathlib import Path

import pytest

from compass_factory.adapters.sqlite_store import SqliteTaskStore, TaskNotFoundError
from compass_factory.core.fsm import InvalidStateTransitionError
from compass_factory.core.models import StepRunInput, TaskStatus


def test_sqlite_store_enables_wal_and_creates_queued_task(tmp_path: Path) -> None:
    db_path = tmp_path / "factory.db"
    store = SqliteTaskStore(db_path)
    store.initialize()

    with sqlite3.connect(db_path) as conn:
        mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
    assert str(mode).lower() == "wal"

    task = store.create_task(
        "task-001", repo_path="/repos/demo", title="Add auth", initial_stage="spec"
    )
    assert task.status == TaskStatus.QUEUED
    assert task.current_stage == "spec"
    assert task.paused_from_stage is None
    assert task.retry_after is None

    fetched = store.get_task("task-001")
    assert fetched == task


def test_sqlite_store_lifecycle_transitions_and_invalid_transition_rejection(
    tmp_path: Path,
) -> None:
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()
    store.create_task("task-002", repo_path="/repos/demo", title="Implement feature")

    # Cannot jump directly from QUEUED to COMPLETED
    with pytest.raises(InvalidStateTransitionError):
        store.transition_task("task-002", TaskStatus.COMPLETED)

    running = store.transition_task(
        "task-002",
        TaskStatus.RUNNING,
        worktree_path="/tmp/wt-002",
        branch_name="factory/task-002",
    )
    assert running.status == TaskStatus.RUNNING
    assert running.branch_name == "factory/task-002"

    awaiting = store.transition_task(
        "task-002", TaskStatus.AWAITING_APPROVAL, current_stage="risk_gate"
    )
    assert awaiting.status == TaskStatus.AWAITING_APPROVAL
    assert awaiting.current_stage == "risk_gate"

    completed = store.transition_task("task-002", TaskStatus.COMPLETED)
    assert completed.status == TaskStatus.COMPLETED

    # Cannot transition out of terminal COMPLETED
    with pytest.raises(InvalidStateTransitionError):
        store.transition_task("task-002", TaskStatus.RUNNING)

    with pytest.raises(TaskNotFoundError):
        store.transition_task("missing-task", TaskStatus.RUNNING)


def test_pause_for_cooldown_and_resume_preserves_stage(tmp_path: Path) -> None:
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()
    store.create_task("task-cd", repo_path="/repos/demo", title="Cooldown task")
    store.transition_task("task-cd", TaskStatus.RUNNING, current_stage="code_audit")

    paused = store.pause_for_cooldown(
        "task-cd",
        retry_after="2026-11-18T21:00:00+00:00",
        reason="429 rate limit",
    )
    assert paused.status == TaskStatus.PAUSED_COOLDOWN
    assert paused.paused_from_stage == "code_audit"
    assert paused.retry_after == "2026-11-18T21:00:00+00:00"
    assert paused.error == "429 rate limit"

    resumed = store.resume_from_cooldown("task-cd")
    assert resumed.status == TaskStatus.RUNNING
    assert resumed.current_stage == "code_audit"
    assert resumed.paused_from_stage is None
    assert resumed.retry_after is None


def test_claim_next_runnable_task_prioritizes_expired_cooldown_over_queued_fifo(
    tmp_path: Path,
) -> None:
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()

    # Task 1 enters cooldown until 21:00Z
    store.create_task("t-cooldown", repo_path="/repos/demo", title="Cooling down")
    store.transition_task("t-cooldown", TaskStatus.RUNNING, current_stage="build")
    store.pause_for_cooldown("t-cooldown", retry_after="2026-11-18T21:00:00+00:00")

    # Task 2 and Task 3 are queued FIFO
    store.create_task("t-q1", repo_path="/repos/demo", title="Queued first")
    store.create_task("t-q2", repo_path="/repos/demo", title="Queued second")

    # Before 21:00Z, cooldown task is NOT claimed; FIFO t-q1 is claimed instead
    claimed_1 = store.claim_next_runnable_task(now_iso="2026-11-18T20:30:00+00:00")
    assert claimed_1 is not None
    assert claimed_1.task_id == "t-q1"
    assert claimed_1.status == TaskStatus.RUNNING

    # At/after 21:00Z, expired cooldown task takes priority over remaining t-q2
    claimed_2 = store.claim_next_runnable_task(now_iso="2026-11-18T21:05:00+00:00")
    assert claimed_2 is not None
    assert claimed_2.task_id == "t-cooldown"
    assert claimed_2.status == TaskStatus.RUNNING
    assert claimed_2.current_stage == "build"
    assert claimed_2.paused_from_stage is None
    assert claimed_2.retry_after is None

    # Next claim takes t-q2
    claimed_3 = store.claim_next_runnable_task(now_iso="2026-11-18T21:06:00+00:00")
    assert claimed_3 is not None
    assert claimed_3.task_id == "t-q2"

    # Nothing left runnable
    assert store.claim_next_runnable_task(now_iso="2026-11-18T21:07:00+00:00") is None


def test_claim_does_not_claim_unexpired_cooldown_when_no_queued_tasks(tmp_path: Path) -> None:
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()
    store.create_task("t-only-cd", repo_path="/repos/demo", title="Only cooldown")
    store.transition_task("t-only-cd", TaskStatus.RUNNING, current_stage="spec")
    store.pause_for_cooldown("t-only-cd", retry_after="2026-11-18T22:00:00+00:00")

    assert store.claim_next_runnable_task(now_iso="2026-11-18T21:00:00+00:00") is None


def test_record_step_run_supports_custom_stage_id_and_accumulates_totals(tmp_path: Path) -> None:
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()
    store.create_task("t-steps", repo_path="/repos/demo", title="Steps tracking")

    step1 = store.record_step_run(
        "t-steps",
        StepRunInput(
            stage_id="build",
            role="builder",
            runner="agy",
            model="default",
            attempt=1,
            exit_code=0,
            status="success",
            duration_sec=12.5,
            input_tokens=1000,
            output_tokens=250,
            cached_tokens=400,
            cost_usd=0.015,
            summary="Implemented feature",
        ),
    )
    step2 = store.record_step_run(
        "t-steps",
        StepRunInput(
            stage_id="security_audit",
            role="auditor",
            runner="opencode",
            model="default",
            attempt=1,
            exit_code=0,
            status="success",
            duration_sec=8.0,
            input_tokens=500,
            output_tokens=150,
            cached_tokens=100,
            cost_usd=0.010,
            summary="No security findings",
        ),
    )

    assert step1.stage_id == "build"
    assert step2.stage_id == "security_audit"

    steps = store.list_step_runs("t-steps")
    assert [s.stage_id for s in steps] == ["build", "security_audit"]

    parent = store.get_task("t-steps")
    assert parent is not None
    assert parent.total_input_tokens == 1500
    assert parent.total_output_tokens == 400
    assert parent.total_cached_tokens == 500
    assert parent.total_cost_usd == pytest.approx(0.025)
