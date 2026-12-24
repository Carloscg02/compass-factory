"""Saving reviewed text into a backlog item without stepping on anybody (Spec 41, CA-6, CA-7)."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.core.backlog import BacklogService
from compass_factory.core.backlog_link import content_rev
from compass_factory.core.models import BacklogItemStatus, BacklogPriority
from compass_factory.ports.backlog_store import BacklogItemChangedError, BacklogItemNotFoundError

NEW = {"title": "Nuevo", "summary": "s", "details_md": "- uno", "priority": BacklogPriority.P0}


@pytest.fixture
def backlog(tmp_path: Path) -> BacklogService:
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()
    return BacklogService(store)


@pytest.fixture
def item(backlog: BacklogService, tmp_path: Path):
    return backlog.create_item(repo_alias="demo", repo_path=tmp_path, title="Viejo", details_md="a")


def test_revising_changes_the_text_and_nothing_else(backlog, item):
    launched = backlog.update_item(item.item_id, status=BacklogItemStatus.DONE, position=7)
    # Its state moved, its text did not: that is not a conflict.
    assert content_rev(launched) == content_rev(item)
    revised = backlog.revise_item(item.item_id, content_rev(item), **NEW)
    assert {name: getattr(revised, name) for name in NEW} == NEW
    for name in ("status", "position", "kind", "parent_id", "task_id", "discovery_session_id"):
        assert getattr(revised, name) == getattr(launched, name)


@pytest.mark.parametrize(
    "change",
    [{"title": "x"}, {"summary": "x"}, {"details_md": "x"}, {"priority": BacklogPriority.P3}],
)
def test_text_changed_elsewhere_is_never_overwritten(backlog, item, change):
    changed = backlog.update_item(item.item_id, **change)
    with pytest.raises(BacklogItemChangedError):
        backlog.revise_item(item.item_id, content_rev(item), **NEW)
    assert backlog.get_item(item.item_id) == changed


def test_saving_the_same_text_again_is_not_a_conflict(backlog, item):
    first = backlog.revise_item(item.item_id, content_rev(item), **NEW)
    assert backlog.revise_item(item.item_id, content_rev(item), **NEW) == first


def test_of_two_saves_at_once_only_one_wins(backlog, item):
    base, results = content_rev(item), []
    gate = threading.Barrier(2)

    def save(title: str) -> None:
        gate.wait()
        try:
            backlog.revise_item(item.item_id, base, **{**NEW, "title": title})
            results.append(title)
        except BacklogItemChangedError:
            pass

    threads = [threading.Thread(target=save, args=(title,)) for title in ("A", "B")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results == [backlog.get_item(item.item_id).title]


def test_revising_checks_what_it_is_given(backlog, item):
    with pytest.raises(ValueError):
        backlog.revise_item(item.item_id, content_rev(item), **{**NEW, "title": "  "})
    with pytest.raises(BacklogItemNotFoundError):
        backlog.revise_item("bl-no", content_rev(item), **NEW)


def test_import_keeps_what_was_revised(backlog, tmp_path):
    source = tmp_path / "docs" / "brain" / "backlog.md"
    source.parent.mkdir(parents=True)
    text = "## Standalone Features\n\n### [ ] Cola [P1]\n<!-- key: cola -->\noriginal\n"
    source.write_text(text)
    backlog.import_from_markdown("demo", tmp_path)
    child = backlog.list_items()[0]
    backlog.revise_item(child.item_id, content_rev(child), **NEW)
    source.write_text(text.replace("original", "cambiado en el archivo"))
    report = backlog.import_from_markdown("demo", tmp_path)
    assert backlog.get_item(child.item_id).details_md == NEW["details_md"]
    assert report.conflicts
