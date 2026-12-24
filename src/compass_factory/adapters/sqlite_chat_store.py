"""Chat threads in their own SQLite file, plus the revision counter used to resume clients.

A client that knows revision N asks for everything changed after N and receives whole items, so
there is no event journal to prune and applying the same answer twice is harmless.
"""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from collections.abc import Collection, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from compass_factory.ports.chat import Row, StoreError

SCHEMA = """
CREATE TABLE IF NOT EXISTS threads (
  id TEXT PRIMARY KEY, title TEXT NOT NULL, agent TEXT NOT NULL, repo TEXT NOT NULL,
  session_id TEXT, status TEXT NOT NULL DEFAULT 'idle', rev INTEGER NOT NULL,
  created_at REAL NOT NULL, updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS items (
  id TEXT PRIMARY KEY, thread_id TEXT NOT NULL REFERENCES threads(id), pos INTEGER NOT NULL,
  rev INTEGER NOT NULL, kind TEXT NOT NULL, body TEXT NOT NULL DEFAULT '',
  data TEXT NOT NULL DEFAULT '{}', status TEXT NOT NULL, client_id TEXT UNIQUE,
  created_at REAL NOT NULL, UNIQUE (thread_id, pos)
);
CREATE INDEX IF NOT EXISTS items_rev ON items (thread_id, rev);
CREATE TABLE IF NOT EXISTS thread_items (
  thread_id TEXT NOT NULL REFERENCES threads(id), item_id TEXT NOT NULL,
  relation TEXT NOT NULL CHECK (relation IN ('about','created')), title TEXT NOT NULL,
  context TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL DEFAULT 'card',
  PRIMARY KEY (thread_id, relation, item_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS one_about ON thread_items (thread_id) WHERE relation='about';
CREATE INDEX IF NOT EXISTS threads_of_item ON thread_items (item_id);
"""

_THREADS = (
    "SELECT t.*, a.item_id AS about_id, a.title AS about_title, a.kind AS about_kind FROM threads t"
    " LEFT JOIN thread_items a ON a.thread_id=t.id AND a.relation='about'"
)
# What a thread can be about, and how its identifier is called outside.
_ABOUT = {"card": "item_id", "task": "task_id"}
_THREAD_FIELDS = frozenset({"session_id", "status"})


