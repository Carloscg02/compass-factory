"""Chat threads in their own SQLite file, plus the revision counter used to resume clients.

A client that knows revision N asks for everything changed after N and receives whole items, so
there is no event journal to prune and applying the same answer twice is harmless.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import time
import unicodedata
import uuid
from collections.abc import Collection, Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any

from compass_factory.ports.chat import NoRoom, Row, StoreError

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS threads (
  id TEXT PRIMARY KEY, title TEXT NOT NULL, agent TEXT NOT NULL, repo TEXT NOT NULL,
  session_id TEXT, status TEXT NOT NULL DEFAULT 'idle', rev INTEGER NOT NULL,
  created_at REAL NOT NULL, updated_at REAL NOT NULL, options TEXT NOT NULL DEFAULT '{}',
  work TEXT, schedule TEXT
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
-- Sessions the agent still keeps and no thread uses any more.
CREATE TABLE IF NOT EXISTS leftovers (
  agent TEXT NOT NULL, session_id TEXT NOT NULL, PRIMARY KEY (agent, session_id)
);
-- The highest revision of what was deleted: using it again would make clients skip changes.
CREATE TABLE IF NOT EXISTS counter (id INTEGER PRIMARY KEY CHECK (id=1), rev INTEGER NOT NULL);
-- What was sent to be looked at. Without a thread: uploaded, and its message not sent yet.
CREATE TABLE IF NOT EXISTS images (
  id TEXT PRIMARY KEY, thread_id TEXT, type TEXT NOT NULL, data BLOB NOT NULL,
  created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS images_of ON images (thread_id);
-- Where to tell the person that an answer is ready.
CREATE TABLE IF NOT EXISTS devices (
  endpoint TEXT PRIMARY KEY, contact TEXT NOT NULL, seen_at REAL NOT NULL
);
"""

_THREADS = (
    "SELECT t.*, a.item_id AS about_id, a.title AS about_title, a.kind AS about_kind FROM threads t"
    " LEFT JOIN thread_items a ON a.thread_id=t.id AND a.relation='about'"
)
# What a thread can be about, and how its identifier is called outside.
_ABOUT = {"card": "item_id", "task": "task_id"}
_THREAD_FIELDS = frozenset({"session_id", "status", "work"})
_FOUND = 50
_DEVICES = 20
_ALL_IMAGES = 300 * 1024 * 1024
_UNSENT = 24 * 3600


def _fold(text: str) -> str:
    """Without capitals or accents."""
    if text.isascii():
        return text.lower()
    plain = unicodedata.normalize("NFD", text)
    return "".join(char for char in plain if not unicodedata.combining(char)).casefold()


def _excerpt(text: str, word: str) -> list[str]:
    """What comes before, the word as it was written, and what comes after."""
    start, folded = _fold(text).find(word), 0
    marks = [len(text), len(text)]
    for index, char in enumerate(text):
        # Folding changes lengths, so the place is found letter by letter.
        if folded <= start:
            marks[0] = index
        if folded >= start + len(word) and _fold(char):  # A loose accent belongs to its letter.
            marks[1] = index
            break
        folded += len(_fold(char))
    begin, end = marks
    before, after = text[max(0, begin - 40) : begin], text[end : end + 120]
    before = ("…" if begin > 40 else "") + " ".join(f"{before}|".split())[:-1]
    after = " ".join(f"|{after}".split())[1:] + ("…" if end + 120 < len(text) else "")
    return [before, " ".join(text[begin:end].split()), after]


