"""Real SQLite queue, reopened as a second worker would do."""

from pathlib import Path
from tempfile import TemporaryDirectory


def break_rule(source: Path) -> None:
    store = source / "compass_factory" / "adapters" / "sqlite_store.py"
    text = store.read_text(encoding="utf-8")
    broken = text.replace("t.depends_on_task_id IS NULL OR dep.status = ?", "1 OR dep.status = ?")
    assert broken != text, "dependency filter not found"
    store.write_text(broken, encoding="utf-8")


def observe(data: dict) -> str:
    from compass_factory.adapters.sqlite_store import SqliteTaskStore
    from compass_factory.core.models import TaskStatus

    with TemporaryDirectory(dir=Path.cwd()) as folder:
        database = Path(folder) / "queue.db"
        queue = SqliteTaskStore(database)
        queue.initialize()
        for task_id, parent in data["tasks"]:
            queue.create_task(task_id, folder, task_id, depends_on_task_id=parent)
        if paused := data.get("paused"):
            queue.transition_task(paused, TaskStatus.RUNNING)
            queue.pause_for_cooldown(paused, "2026-01-01T00:00:00+00:00")
        worker = SqliteTaskStore(database)
        worker.initialize()

        def claim() -> str:
            task = worker.claim_next_runnable_task()
            return task.task_id if task is not None else "idle"

        order = [claim() for _ in range(data["claims"])]
        worker.transition_task(data["complete"], TaskStatus.COMPLETED)
        return " ".join([*order, claim()])
