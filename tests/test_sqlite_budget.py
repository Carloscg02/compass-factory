from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import pytest

from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.core.call_budget import BudgetConfig, BudgetStop
from compass_factory.core.models import TaskStatus


def config(**overrides):
    values = dict(max_order_calls=2, max_month_calls=5, experiment_calls=2, experiment=False)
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


def test_month_pools_and_order_limits_are_frozen(tmp_path):
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()
    jan = datetime(2026, 1, 31, 23, 59, tzinfo=UTC)
    feb = datetime(2026, 2, 1, tzinfo=UTC)
    limits = config(max_order_calls=8)
    for _ in range(3):
        store.reserve_call("regular", limits, now=jan)
    with pytest.raises(BudgetStop):
        store.reserve_call("regular2", config(max_month_calls=100), now=jan)
    exp = config(max_order_calls=8, experiment=True)
    for _ in range(2):
        store.reserve_call("experiment", exp, now=jan)
    with pytest.raises(BudgetStop):
        store.reserve_call("experiment2", exp, now=jan)
    store.reserve_call("regular", limits, now=feb)
    assert store.call_balance("regular", limits, now=feb)["order_remaining"] == 4


def test_grant_is_idempotent_and_does_not_increase_month(tmp_path):
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()
    limits = config(max_order_calls=1)
    store.reserve_call("task", limits)
    with pytest.raises(BudgetStop):
        store.reserve_call("task", config(max_order_calls=99))
    assert store.grant_calls("task", 2, "decision-1")
    assert not store.grant_calls("task", 2, "decision-1")
    assert store.call_balance("task", limits)["order_remaining"] == 2
    assert store.call_balance("task", limits)["month_remaining"] == 2


def test_discovery_and_dependents_keep_one_account_after_pruning(tmp_path):
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()
    limits = config(max_order_calls=3, max_month_calls=20)
    session = store.create_discovery_session("disc", 1, "demo", "/demo", "Idea")
    store.reserve_call("disc", limits)
    store.create_task("root", "/demo", "Idea", origin_session=session)
    store.create_task("child", "/demo", "Child", depends_on_task_id="root")
    store.reserve_call("child", limits)
    store.transition_task("root", TaskStatus.RUNNING)
    store.transition_task("root", TaskStatus.COMPLETED)
    store.prune_discovery_sessions(older_than_days=1, now_iso="2099-01-01T00:00:00+00:00")
    assert store.get_discovery_session("disc") is None
    store.reserve_call("root", limits)
    with pytest.raises(BudgetStop):
        store.reserve_call("disc", limits)
    assert store.call_balance("child", limits)["order_remaining"] == 0


def test_lower_limits_apply_without_redistributing_frozen_pools(tmp_path):
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()
    limits = config(max_order_calls=5, max_month_calls=10, experiment_calls=4)
    store.reserve_call("task", limits)
    lowered = config(max_order_calls=2, max_month_calls=7, experiment_calls=3)
    balance = store.call_balance("task", lowered)
    assert balance["order_remaining"] == 1
    assert balance["month_remaining"] == 3
    # Reducing the experiment allocation cannot increase the regular allocation.
    shifted = config(max_order_calls=20, max_month_calls=10, experiment_calls=1)
    assert store.call_balance("other", shifted)["month_remaining"] == 5
    assert (
        store.call_balance(
            "experiment",
            config(max_order_calls=20, max_month_calls=10, experiment_calls=1, experiment=True),
        )["month_remaining"]
        == 1
    )
    assert store.call_balance("task", shifted)["order_remaining"] == 4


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


def test_lower_month_total_counts_both_pools(tmp_path):
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()
    for _ in range(5):
        store.reserve_call(
            "experimental",
            config(max_order_calls=5, max_month_calls=10, experiment_calls=5, experiment=True),
        )
    lower = config(max_month_calls=5, experiment_calls=0)
    assert store.call_balance("regular", lower)["month_remaining"] == 0
    with pytest.raises(BudgetStop):
        store.reserve_call("regular", lower)


def test_upgrade_links_existing_dependencies_and_discovery_only_once(tmp_path):
    import sqlite3

    from compass_factory.core.models import DiscoveryStatus

    db = tmp_path / "factory.db"
    store = SqliteTaskStore(db)
    store.initialize()
    store.create_task("root", "/repo", "root")
    store.create_task("child", "/repo", "child", depends_on_task_id="root")
    store.create_discovery_session("d", 14, "alias", "/repo", "idea")
    store.complete_discovery_session("d", DiscoveryStatus.CONFIRMED, created_task_id="child")
    with sqlite3.connect(db) as conn:
        conn.execute("DROP TABLE budget_aliases")
    store.initialize()
    store.reserve_call("root", config(max_order_calls=1))
    store.initialize()
    for owner in ("d", "child"):
        assert store.call_balance(owner, config())["order_remaining"] == 0