class SqliteChatStore:
    """Single-process store: the chat service is its only writer."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._db = sqlite3.connect(path, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=NORMAL")
        # Always, not only while deleting: an answer that grows leaves copies of itself behind.
        self._db.execute("PRAGMA secure_delete=ON")
        self._db.executescript(SCHEMA)
        self._compact()
        self._untrimmed = True
        self._migrate()
        self._rev: int = self._db.execute(
            "SELECT max(coalesce((SELECT max(rev) FROM items),0),"
            "coalesce((SELECT max(rev) FROM threads),0),coalesce((SELECT rev FROM counter),0))"
        ).fetchone()[0]
        self._saved_rev = self._rev

    def _compact(self) -> None:
        """Once: what was left behind before ``secure_delete``. If it fails, at the next start."""
        if self._db.execute("PRAGMA user_version").fetchone()[0] == 0:
            try:
                self._db.execute("VACUUM")
                self._db.execute("PRAGMA user_version=1")
            except sqlite3.Error:
                log.exception("the chat database could not be compacted")

    def _migrate(self) -> None:
        # Until spec 50 a thread could only be about a backlog item.
        columns = {row["name"] for row in self._db.execute("PRAGMA table_info(thread_items)")}
        if "kind" not in columns:
            self._db.execute(
                "ALTER TABLE thread_items ADD COLUMN kind TEXT NOT NULL DEFAULT 'card'"
            )
        # Until spec 56 the model of a thread could not be chosen, until 57 it only read, and
        # until 61 it did not repeat.
        columns = {row["name"] for row in self._db.execute("PRAGMA table_info(threads)")}
        for name, kind in (
            ("options", "TEXT NOT NULL DEFAULT '{}'"),
            ("work", "TEXT"),
            ("schedule", "TEXT"),
        ):
            if name not in columns:
                self._db.execute(f"ALTER TABLE threads ADD COLUMN {name} {kind}")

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
        thread["options"] = json.loads(thread["options"])
        thread["work"] = json.loads(thread["work"]) if thread["work"] else None
        thread["schedule"] = json.loads(thread["schedule"]) if thread["schedule"] else None
        about_id, title = thread.pop("about_id"), thread.pop("about_title")
        kind = thread.pop("about_kind")
        thread["about"] = {_ABOUT[kind]: about_id, "title": title} if about_id else None
        return thread

    def copies(self) -> dict[str, str]:
        """Every copy in use and the agent that works in it."""
        rows = self._db.execute("SELECT agent,work FROM threads WHERE work IS NOT NULL")
        found = {json.loads(work)["copy"]: agent for agent, work in rows}
        found.pop("", None)
        return found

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
        if fields.get("work") is not None:
            fields["work"] = json.dumps(fields["work"])
        with self.transaction():
            if "session_id" in fields:
                self._leave_session(thread_id, fields["session_id"])
            self._write(
                f"UPDATE threads SET {sets},rev=?,updated_at=? WHERE id=?",
                (*fields.values(), self._next(), time.time(), thread_id),
            )
        return self._thread(thread_id)

    def choose(self, thread_id: str, options: dict[str, str]) -> Row:
        """What the person has chosen of what its agent offers. It is not activity either."""
        self._write(
            "UPDATE threads SET options=?,rev=? WHERE id=?",
            (json.dumps(options), self._next(), thread_id),
        )
        return self._thread(thread_id)

    def plan(self, thread_id: str, schedule: Row | None) -> Row:
        """When it is asked again by itself, and what. Without it, never. It is not activity."""
        saved = json.dumps(schedule, ensure_ascii=False) if schedule else None
        self._write(
            "UPDATE threads SET schedule=?,rev=? WHERE id=?", (saved, self._next(), thread_id)
        )
        return self._thread(thread_id)

    def due(self, now: float) -> list[Row]:
        """The threads whose time has come, the one that has waited the longest first."""
        rows = self._db.execute(
            f"{_THREADS} WHERE json_extract(t.schedule,'$.next_at')<=?"
            " ORDER BY json_extract(t.schedule,'$.next_at')",
            (now,),
        )
        return [self._with_about(row) for row in rows]

    def untold(self) -> list[Row]:
        """Those whose second try was cut, with nobody told of the first failure."""
        rows = self._db.execute(f"{_THREADS} WHERE json_extract(t.schedule,'$.untold')")
        return [self._with_about(row) for row in rows]

    def rename(self, thread_id: str, title: str) -> Row:
        """It is not activity: the thread keeps its place in the list."""
        self._write("UPDATE threads SET title=?,rev=? WHERE id=?", (title, self._next(), thread_id))
        return self._thread(thread_id)

    def delete_thread(self, thread_id: str) -> None:
        """Remove a thread and what was said. The text stays in the journal until ``trim``."""
        with self.transaction():
            self._leave_session(thread_id, None)
            for table, column in [
                ("thread_items", "thread_id"),
                ("images", "thread_id"),
                ("items", "thread_id"),
                ("threads", "id"),
            ]:
                self._write(f"DELETE FROM {table} WHERE {column}=?", (thread_id,))
            self._write("INSERT OR REPLACE INTO counter (id,rev) VALUES (1,?)", (self._next(),))
        self._untrimmed = True

    def trim(self) -> bool:
        """Empty the journal after a deletion. False while a search is still reading it."""
        if self._untrimmed:
            self._db.execute("PRAGMA busy_timeout=0")  # Waiting here would stop every answer.
            try:
                row = self._db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
                self._untrimmed = bool(row[0])
            finally:
                self._db.execute("PRAGMA busy_timeout=5000")
        return not self._untrimmed

    def _leave_session(self, thread_id: str, new: str | None) -> None:
        self._write(
            "INSERT OR IGNORE INTO leftovers SELECT agent,session_id FROM threads"
            " WHERE id=? AND session_id IS NOT NULL AND session_id IS NOT ?",
            (thread_id, new),
        )

    def leftovers(self) -> list[tuple[str, str]]:
        return [tuple(row) for row in self._db.execute("SELECT agent,session_id FROM leftovers")]

    def drop_leftover(self, agent: str, session_id: str) -> None:
        self._write("DELETE FROM leftovers WHERE agent=? AND session_id=?", (agent, session_id))

    def add_image(self, kind: str, data: bytes) -> str:
        """Keep an image until its message arrives. NoRoom when there are too many already."""
        used = self._db.execute("SELECT coalesce(sum(length(data)),0) FROM images").fetchone()[0]
        if used + len(data) > _ALL_IMAGES:
            raise NoRoom
        image_id = uuid.uuid4().hex
        self._write(
            "INSERT INTO images (id,type,data,created_at) VALUES (?,?,?,?)",
            (image_id, kind, data, time.time()),
        )
        return image_id

    def attach(self, thread_id: str, images: Collection[str]) -> None:
        """Make them part of a thread. KeyError if one is gone or belongs to another."""
        for image_id in dict.fromkeys(images):
            row = self._db.execute("SELECT thread_id FROM images WHERE id=?", (image_id,))
            found = row.fetchone()
            if found is None or found[0] not in (None, thread_id):
                raise KeyError(image_id)
            self._write("UPDATE images SET thread_id=? WHERE id=?", (thread_id, image_id))

    def image(self, image_id: str) -> tuple[str, bytes] | None:
        """Its type and its content."""
        row = self._db.execute("SELECT type,data FROM images WHERE id=?", (image_id,)).fetchone()
        return tuple(row) if row else None

    def last_images(self, thread_id: str, limit: int) -> list[str]:
        """The last ones that were sent, in order."""
        found: list[str] = []
        for (data,) in self._db.execute(
            "SELECT data FROM items WHERE thread_id=? AND kind='user'"
            " AND json_extract(data,'$.images') IS NOT NULL ORDER BY pos DESC LIMIT ?",
            (thread_id, limit),
        ):
            # A message that was tried again repeats them.
            found = [i for i in json.loads(data)["images"] if i not in found] + found
        return found[-limit:]

    def drop_unsent_images(self) -> None:
        """Those whose message never came, or whose thread was deleted by an older version."""
        cursor = self._db.execute(
            "DELETE FROM images WHERE (thread_id IS NULL AND created_at<?)"
            " OR (thread_id IS NOT NULL AND thread_id NOT IN (SELECT id FROM threads))",
            (time.time() - _UNSENT,),
        )
        self._untrimmed = self._untrimmed or cursor.rowcount > 0

    def spent(self, charges: Collection[str]) -> dict[str, int]:
        """The tokens of the answers that were charged with these reservations."""
        rows = self._db.execute(
            "SELECT json_extract(data,'$.charge'),json_extract(data,'$.tokens') FROM items"
            " WHERE kind='end' AND json_extract(data,'$.tokens')>0"
            " AND json_extract(data,'$.charge') IN (SELECT value FROM json_each(?))",
            (json.dumps(list(charges)),),
        )
        return {row[0]: row[1] for row in rows}

    def devices(self) -> list[tuple[str, str]]:
        """The address of each one, and the contact its service was given."""
        return [tuple(row) for row in self._db.execute("SELECT endpoint,contact FROM devices")]

    def add_device(self, endpoint: str, contact: str) -> None:
        with self.transaction():
            self._write(
                "INSERT OR REPLACE INTO devices (endpoint,contact,seen_at) VALUES (?,?,?)",
                (endpoint, contact, time.time()),
            )
            self._write(
                "DELETE FROM devices WHERE endpoint NOT IN"
                " (SELECT endpoint FROM devices ORDER BY seen_at DESC LIMIT ?)",
                (_DEVICES,),
            )

    def drop_device(self, endpoint: str) -> None:
        self._write("DELETE FROM devices WHERE endpoint=?", (endpoint,))

    def search(self, text: str) -> list[Row]:
        """The newest threads that hold every word, each with ``match``: where, or None if only
        its title does. Safe from any thread: it reads through its own connection."""
        words = set(_fold(text).split())
        found: list[Row] = []
        with closing(sqlite3.connect(f"{self._path.resolve().as_uri()}?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            for row in db.execute(f"{_THREADS} ORDER BY t.updated_at DESC"):
                thread = self._with_about(row)
                title = _fold(f"{thread['title']} {(thread['about'] or {}).get('title', '')}")
                seen = {word for word in words if word in title}
                best: set[str] = set()
                for (body,) in db.execute(
                    "SELECT body FROM items WHERE thread_id=? AND kind IN ('user','text','draft')"
                    " ORDER BY pos DESC",
                    (thread["id"],),
                ):
                    folded = _fold(body)
                    here = {word for word in words if word in folded}
                    if len(here) > len(best):
                        best, source = here, body
                    if best == words:
                        break
                    seen |= here
                if words and seen | best == words:
                    match = _excerpt(source, max(best, key=len)) if best else None
                    found.append({**thread, "match": match})
                    if len(found) == _FOUND:
                        break
        return found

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

    def answered(self, thread_id: str) -> bool:
        """Whether an agent has already taken part, well or badly."""
        found = "SELECT 1 FROM items WHERE thread_id=? AND kind='end' LIMIT 1"
        return self._db.execute(found, (thread_id,)).fetchone() is not None

    def append(self, item_id: str, text: str) -> int:
        rev = self._next()
        self._write("UPDATE items SET body=body||?,rev=? WHERE id=?", (text, rev, item_id))
        return rev

    def update_item(
        self,
        item_id: str,
        *,
        status: str | None = None,
        data: Row | None = None,
        body: str | None = None,
    ) -> Row:
        encoded = json.dumps(data, ensure_ascii=False) if data is not None else None
        self._write(
            "UPDATE items SET status=coalesce(?,status),data=coalesce(?,data),"
            "body=coalesce(?,body),rev=? WHERE id=?",
            (status, encoded, body, self._next(), item_id),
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
            "SELECT kind,body,coalesce(json_array_length(data,'$.images'),0),"
            "json_extract(data,'$.arranged') FROM items"
            " WHERE thread_id=? AND kind IN ('user','text','draft') ORDER BY pos DESC",
            (thread_id,),
        )
        parts: list[str] = []
        used = 0
        for kind, body, images, arranged in rows:
            if arranged:  # Otherwise it would look like a question that nobody answered.
                body = f"(Al programar la tarea periódica.)\n{body}"
            if images:
                body = f"(Con {images} {'imagen' if images == 1 else 'imágenes'}.)\n{body}"
            if not body:
                continue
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
