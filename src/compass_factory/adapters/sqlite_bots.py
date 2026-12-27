"""Connected bots, their proposals and their calls, in the same SQLite file as everything else."""

from __future__ import annotations

import sqlite3
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from compass_factory.core.bots import (
    Bot,
    BotCall,
    BotLevel,
    DailyLimitReached,
    Grant,
    Proposal,
    ProposalStatus,
    title_key,
)

_KEPT_CALLS = 500  # Per bot.
_SCHEMA = """
CREATE TABLE IF NOT EXISTS bots (
    bot_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    key_hash TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    last_used_at TEXT,
    revoked_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_bots_active_name
ON bots (name COLLATE NOCASE) WHERE revoked_at IS NULL;
CREATE TABLE IF NOT EXISTS bot_grants (
    bot_id TEXT NOT NULL REFERENCES bots(bot_id) ON DELETE CASCADE,
    repo_alias TEXT NOT NULL,
    level TEXT NOT NULL,
    daily_proposals INTEGER NOT NULL,
    daily_launches INTEGER NOT NULL,
    PRIMARY KEY (bot_id, repo_alias)
);
CREATE TABLE IF NOT EXISTS bot_proposals (
    proposal_id TEXT PRIMARY KEY,
    bot_id TEXT NOT NULL REFERENCES bots(bot_id),
    repo_alias TEXT NOT NULL,
    title TEXT NOT NULL,
    title_key TEXT NOT NULL,
    reason TEXT NOT NULL,
    details TEXT NOT NULL,
    status TEXT NOT NULL,
    item_id TEXT,
    created_at TEXT NOT NULL,
    UNIQUE (repo_alias, title_key)
);
CREATE TABLE IF NOT EXISTS bot_launches (
    launch_id INTEGER PRIMARY KEY,
    bot_id TEXT NOT NULL REFERENCES bots(bot_id),
    repo_alias TEXT NOT NULL,
    item_id TEXT NOT NULL,
    at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS bot_calls (
    call_id INTEGER PRIMARY KEY,
    bot_id TEXT NOT NULL REFERENCES bots(bot_id),
    at TEXT NOT NULL,
    tool TEXT NOT NULL,
    repo_alias TEXT,
    outcome TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_bot_calls ON bot_calls (bot_id, call_id);
"""
_PROPOSALS = "SELECT p.*, b.name AS bot_name FROM bot_proposals p JOIN bots b USING (bot_id)"


def _now() -> str:
    return datetime.now(UTC).isoformat()


