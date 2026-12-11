"""RED/GREEN tests for T2 Part B: _PathLockRegistry refcount-safe hold() concurrency."""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import pytest

from compass_factory.core.discovery import _PathLockRegistry


def test_path_lock_registry_preserves_mutex_under_pruning_and_cleans_up(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry = _PathLockRegistry()
    monkeypatch.setattr(registry, "_MAX_ENTRIES", 2)

    path_x = tmp_path / "repo-x"
    path_x.mkdir()

    a_acquired = threading.Event()
    b_starting = threading.Event()
    release_a = threading.Event()
    order: list[str] = []
    order_lock = threading.Lock()
    errors: list[BaseException] = []

    def holder_a() -> None:
        try:
            with registry.hold(path_x) as acquired:
                assert acquired is True
                with order_lock:
                    order.append("A_acquired")
                a_acquired.set()
                assert release_a.wait(timeout=5.0)
                with order_lock:
                    order.append("A_releasing")
        except BaseException as exc:  # pragma: no cover - surfaced in assertion below
            errors.append(exc)
            a_acquired.set()

    def waiter_b() -> None:
        try:
            assert a_acquired.wait(timeout=5.0)
            b_starting.set()
            with registry.hold(path_x) as acquired:
                assert acquired is True
                with order_lock:
                    order.append("B_acquired")
        except BaseException as exc:  # pragma: no cover - surfaced in assertion below
            errors.append(exc)
            b_starting.set()

    t_a = threading.Thread(target=holder_a, daemon=True)
    t_b = threading.Thread(target=waiter_b, daemon=True)
    t_a.start()
    t_b.start()

    assert b_starting.wait(timeout=5.0)
    # Give thread B a moment to enter hold() and block on X's mutex
    time.sleep(0.03)

    # Churn many unrelated paths while A holds X and B waits on X (max entries = 2)
    for idx in range(12):
        other = tmp_path / f"other-{idx}"
        other.mkdir()
        with registry.hold(other) as acquired:
            assert acquired is True

    # Also verify non-blocking hold fails cleanly while A still holds X
    with registry.hold(path_x, blocking=False) as acquired_nb:
        assert acquired_nb is False

    # Let A release; only then may B acquire X
    release_a.set()
    t_a.join(timeout=5.0)
    t_b.join(timeout=5.0)

    assert not errors
    assert order == ["A_acquired", "A_releasing", "B_acquired"]
    assert path_x.resolve() not in registry._locks
    assert len(registry._locks) == 0


def test_path_lock_registry_unifies_equivalent_path_spellings(tmp_path: Path) -> None:
    registry = _PathLockRegistry()

    real_dir = tmp_path / "real-repo"
    real_dir.mkdir()
    parent_spell = real_dir / ".." / "real-repo"
    symlink_dir = tmp_path / "symlink-repo"
    os.symlink(real_dir, symlink_dir)

    a_acquired = threading.Event()
    release_a = threading.Event()
    order: list[str] = []
    errors: list[BaseException] = []

    def hold_real() -> None:
        try:
            with registry.hold(parent_spell) as acquired:
                assert acquired is True
                order.append("real_acquired")
                a_acquired.set()
                assert release_a.wait(timeout=5.0)
                order.append("real_releasing")
        except BaseException as exc:  # pragma: no cover
            errors.append(exc)
            a_acquired.set()

    def hold_symlink() -> None:
        try:
            assert a_acquired.wait(timeout=5.0)
            with registry.hold(symlink_dir) as acquired:
                assert acquired is True
                order.append("symlink_acquired")
        except BaseException as exc:  # pragma: no cover
            errors.append(exc)

    t1 = threading.Thread(target=hold_real, daemon=True)
    t2 = threading.Thread(target=hold_symlink, daemon=True)
    t1.start()
    t2.start()

    assert a_acquired.wait(timeout=5.0)
    time.sleep(0.03)
    assert order == ["real_acquired"]

    release_a.set()
    t1.join(timeout=5.0)
    t2.join(timeout=5.0)

    assert not errors
    assert order == ["real_acquired", "real_releasing", "symlink_acquired"]
    assert len(registry._locks) == 0
