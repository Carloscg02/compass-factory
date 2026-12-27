from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.core.models import StepRunInput, TaskStatus


def test_sqlite_store_migrates_pre_spec10_schema_idempotently(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(db_path)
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
        )
        VALUES (
            't-legacy', '/tmp/repo', 'Legacy task', 'COMPLETED',
            'risk_gate', '2026-01-01T00:00:00Z', '2026-01-01T00:05:00Z'
        );
        """
    )
    conn.commit()
    conn.close()

    store = SqliteTaskStore(db_path)
    store.initialize()
    store.initialize()  # idempotent second call

    legacy_task = store.get_task("t-legacy")
    assert legacy_task is not None
    assert legacy_task.workflow_name == "sdd"
    assert legacy_task.model_preset is None
    assert legacy_task.role_overrides_json is None

    with sqlite3.connect(db_path) as check_conn:
        indexes = {
            row[0]
            for row in check_conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='tasks';"
            ).fetchall()
        }
        tables = {
            row[0]
            for row in check_conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table';"
            ).fetchall()
        }
    assert "idx_tasks_workflow_status" in indexes
    assert "runtime_settings" in tables


def test_runtime_settings_crud_and_task_overrides_persistence(tmp_path: Path) -> None:
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()

    assert store.get_runtime_setting("global", "active_preset") is None
    store.set_runtime_setting("global", "active_preset", '"cheap"')
    store.set_runtime_setting(
        "/repo/a",
        "role_overrides",
        '{"builder": {"runner": "opencode", "model": "qwen:free"}}',
    )
    assert store.get_runtime_setting("global", "active_preset") == '"cheap"'
    all_settings = store.list_runtime_settings()
    assert all_settings == {
        ("global", "active_preset"): '"cheap"',
        ("/repo/a", "role_overrides"): '{"builder": {"runner": "opencode", "model": "qwen:free"}}',
    }
    assert store.list_runtime_settings(scope="global") == {
        ("global", "active_preset"): '"cheap"'
    }

    assert store.delete_runtime_setting("global", "active_preset") is True
    assert store.delete_runtime_setting("global", "active_preset") is False
    assert store.get_runtime_setting("global", "active_preset") is None

    created = store.create_task(
        task_id="t-odd-1",
        repo_path="/repo/a",
        title="Implement feature",
        initial_stage="explore",
        workflow_name="odd",
        model_preset="cheap",
        role_overrides_json='{"builder": {"runner": "opencode", "model": "deepseek:free"}}',
    )
    assert created.workflow_name == "odd"
    assert created.model_preset == "cheap"
    assert (
        created.role_overrides_json
        == '{"builder": {"runner": "opencode", "model": "deepseek:free"}}'
    )


def test_get_workflow_metrics_compares_sdd_and_odd_accurately(tmp_path: Path) -> None:
    store = SqliteTaskStore(tmp_path / "metrics.db")
    store.initialize()

    # SDD: 1 completed (2 steps, 10+20s, cost 1.50), 1 failed (1 step, 6s, cost 0.50)
    store.create_task("sdd-ok", "/repo/a", "SDD ok", initial_stage="spec", workflow_name="sdd")
    store.transition_task("sdd-ok", TaskStatus.RUNNING)
    store.record_step_run(
        "sdd-ok",
        StepRunInput(
            stage_id="spec",
            duration_sec=10.0,
            input_tokens=100,
            output_tokens=50,
            cached_tokens=10,
            cost_usd=0.5,
        ),
    )
    store.record_step_run(
        "sdd-ok",
        StepRunInput(
            stage_id="build",
            duration_sec=20.0,
            input_tokens=200,
            output_tokens=100,
            cached_tokens=20,
            cost_usd=1.0,
        ),
    )
    store.transition_task("sdd-ok", TaskStatus.COMPLETED, current_stage="risk_gate")

    store.create_task("sdd-fail", "/repo/a", "SDD fail", initial_stage="spec", workflow_name="sdd")
    store.transition_task("sdd-fail", TaskStatus.RUNNING)
    store.record_step_run(
        "sdd-fail",
        StepRunInput(
            stage_id="spec",
            status="failure",
            duration_sec=6.0,
            input_tokens=50,
            output_tokens=20,
            cached_tokens=0,
            cost_usd=0.5,
        ),
    )
    store.transition_task("sdd-fail", TaskStatus.FAILED, current_stage="spec", error="boom")

    # ODD: 1 completed (1 step, 8s, cost 0.40), 1 queued active (0 steps), 1 cancelled
    store.create_task("odd-ok", "/repo/a", "ODD ok", initial_stage="explore", workflow_name="odd")
    store.transition_task("odd-ok", TaskStatus.RUNNING)
    store.record_step_run(
        "odd-ok",
        StepRunInput(
            stage_id="explore",
            duration_sec=8.0,
            input_tokens=80,
            output_tokens=40,
            cached_tokens=5,
            cost_usd=0.4,
        ),
    )
    store.transition_task("odd-ok", TaskStatus.COMPLETED, current_stage="risk_gate")

    store.create_task(
        "odd-queued", "/repo/a", "ODD active", initial_stage="explore", workflow_name="odd"
    )
    store.create_task(
        "odd-cancel", "/repo/b", "ODD cancelled", initial_stage="explore", workflow_name="odd"
    )
    store.transition_task("odd-cancel", TaskStatus.CANCELLED, error="not needed")

    metrics = {m.workflow_name: m for m in store.get_workflow_metrics()}
    assert set(metrics.keys()) == {"odd", "sdd"}

    sdd = metrics["sdd"]
    assert sdd.total_tasks == 2
    assert sdd.completed_tasks == 1
    assert sdd.failed_tasks == 1
    assert sdd.cancelled_tasks == 0
    assert sdd.active_tasks == 0
    assert sdd.success_rate == 0.5
    assert round(sdd.total_cost_usd, 6) == 2.0
    assert round(sdd.avg_cost_usd, 6) == 1.0
    assert sdd.total_input_tokens == 350
    assert sdd.total_output_tokens == 170
    assert sdd.total_cached_tokens == 30
    assert round(sdd.avg_duration_sec, 6) == 18.0
    assert round(sdd.avg_step_runs, 6) == 1.5

    odd_repo_a = store.get_workflow_metrics(repo_path="/repo/a", workflow_name="odd")
    assert len(odd_repo_a) == 1
    odd = odd_repo_a[0]
    assert odd.total_tasks == 2
    assert odd.completed_tasks == 1
    assert odd.failed_tasks == 0
    assert odd.active_tasks == 1
    assert odd.success_rate == 1.0
    assert round(odd.total_cost_usd, 6) == 0.4
    assert round(odd.avg_duration_sec, 6) == 4.0
    assert round(odd.avg_step_runs, 6) == 0.5


def test_concurrent_startup_migrates_existing_odd_tasks_once(tmp_path: Path) -> None:
    db = tmp_path / "factory.db"
    store = SqliteTaskStore(db)
    store.initialize()
    old = store.create_task("old", "/repo", "Legacy", "explore", workflow_name="compass-odd")
    with sqlite3.connect(db) as conn:
        conn.execute("ALTER TABLE tasks DROP COLUMN enable_refuter")

    ready = Barrier(4)

    def start_service() -> None:
        ready.wait(timeout=10)
        SqliteTaskStore(db).initialize()

    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = [pool.submit(start_service) for _ in range(4)]
        for job in jobs:
            job.result()
    assert store.get_task("old") == old
    assert old.enable_refuter is False
    enabled = store.create_task(
        "new", "/repo", "New", "explore", workflow_name="odd", enable_refuter=True
    )
    store.initialize()
    assert store.get_task("new") == enabled
    assert enabled.enable_refuter is True
