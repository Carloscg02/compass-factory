"""Observe task claims after reopening the candidate's SQLite queue."""

import sys
from pathlib import Path
from tempfile import TemporaryDirectory


def main() -> None:
    sys.path.insert(0, str(Path.cwd() / "src"))
    from compass_factory.adapters.sqlite_store import SqliteTaskStore
    from compass_factory.core.models import TaskStatus

    with TemporaryDirectory(dir="/tmp") as repo:
        db = Path(repo) / "factory.db"
        queue = SqliteTaskStore(db)
        queue.initialize()
        queue.create_task("parent", repo, "Build package")
        queue.create_task("child", repo, "Publish package", depends_on_task_id="parent")
        queue.create_task("independent", repo, "Update docs")

        worker = SqliteTaskStore(db)
        worker.initialize()

        def claim() -> str:
            task = worker.claim_next_runnable_task()
            return task.task_id if task is not None else "idle"

        before = [claim() for _ in range(3)]
        worker.transition_task("parent", TaskStatus.COMPLETED)
        print(*before, claim())


if __name__ == "__main__":
    main()
