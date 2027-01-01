from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import pytest

from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.core.call_budget import BudgetConfig, BudgetStop
from compass_factory.core.models import TaskStatus


def config(**overrides):
    values = dict(max_order_calls=2, max_month_calls=100, experiment_calls=50, experiment=False)
    return BudgetConfig(**(values | overrides))


def test_last_slot_is_reserved_once_and_survives_restart(tmp_path):
    path = tmp_path / "factory.db"
    store = SqliteTaskStore(path)
    store.initialize()
    limits = config(max_order_calls=1)

    def reserve(_):
        try:
            return SqliteTaskStore(path).reserve_call("task", limits)
        except BudgetStop:
            return None

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(reserve, range(8)))
    assert len([r for r in results if r]) == 1
    balance = SqliteTaskStore(path).call_balance("task", limits)
    assert balance["order_remaining"] == 0
    assert balance["uncertain"] == 1
    reservation = next(r for r in results if r)
    store.finish_call(reservation, 15)
    store.finish_call(reservation, 99)
    assert store.call_balance("task", limits)["uncertain"] == 0


def test_month_and_experiment_caps_do_not_limit_tasks(tmp_path):
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()
    jan = datetime(2026, 1, 31, 23, 59, tzinfo=UTC)
    feb = datetime(2026, 2, 1, tzinfo=UTC)
    limits = config(max_order_calls=3, max_month_calls=1, experiment_calls=1, experiment=True)
    for _ in range(3):
        store.reserve_call("regular", limits, now=jan)
    with pytest.raises(BudgetStop):
        store.reserve_call("regular", limits, now=jan)
    # Another task has its own per-task limit even in the same month.
    store.reserve_call("other", limits, now=jan)
    store.reserve_call("regular2", config(max_order_calls=3), now=feb)
    state = store.call_balance("regular", limits, now=feb)
    assert (state["used"], state["limit"], state["remaining"]) == (3, 3, 0)


def test_grant_is_idempotent_and_raises_the_task_limit(tmp_path):
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()
    limits = config(max_order_calls=1)
    store.reserve_call("task", limits)
    with pytest.raises(BudgetStop):
        store.reserve_call("task", config(max_order_calls=99))
    assert store.grant_calls("task", 2, "decision-1")
    assert not store.grant_calls("task", 2, "decision-1")
    state = store.call_balance("task", limits)
    assert (state["used"], state["limit"], state["remaining"]) == (1, 3, 2)
    assert state["order_remaining"] == 2


def test_tasks_and_discovery_keep_separate_accounts(tmp_path):
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()
    limits = config(max_order_calls=3)
    session = store.create_discovery_session("disc", 1, "demo", "/demo", "Idea")
    store.reserve_call("disc", limits)
    store.create_task("root", "/demo", "Idea", origin_session=session)
    store.create_task("child", "/demo", "Child", depends_on_task_id="root")
    store.reserve_call("child", limits)
    store.transition_task("root", TaskStatus.RUNNING)
    store.transition_task("root", TaskStatus.COMPLETED)
    store.prune_discovery_sessions(older_than_days=1, now_iso="2099-01-01T00:00:00+00:00")
    assert store.get_discovery_session("disc") is None
    assert store.call_balance("root", limits)["remaining"] == 3
    store.reserve_call("root", limits)
    store.reserve_call("disc", limits)
    assert store.call_balance("root", limits)["remaining"] == 2
    assert store.call_balance("disc", limits)["remaining"] == 1


def test_lower_configured_limit_restricts_an_existing_task(tmp_path):
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()
    limits = config(max_order_calls=5)
    store.reserve_call("task", limits)
    lowered = config(max_order_calls=2)
    balance = store.call_balance("task", lowered)
    assert (balance["used"], balance["limit"], balance["remaining"]) == (1, 2, 1)
    higher = config(max_order_calls=20)
    assert store.call_balance("task", higher)["remaining"] == 4


def test_grant_rejects_invalid_or_conflicting_decisions(tmp_path):
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()
    assert store.grant_calls("task", 2, " decision ")
    assert not store.grant_calls("task", 2, "decision")
    with pytest.raises(ValueError):
        store.grant_calls("task", 3, "decision")
    for extra, decision in [(True, "x"), (1.5, "x"), (1, None), (1, " ")]:
        with pytest.raises(ValueError):
            store.grant_calls("task", extra, decision)


def test_upgrade_links_existing_dependencies_but_not_discovery(tmp_path):
    import sqlite3

    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()
    store.create_task("root", "/repo", "root")
    store.create_task("child", "/repo", "child", depends_on_task_id="root")
    store.create_discovery_session("d", 14, "alias", "/repo", "idea")
    with sqlite3.connect(tmp_path / "factory.db") as conn:
        conn.execute("DROP TABLE budget_aliases")
    store.initialize()
    limits = config(max_order_calls=1)
    store.reserve_call("root", limits)
    assert store.call_balance("root", limits)["remaining"] == 0
    assert store.call_balance("child", limits)["remaining"] == 0
    assert store.call_balance("d", limits)["remaining"] == 1
