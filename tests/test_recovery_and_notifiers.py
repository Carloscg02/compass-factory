"""TDD tests for stale RUNNING task recovery and NotifierPort adapters."""

from __future__ import annotations

import json
from pathlib import Path

from compass_factory.adapters.notifiers import JsonlFileNotifier, NullNotifier
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.core.models import NotificationEvent, TaskStatus


def test_recover_stale_running_tasks_transitions_only_running_and_records_step(
    tmp_path: Path,
) -> None:
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()

    # Running tasks in different stages
    store.create_task("t-run-1", repo_path="/repos/a", title="Crash during build")
    store.transition_task("t-run-1", TaskStatus.RUNNING, current_stage="build")

    store.create_task("t-run-2", repo_path="/repos/b", title="Crash during code_audit")
    store.transition_task("t-run-2", TaskStatus.RUNNING, current_stage="code_audit")

    # Non-running tasks that must remain untouched
    store.create_task("t-queued", repo_path="/repos/a", title="Queued")

    store.create_task("t-await", repo_path="/repos/a", title="Awaiting")
    store.transition_task("t-await", TaskStatus.RUNNING, current_stage="spec")
    store.transition_task("t-await", TaskStatus.AWAITING_APPROVAL, current_stage="spec")

    store.create_task("t-done", repo_path="/repos/a", title="Completed")
    store.transition_task("t-done", TaskStatus.RUNNING, current_stage="risk_gate")
    store.transition_task("t-done", TaskStatus.COMPLETED, current_stage="risk_gate")

    now_iso = "2026-11-23T21:00:00+00:00"
    recovered = store.recover_stale_running_tasks(
        reason="Systemd restarted after OOM",
        now_iso=now_iso,
    )

    assert [task.task_id for task in recovered] == ["t-run-1", "t-run-2"]
    for task, expected_stage in zip(recovered, ("build", "code_audit"), strict=True):
        assert task.status == TaskStatus.PAUSED_COOLDOWN
        assert task.current_stage == expected_stage
        assert task.paused_from_stage == expected_stage
        assert task.retry_after == now_iso
        assert task.error == "Systemd restarted after OOM"

        steps = store.list_step_runs(task.task_id)
        assert len(steps) == 1
        assert steps[0].stage_id == expected_stage
        assert steps[0].runner == "worker_recovery"
        assert steps[0].status == "recovered"
        assert steps[0].attempt == 0
        assert steps[0].exit_code == 0
        assert steps[0].summary == "Systemd restarted after OOM"

    assert store.get_task("t-queued").status == TaskStatus.QUEUED
    assert store.get_task("t-await").status == TaskStatus.AWAITING_APPROVAL
    assert store.get_task("t-done").status == TaskStatus.COMPLETED


def test_recovered_task_is_immediately_claimable_restoring_stage(tmp_path: Path) -> None:
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()

    store.create_task("t-stale", repo_path="/repos/a", title="Stale task")
    store.transition_task("t-stale", TaskStatus.RUNNING, current_stage="build")
    store.create_task("t-queued", repo_path="/repos/a", title="Newer queued task")

    now_iso = "2026-11-23T21:00:00+00:00"
    recovered = store.recover_stale_running_tasks(now_iso=now_iso)
    assert len(recovered) == 1

    claimed_1 = store.claim_next_runnable_task(now_iso=now_iso)
    assert claimed_1 is not None
    assert claimed_1.task_id == "t-stale"
    assert claimed_1.status == TaskStatus.RUNNING
    assert claimed_1.current_stage == "build"
    assert claimed_1.paused_from_stage is None
    assert claimed_1.retry_after is None

    claimed_2 = store.claim_next_runnable_task(now_iso=now_iso)
    assert claimed_2 is not None
    assert claimed_2.task_id == "t-queued"


def test_jsonl_and_null_notifiers(tmp_path: Path) -> None:
    events_path = tmp_path / "nested" / "events.jsonl"
    jsonl_notifier = JsonlFileNotifier(events_path)
    null_notifier = NullNotifier()

    event1 = NotificationEvent(
        event_type="task_awaiting_approval",
        task_id="t-1",
        repo_path="/repos/demo",
        title="Add feature",
        status=TaskStatus.AWAITING_APPROVAL,
        stage_id="spec",
        total_cost_usd=0.0125,
        message="Spec ready for review",
        created_at="2026-11-23T21:00:00+00:00",
    )
    event2 = NotificationEvent(
        event_type="task_completed",
        task_id="t-1",
        repo_path="/repos/demo",
        title="Add feature",
        status=TaskStatus.COMPLETED,
        stage_id="risk_gate",
        total_cost_usd=0.045,
        message="Task completed",
        created_at="2026-11-23T21:05:00+00:00",
    )

    null_notifier.notify(event1)
    jsonl_notifier.notify(event1)
    jsonl_notifier.notify(event2)

    lines = events_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    parsed = [json.loads(line) for line in lines]
    assert parsed[0]["event_type"] == "task_awaiting_approval"
    assert parsed[0]["status"] == "AWAITING_APPROVAL"
    assert parsed[0]["stage_id"] == "spec"
    assert parsed[1]["event_type"] == "task_completed"
    assert parsed[1]["status"] == "COMPLETED"
    assert parsed[1]["total_cost_usd"] == 0.045