class SqliteChatStore:
    """Single-process store: the chat service is its only writer."""

    def __init__(self, path: Path) -> None:
        self._db = sqlite3.connect(path, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=NORMAL")
        self._db.executescript(SCHEMA)
        self._migrate()
        self._rev: int = self._db.execute(
            "SELECT max(coalesce((SELECT max(rev) FROM items),0),"
            "coalesce((SELECT max(rev) FROM threads),0))"
        ).fetchone()[0]
        self._saved_rev = self._rev

    def _migrate(self) -> None:
        # Until spec 50 a thread could only be about a backlog item.
        columns = {row["name"] for row in self._db.execute("PRAGMA table_info(thread_items)")}
        if "kind" not in columns:
            self._db.execute(
                "ALTER TABLE thread_items ADD COLUMN kind TEXT NOT NULL DEFAULT 'card'"
            )

    @property
    def rev(self) -> int:
        return self._rev

    def close(self) -> None:
        self._db.close()

    def _next(self) -> int:
        self._rev += 1
        return self._rev

    def _write(self, sql: str, values: tuple[Any, ...]) -> None:
        try:
            self._db.execute(sql, values)
        except sqlite3.Error as exc:
            if not self._db.in_transaction:
                self._rev = self._saved_rev
            raise StoreError(str(exc)) from exc
        if not self._db.in_transaction:
            self._saved_rev = self._rev

    @staticmethod
    def _item(row: sqlite3.Row) -> Row:
        item = dict(row)
        item["data"] = json.loads(item["data"])
        return item

    def create_thread(self, agent: str, repo: str, title: str) -> Row:
        thread_id, now = uuid.uuid4().hex, time.time()
        self._write(
            "INSERT INTO threads (id,title,agent,repo,rev,created_at,updated_at)"
            " VALUES (?,?,?,?,?,?,?)",
            (thread_id, title, agent, repo, self._next(), now, now),
        )
        return self._thread(thread_id)

    def _thread(self, thread_id: str) -> Row:
        thread = self.thread(thread_id)
        if thread is None:
            raise KeyError(thread_id)
        return thread

    def thread(self, thread_id: str) -> Row | None:
        row = self._db.execute(f"{_THREADS} WHERE t.id=?", (thread_id,)).fetchone()
        return self._with_about(row) if row else None

    @staticmethod
    def _with_about(row: sqlite3.Row) -> Row:
        thread = dict(row)
        about_id, title = thread.pop("about_id"), thread.pop("about_title")
        kind = thread.pop("about_kind")
        thread["about"] = {_ABOUT[kind]: about_id, "title": title} if about_id else None
        return thread

    def threads(self, item_id: str | None = None, kind: str = "card") -> list[Row]:
        """The newest threads, or those that discuss a task or discuss or created an item."""
        rows = self._db.execute(
            f"{_THREADS} WHERE ? IS NULL OR t.id IN"
            " (SELECT thread_id FROM thread_items WHERE item_id=? AND kind=?)"
            " ORDER BY t.updated_at DESC LIMIT 200",
            (item_id, item_id, kind),
        )
        return [self._with_about(row) for row in rows]

    def link(self, thread_id: str, relation: str, about: Row) -> None:
        """Relate a thread to a backlog item or a task. Again with the same one updates its text."""
        kind = "task" if "task_id" in about else "card"
        text = (about["title"], about.get("context", ""))
        self._write(
            "INSERT INTO thread_items (thread_id,item_id,kind,relation,title,context)"
            " VALUES (?,?,?,?,?,?) ON CONFLICT (thread_id,relation,item_id)"
            " DO UPDATE SET title=excluded.title, context=excluded.context",
            (thread_id, about[_ABOUT[kind]], kind, relation, *text),
        )

    def about_context(self, thread_id: str) -> str:
        row = self._db.execute(
            "SELECT context FROM thread_items WHERE thread_id=? AND relation='about'", (thread_id,)
        ).fetchone()
        return row[0] if row else ""

    def update_thread(self, thread_id: str, **fields: Any) -> Row:
        if not fields.keys() <= _THREAD_FIELDS:
            raise ValueError("unknown thread field")
        sets = ",".join(f"{name}=?" for name in fields)
        self._write(
            f"UPDATE threads SET {sets},rev=?,updated_at=? WHERE id=?",
            (*fields.values(), self._next(), time.time(), thread_id),
        )
        return self._thread(thread_id)

    def add_item(
        self,
        thread_id: str,
        kind: str,
        *,
        body: str = "",
        data: Row | None = None,
        status: str = "done",
        client_id: str | None = None,
    ) -> Row:
        item_id = uuid.uuid4().hex
        self._write(
            "INSERT INTO items (id,thread_id,pos,rev,kind,body,data,status,client_id,created_at)"
            " VALUES (?,?,(SELECT coalesce(max(pos),0)+1 FROM items WHERE thread_id=?),"
            "?,?,?,?,?,?,?)",
            (
                item_id,
                thread_id,
                thread_id,
                self._next(),
                kind,
                body,
                json.dumps(data or {}, ensure_ascii=False),
                status,
                client_id,
                time.time(),
            ),
        )
        return self.item(item_id)

    def item(self, item_id: str) -> Row:
        row = self._db.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
        if row is None:
            raise KeyError(item_id)
        return self._item(row)

    def last_note(self, thread_id: str, reason: str) -> Row | None:
        row = self._db.execute(
            "SELECT * FROM items WHERE thread_id=? AND kind='note'"
            " AND json_extract(data,'$.reason')=? ORDER BY pos DESC LIMIT 1",
            (thread_id, reason),
        ).fetchone()
        return self._item(row) if row else None

    def append(self, item_id: str, text: str) -> int:
        rev = self._next()
        self._write("UPDATE items SET body=body||?,rev=? WHERE id=?", (text, rev, item_id))
        return rev

    def update_item(
        self, item_id: str, *, status: str | None = None, data: Row | None = None
    ) -> Row:
        encoded = json.dumps(data, ensure_ascii=False) if data is not None else None
        self._write(
            "UPDATE items SET status=coalesce(?,status),data=coalesce(?,data),rev=? WHERE id=?",
            (status, encoded, self._next(), item_id),
        )
        return self.item(item_id)

    def by_client_id(self, client_id: str) -> Row | None:
        row = self._db.execute("SELECT * FROM items WHERE client_id=?", (client_id,)).fetchone()
        return self._item(row) if row else None

    def page(self, thread_id: str, *, before: int | None = None, limit: int = 60) -> list[Row]:
        rows = self._db.execute(
            "SELECT * FROM items WHERE thread_id=? AND (? IS NULL OR pos<?)"
            " ORDER BY pos DESC LIMIT ?",
            (thread_id, before, before, limit),
        ).fetchall()
        return [self._item(row) for row in reversed(rows)]

    def changed_since(self, thread_id: str, rev: int) -> list[Row]:
        rows = self._db.execute(
            "SELECT * FROM items WHERE thread_id=? AND rev>? ORDER BY pos", (thread_id, rev)
        )
        return [self._item(row) for row in rows]

    def transcript(self, thread_id: str, max_chars: int) -> str:
        """The conversation as kband knows it. When it does not fit, the newest part is kept."""
        rows = self._db.execute(
            "SELECT kind,body FROM items WHERE thread_id=? AND kind IN ('user','text','draft')"
            " AND body<>'' ORDER BY pos DESC",
            (thread_id,),
        )
        parts: list[str] = []
        used = 0
        for kind, body in rows:
            part = f"[{'usuario' if kind == 'user' else 'agente'}]\n{body}"
            if parts and used + len(part) > max_chars:
                break
            parts.append(part[-max_chars:])
            used += len(part)
        return "\n\n".join(reversed(parts))

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """All or nothing. Nested uses join the outer one."""
        if self._db.in_transaction:
            yield
            return
        try:
            self._db.execute("BEGIN IMMEDIATE")
            yield
            self._db.execute("COMMIT")
            self._saved_rev = self._rev
        except BaseException as exc:
            if self._db.in_transaction:
                self._db.execute("ROLLBACK")
            # Clients resume by revision: one that was never saved must not reach them.
            self._rev = self._saved_rev
            if isinstance(exc, sqlite3.Error):
                raise StoreError(str(exc)) from exc
            raise

    def recover(self, reason: str, active: Collection[str] = ()) -> list[str]:
        """Close the turns nobody is running any more. Returns their threads."""
        rows = self._db.execute("SELECT id FROM threads WHERE status='running'").fetchall()
        stale = [row["id"] for row in rows if row["id"] not in active]
        for thread_id in stale:
            with self.transaction():
                for (item_id,) in self._db.execute(
                    "SELECT id FROM items WHERE thread_id=? AND status='open'", (thread_id,)
                ).fetchall():
                    self.update_item(item_id, status="interrupted")
                self.add_item(thread_id, "end", data={"reason": reason}, status="failed")
                self.update_thread(thread_id, status="idle")
        return stale