class SqliteBotStore:
    """Implements ``BotStorePort``."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path

    def initialize(self) -> None:
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(_SCHEMA)

    @contextmanager
    def _connect(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self._db_path, timeout=30.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys=ON;")
            if write:
                conn.execute("BEGIN IMMEDIATE;")
            yield conn
            if write:
                conn.execute("COMMIT;")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise
        finally:
            conn.close()

    # ---- Bots --------------------------------------------------------------------------------

    def create_bot(self, name: str, key_hash: str, grants: Sequence[Grant]) -> Bot:
        bot_id = uuid.uuid4().hex[:12]
        with self._connect(write=True) as conn:
            self._name_is_free(conn, name, bot_id)
            conn.execute(
                "INSERT INTO bots (bot_id, name, key_hash, created_at) VALUES (?, ?, ?, ?)",
                (bot_id, name, key_hash, _now()),
            )
            self._write_grants(conn, bot_id, grants)
            return self._bot(conn, bot_id)

    @staticmethod
    def _name_is_free(conn: sqlite3.Connection, name: str, bot_id: str) -> None:
        if conn.execute(
            "SELECT 1 FROM bots WHERE name = ? COLLATE NOCASE AND revoked_at IS NULL"
            " AND bot_id <> ?",
            (name, bot_id),
        ).fetchone():
            raise ValueError(f"Ya hay un bot que se llama «{name}».")

    @staticmethod
    def _write_grants(conn: sqlite3.Connection, bot_id: str, grants: Sequence[Grant]) -> None:
        conn.execute("DELETE FROM bot_grants WHERE bot_id = ?", (bot_id,))
        conn.executemany(
            "INSERT INTO bot_grants VALUES (?, ?, ?, ?, ?)",
            [
                (bot_id, g.repo_alias, g.level.value, g.daily_proposals, g.daily_launches)
                for g in grants
            ],
        )

    @staticmethod
    def _bot(conn: sqlite3.Connection, bot_id: str) -> Bot | None:
        row = conn.execute(
            "SELECT * FROM bots WHERE bot_id = ? AND revoked_at IS NULL", (bot_id,)
        ).fetchone()
        if row is None:
            return None
        grants = conn.execute(
            "SELECT * FROM bot_grants WHERE bot_id = ? ORDER BY repo_alias", (bot_id,)
        )
        return Bot(
            bot_id=row["bot_id"],
            name=row["name"],
            created_at=row["created_at"],
            last_used_at=row["last_used_at"],
            grants=tuple(
                Grant(
                    g["repo_alias"],
                    BotLevel(g["level"]),
                    g["daily_proposals"],
                    g["daily_launches"],
                )
                for g in grants
            ),
        )

    def list_bots(self) -> list[Bot]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT bot_id FROM bots WHERE revoked_at IS NULL ORDER BY created_at"
            ).fetchall()
            return [bot for row in rows if (bot := self._bot(conn, row["bot_id"]))]

    def get_bot(self, bot_id: str) -> Bot | None:
        with self._connect() as conn:
            return self._bot(conn, bot_id)

    def bot_by_key(self, key_hash: str) -> Bot | None:
        with self._connect() as conn:
            # Read first: anyone can send a wrong key, and that must not hold up the factory.
            row = conn.execute(
                "SELECT bot_id FROM bots WHERE key_hash = ? AND revoked_at IS NULL", (key_hash,)
            ).fetchone()
            if row is None:
                return None
            conn.execute(
                "UPDATE bots SET last_used_at = ? WHERE bot_id = ?", (_now(), row["bot_id"])
            )
            return self._bot(conn, row["bot_id"])

    def update_bot(
        self, bot_id: str, *, name: str | None, grants: Sequence[Grant] | None
    ) -> Bot | None:
        with self._connect(write=True) as conn:
            if self._bot(conn, bot_id) is None:
                return None
            if name is not None:
                self._name_is_free(conn, name, bot_id)
                conn.execute("UPDATE bots SET name = ? WHERE bot_id = ?", (name, bot_id))
            if grants is not None:
                self._write_grants(conn, bot_id, grants)
            return self._bot(conn, bot_id)

    def revoke_bot(self, bot_id: str) -> bool:
        with self._connect(write=True) as conn:
            return (
                conn.execute(
                    "UPDATE bots SET revoked_at = ? WHERE bot_id = ? AND revoked_at IS NULL",
                    (_now(), bot_id),
                ).rowcount
                == 1
            )

    # ---- Proposals ---------------------------------------------------------------------------

    def add_proposal(self, proposal: Proposal, *, limit: int, since: str) -> tuple[str, str] | None:
        wanted = title_key(proposal.title)
        with self._connect(write=True) as conn:
            for row in conn.execute(
                "SELECT item_id, title FROM backlog_items WHERE repo_alias = ?",
                (proposal.repo_alias,),
            ):
                if title_key(row["title"]) == wanted:
                    return "backlog", row["item_id"]
            row = conn.execute(
                "SELECT proposal_id FROM bot_proposals WHERE repo_alias = ? AND title_key = ?",
                (proposal.repo_alias, wanted),
            ).fetchone()
            if row:
                return "proposal", row["proposal_id"]
            bot_id, repo = proposal.bot_id, proposal.repo_alias
            if self._used(conn, "bot_proposals", "created_at", bot_id, repo, since) >= limit:
                raise DailyLimitReached
            conn.execute(
                "INSERT INTO bot_proposals VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)",
                (
                    proposal.proposal_id,
                    proposal.bot_id,
                    proposal.repo_alias,
                    proposal.title,
                    wanted,
                    proposal.reason,
                    proposal.details,
                    ProposalStatus.PENDING.value,
                    proposal.created_at,
                ),
            )
            return None

    @staticmethod
    def _used(
        conn: sqlite3.Connection, table: str, at: str, bot_id: str, repo: str, since: str
    ) -> int:
        return conn.execute(
            f"SELECT COUNT(*) FROM {table} WHERE bot_id = ? AND repo_alias = ? AND {at} >= ?",
            (bot_id, repo, since),
        ).fetchone()[0]

    @staticmethod
    def _proposal(row: sqlite3.Row) -> Proposal:
        return Proposal(
            proposal_id=row["proposal_id"],
            bot_id=row["bot_id"],
            bot_name=row["bot_name"],
            repo_alias=row["repo_alias"],
            title=row["title"],
            reason=row["reason"],
            details=row["details"],
            created_at=row["created_at"],
            status=ProposalStatus(row["status"]),
            item_id=row["item_id"],
        )

    def get_proposal(self, proposal_id: str) -> Proposal | None:
        with self._connect() as conn:
            row = conn.execute(f"{_PROPOSALS} WHERE proposal_id = ?", (proposal_id,)).fetchone()
            return self._proposal(row) if row else None

    def list_proposals(self, status: ProposalStatus) -> list[Proposal]:
        with self._connect() as conn:
            rows = conn.execute(
                f"{_PROPOSALS} WHERE p.status = ? ORDER BY p.created_at DESC", (status.value,)
            )
            return [self._proposal(row) for row in rows]

    def settle_proposal(
        self, proposal_id: str, status: ProposalStatus, item_id: str | None = None
    ) -> bool:
        with self._connect(write=True) as conn:
            return (
                conn.execute(
                    "UPDATE bot_proposals SET status = ?, item_id = ?"
                    " WHERE proposal_id = ? AND status = ?",
                    (status.value, item_id, proposal_id, ProposalStatus.PENDING.value),
                ).rowcount
                == 1
            )

    def drop_proposal(self, proposal_id: str) -> None:
        with self._connect(write=True) as conn:
            conn.execute(
                "DELETE FROM bot_proposals WHERE proposal_id = ? AND status = ?",
                (proposal_id, ProposalStatus.PENDING.value),
            )

    # ---- Launches and calls ------------------------------------------------------------------

    def reserve_launch(
        self, bot_id: str, repo: str, item_id: str, *, limit: int, since: str
    ) -> int:
        with self._connect(write=True) as conn:
            if self._used(conn, "bot_launches", "at", bot_id, repo, since) >= limit:
                raise DailyLimitReached
            return conn.execute(
                "INSERT INTO bot_launches (bot_id, repo_alias, item_id, at) VALUES (?, ?, ?, ?)",
                (bot_id, repo, item_id, _now()),
            ).lastrowid

    def release_launch(self, launch_id: int) -> None:
        with self._connect(write=True) as conn:
            conn.execute("DELETE FROM bot_launches WHERE launch_id = ?", (launch_id,))

    def used_since(self, bot_id: str, repo: str, since: str) -> tuple[int, int]:
        with self._connect() as conn:
            return (
                self._used(conn, "bot_proposals", "created_at", bot_id, repo, since),
                self._used(conn, "bot_launches", "at", bot_id, repo, since),
            )

    def note_call(self, bot_id: str, tool: str, repo: str | None, outcome: str) -> None:
        with self._connect(write=True) as conn:
            conn.execute(
                "INSERT INTO bot_calls (bot_id, at, tool, repo_alias, outcome)"
                " VALUES (?, ?, ?, ?, ?)",
                (bot_id, _now(), tool, repo, outcome),
            )
            conn.execute(
                "DELETE FROM bot_calls WHERE bot_id = ? AND call_id <= ("
                "SELECT call_id FROM bot_calls WHERE bot_id = ?"
                " ORDER BY call_id DESC LIMIT 1 OFFSET ?)",
                (bot_id, bot_id, _KEPT_CALLS),
            )

    def recent_calls(self, bot_id: str, limit: int = 10) -> list[BotCall]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM bot_calls WHERE bot_id = ? ORDER BY call_id DESC LIMIT ?",
                (bot_id, limit),
            )
            return [BotCall(r["at"], r["tool"], r["repo_alias"], r["outcome"]) for r in rows]
