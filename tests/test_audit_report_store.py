from pathlib import Path

import pytest

from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.core.models import StepRunInput


def test_audit_reports_persist_with_real_step_metadata_and_are_task_scoped(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "factory.db"
    store = SqliteTaskStore(db_path)
    store.initialize()
    store.create_task("task-audit-a", repo_path="/repos/a", title="A")
    store.create_task("task-audit-b", repo_path="/repos/b", title="B")
    first = store.record_step_run(
        "task-audit-a",
        StepRunInput(stage_id="audit", attempt=2, audit_report={"findings": [{"id": "F-1"}]}),
    )
    other = store.record_step_run(
        "task-audit-b",
        StepRunInput(stage_id="audit", audit_report={"findings": [{"id": "F-2"}]}),
    )

    reopened = SqliteTaskStore(db_path)
    reopened.initialize()
    reports = reopened.list_audit_reports("task-audit-a")
    assert reports == [
        {
            "findings": [{"id": "F-1"}],
            "step_id": first.id,
            "stage_id": "audit",
            "attempt": 2,
            "created_at": first.created_at,
        }
    ]
    assert [r["step_id"] for r in reopened.list_audit_reports("task-audit-b")] == [other.id]


def test_audit_report_serialization_failure_rolls_back_step_and_cost(
    tmp_path: Path,
) -> None:
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()
    store.create_task("task-audit-rollback", repo_path="/repos/a", title="A")

    with pytest.raises(TypeError):
        store.record_step_run(
            "task-audit-rollback",
            StepRunInput(
                stage_id="audit",
                input_tokens=99,
                cost_usd=1.5,
                audit_report={"invalid": object()},
            ),
        )

    assert store.list_step_runs("task-audit-rollback") == []
    task = store.get_task("task-audit-rollback")
    assert task is not None
    assert task.total_input_tokens == 0
    assert task.total_cost_usd == 0
    assert store.list_audit_reports("task-audit-rollback") == []
