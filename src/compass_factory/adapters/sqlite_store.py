"""SQLite WAL implementation of TaskStorePort."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from compass_factory import __version__
from compass_factory.adapters.sqlite_budget import (
    BUDGET_SCHEMA,
    SqliteBudgetMixin,
    link_budget_owner,
    migrate_budget_owners,
)
from compass_factory.core.backlog_import import reconcile_import_fields
from compass_factory.core.backlog_link import BacklogLinkRepair, content_rev, plan_backlog_link
from compass_factory.core.delivery_report import observation
from compass_factory.core.fsm import (
    DependencyNotMetError,
    DuplicateIssueTaskError,
    InvalidDependencyError,
    InvalidStateTransitionError,
    validate_status_transition,
)
from compass_factory.core.models import (
    UNSET,
    BacklogImportItemResult,
    BacklogItemKind,
    BacklogItemRecord,
    BacklogItemStatus,
    BacklogPriority,
    BacklogSplitProposal,
    DiscoverySessionRecord,
    DiscoveryStatus,
    DiscoveryTurn,
    StepRunInput,
    StepRunOutput,
    StepRunRecord,
    TaskRecord,
    TaskStatus,
    WorkflowMetricsSummary,
    _UnsetType,
    is_legacy_truncated_summary,
)
from compass_factory.ports.backlog_store import BacklogItemChangedError, BacklogItemNotFoundError


class TaskNotFoundError(LookupError):
    """Raised when referencing a task_id that does not exist in the store."""


class DiscoverySessionNotFoundError(LookupError):
    """Raised when referencing a discovery session_id that does not exist in the store."""


_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS tasks (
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
    updated_at TEXT NOT NULL,
    pr_url TEXT,
    context_brief TEXT,
    pause_after_spec INTEGER NOT NULL DEFAULT 0,
    pending_decision_json TEXT,
    depends_on_task_id TEXT,
    workflow_name TEXT NOT NULL DEFAULT 'sdd',
    model_preset TEXT,
    role_overrides_json TEXT,
    verification_evidence_json TEXT,
    source_issue_number INTEGER,
    source_issue_url TEXT,
    base_ref TEXT,
    parked_at TEXT,
    parked_reason TEXT,
    retry_state_json TEXT,
    contract_json TEXT,
    enable_refuter INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_tasks_status_created
ON tasks (status, created_at);

CREATE TABLE IF NOT EXISTS delivery_events (
    task_id TEXT NOT NULL REFERENCES tasks(task_id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    source TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    revision TEXT,
    value TEXT
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_delivery_events_identity
ON delivery_events (
    task_id, kind, source, observed_at,
    (revision IS NULL), COALESCE(revision, ''), (value IS NULL), COALESCE(value, '')
);

CREATE TABLE IF NOT EXISTS step_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL REFERENCES tasks(task_id) ON DELETE CASCADE,
    stage_id TEXT NOT NULL,
    role TEXT,
    runner TEXT,
    model TEXT,
    attempt INTEGER NOT NULL,
    exit_code INTEGER NOT NULL,
    status TEXT NOT NULL,
    duration_sec REAL NOT NULL,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cached_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL NOT NULL DEFAULT 0.0,
    summary TEXT,
    error TEXT,
    handoff_text TEXT,
    created_at TEXT NOT NULL,
    session_id TEXT
);

CREATE INDEX IF NOT EXISTS idx_step_runs_task_id
ON step_runs (task_id, id);

CREATE TABLE IF NOT EXISTS step_run_outputs (
    step_id INTEGER PRIMARY KEY REFERENCES step_runs(id) ON DELETE CASCADE,
    output_text TEXT NOT NULL,
    char_count INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_reports (
    step_id INTEGER PRIMARY KEY REFERENCES step_runs(id) ON DELETE CASCADE,
    report_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS discovery_sessions (
    session_id TEXT PRIMARY KEY,
    chat_id INTEGER NOT NULL,
    repo_alias TEXT NOT NULL,
    repo_path TEXT NOT NULL,
    initial_idea TEXT NOT NULL,
    status TEXT NOT NULL,
    turns_json TEXT NOT NULL DEFAULT '[]',
    latest_brief TEXT,
    created_task_id TEXT,
    total_input_tokens INTEGER NOT NULL DEFAULT 0,
    total_output_tokens INTEGER NOT NULL DEFAULT 0,
    total_cached_tokens INTEGER NOT NULL DEFAULT 0,
    total_cost_usd REAL NOT NULL DEFAULT 0.0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    backlog_item_id TEXT,
    latest_split_json TEXT
);

CREATE INDEX IF NOT EXISTS idx_discovery_sessions_chat_status
ON discovery_sessions (chat_id, status, updated_at);

CREATE TABLE IF NOT EXISTS backlog_items (
    item_id TEXT PRIMARY KEY,
    repo_alias TEXT NOT NULL,
    repo_path TEXT NOT NULL,
    parent_id TEXT REFERENCES backlog_items(item_id) ON DELETE CASCADE,
    kind TEXT NOT NULL DEFAULT 'feature',
    title TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    details_md TEXT NOT NULL DEFAULT '',
    priority TEXT NOT NULL DEFAULT 'P2',
    status TEXT NOT NULL DEFAULT 'OPEN',
    position INTEGER NOT NULL DEFAULT 0,
    discovery_session_id TEXT,
    task_id TEXT,
    source_key TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    import_base_title TEXT,
    import_base_details_md TEXT,
    import_base_priority TEXT
);

CREATE INDEX IF NOT EXISTS idx_backlog_repo_status
ON backlog_items (repo_alias, status, priority, position, created_at);

CREATE INDEX IF NOT EXISTS idx_backlog_parent_pos
ON backlog_items (parent_id, position, created_at);

CREATE UNIQUE INDEX IF NOT EXISTS idx_backlog_repo_source_key
ON backlog_items (repo_alias, source_key)
WHERE source_key IS NOT NULL;

CREATE TABLE IF NOT EXISTS runtime_settings (
    scope TEXT NOT NULL,
    key TEXT NOT NULL,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (scope, key)
);
"""


def _utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(UTC).isoformat()


def _parse_iso_utc(value: str) -> datetime:
    """Parse an ISO-8601 timestamp into a timezone-aware UTC datetime."""
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _row_to_task(row: sqlite3.Row) -> TaskRecord:
    """Convert a SQLite row into a TaskRecord."""
    return TaskRecord(
        task_id=str(row["task_id"]),
        repo_path=str(row["repo_path"]),
        title=str(row["title"]),
        status=TaskStatus(str(row["status"])),
        current_stage=str(row["current_stage"]),
        paused_from_stage=(
            str(row["paused_from_stage"]) if row["paused_from_stage"] is not None else None
        ),
        retry_after=str(row["retry_after"]) if row["retry_after"] is not None else None,
        worktree_path=str(row["worktree_path"]) if row["worktree_path"] is not None else None,
        branch_name=str(row["branch_name"]) if row["branch_name"] is not None else None,
        error=str(row["error"]) if row["error"] is not None else None,
        total_input_tokens=int(row["total_input_tokens"]),
        total_output_tokens=int(row["total_output_tokens"]),
        total_cached_tokens=int(row["total_cached_tokens"]),
        total_cost_usd=float(row["total_cost_usd"]),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
        pr_url=str(row["pr_url"]) if "pr_url" in row.keys() and row["pr_url"] is not None else None,
        context_brief=str(row["context_brief"])
        if "context_brief" in row.keys() and row["context_brief"] is not None
        else None,
        pause_after_spec=bool(row["pause_after_spec"])
        if "pause_after_spec" in row.keys()
        else False,
        pending_decision_json=(
            str(row["pending_decision_json"])
            if "pending_decision_json" in row.keys() and row["pending_decision_json"] is not None
            else None
        ),
        depends_on_task_id=(
            str(row["depends_on_task_id"])
            if "depends_on_task_id" in row.keys() and row["depends_on_task_id"] is not None
            else None
        ),
        workflow_name=(
            str(row["workflow_name"])
            if "workflow_name" in row.keys() and row["workflow_name"] is not None
            else "sdd"
        ),
        model_preset=(
            str(row["model_preset"])
            if "model_preset" in row.keys() and row["model_preset"] is not None
            else None
        ),
        role_overrides_json=(
            str(row["role_overrides_json"])
            if "role_overrides_json" in row.keys() and row["role_overrides_json"] is not None
            else None
        ),
        verification_evidence_json=(
            str(row["verification_evidence_json"])
            if "verification_evidence_json" in row.keys()
            and row["verification_evidence_json"] is not None
            else None
        ),
        source_issue_number=(
            int(row["source_issue_number"])
            if "source_issue_number" in row.keys() and row["source_issue_number"] is not None
            else None
        ),
        source_issue_url=(
            str(row["source_issue_url"])
            if "source_issue_url" in row.keys() and row["source_issue_url"] is not None
            else None
        ),
        base_ref=(
            str(row["base_ref"])
            if "base_ref" in row.keys() and row["base_ref"] is not None
            else None
        ),
        parked_at=(
            str(row["parked_at"])
            if "parked_at" in row.keys() and row["parked_at"] is not None
            else None
        ),
        parked_reason=(
            str(row["parked_reason"])
            if "parked_reason" in row.keys() and row["parked_reason"] is not None
            else None
        ),
        retry_state_json=(
            str(row["retry_state_json"])
            if "retry_state_json" in row.keys() and row["retry_state_json"] is not None
            else None
        ),
        contract_json=(
            str(row["contract_json"])
            if "contract_json" in row.keys() and row["contract_json"] is not None
            else None
        ),
        enable_refuter=(
            bool(row["enable_refuter"])
            if "enable_refuter" in row.keys() and row["enable_refuter"] is not None
            else False
        ),
    )


def _serialize_split_proposals(
    proposals: tuple[BacklogSplitProposal, ...] | list[BacklogSplitProposal] | None,
) -> str | None:
    if proposals is None:
        return None
    return json.dumps(
        [
            {
                "title": item.title,
                "summary": item.summary,
                "details_md": item.details_md,
                "priority": item.priority.value,
                "criteria": list(item.criteria),
                "allowed": list(item.allowed),
            }
            for item in proposals
        ],
        ensure_ascii=False,
    )


def _deserialize_split_proposals(raw_json: str | None) -> tuple[BacklogSplitProposal, ...]:
    if not raw_json or not raw_json.strip():
        return ()
    try:
        parsed = json.loads(raw_json)
    except ValueError:
        return ()
    if not isinstance(parsed, list):
        return ()
    proposals: list[BacklogSplitProposal] = []
    for item in parsed:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title", "")).strip()
        if not title:
            continue
        raw_priority = str(item.get("priority", BacklogPriority.P2.value)).upper()
        try:
            priority = BacklogPriority(raw_priority)
        except ValueError:
            priority = BacklogPriority.P2
        proposals.append(
            BacklogSplitProposal(
                title=title,
                summary=str(item.get("summary", "") or ""),
                details_md=str(item.get("details_md", "") or ""),
                priority=priority,
                criteria=tuple(map(str, item.get("criteria") or ())),
                allowed=tuple(map(str, item.get("allowed") or ())),
            )
        )
    return tuple(proposals)


def _row_to_discovery_session(row: sqlite3.Row) -> DiscoverySessionRecord:
    """Convert a SQLite row into a DiscoverySessionRecord."""
    raw_turns = json.loads(str(row["turns_json"] or "[]"))
    turns = tuple(
        DiscoveryTurn(
            role=str(item["role"]),
            content=str(item["content"]),
            created_at=str(item["created_at"]),
        )
        for item in raw_turns
    )
    keys = row.keys()
    backlog_item_id = (
        str(row["backlog_item_id"])
        if "backlog_item_id" in keys and row["backlog_item_id"] is not None
        else None
    )
    latest_split_raw = (
        str(row["latest_split_json"])
        if "latest_split_json" in keys and row["latest_split_json"] is not None
        else None
    )
    return DiscoverySessionRecord(
        session_id=str(row["session_id"]),
        chat_id=int(row["chat_id"]),
        repo_alias=str(row["repo_alias"]),
        repo_path=str(row["repo_path"]),
        initial_idea=str(row["initial_idea"]),
        status=DiscoveryStatus(str(row["status"])),
        turns=turns,
        latest_brief=str(row["latest_brief"]) if row["latest_brief"] is not None else None,
        created_task_id=(
            str(row["created_task_id"]) if row["created_task_id"] is not None else None
        ),
        total_input_tokens=int(row["total_input_tokens"]),
        total_output_tokens=int(row["total_output_tokens"]),
        total_cached_tokens=int(row["total_cached_tokens"]),
        total_cost_usd=float(row["total_cost_usd"]),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
        backlog_item_id=backlog_item_id,
        latest_split=_deserialize_split_proposals(latest_split_raw),
    )


def _row_to_backlog_item(row: sqlite3.Row) -> BacklogItemRecord:
    """Convert a SQLite row into a BacklogItemRecord."""
    keys = set(row.keys())
    raw_base_prio = (
        row["import_base_priority"] if "import_base_priority" in keys else None
    )
    return BacklogItemRecord(
        item_id=str(row["item_id"]),
        repo_alias=str(row["repo_alias"]),
        repo_path=str(row["repo_path"]),
        parent_id=str(row["parent_id"]) if row["parent_id"] is not None else None,
        kind=BacklogItemKind(str(row["kind"])),
        title=str(row["title"]),
        summary=str(row["summary"] or ""),
        details_md=str(row["details_md"] or ""),
        priority=BacklogPriority(str(row["priority"])),
        status=BacklogItemStatus(str(row["status"])),
        position=int(row["position"]),
        discovery_session_id=(
            str(row["discovery_session_id"]) if row["discovery_session_id"] is not None else None
        ),
        task_id=str(row["task_id"]) if row["task_id"] is not None else None,
        source_key=str(row["source_key"]) if row["source_key"] is not None else None,
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
        import_base_title=(
            str(row["import_base_title"])
            if "import_base_title" in keys and row["import_base_title"] is not None
            else None
        ),
        import_base_details_md=(
            str(row["import_base_details_md"])
            if "import_base_details_md" in keys and row["import_base_details_md"] is not None
            else None
        ),
        import_base_priority=(
            BacklogPriority(str(raw_base_prio)) if raw_base_prio is not None else None
        ),
        origin_key=row["origin_key"] if "origin_key" in keys else None,
    )


def _row_to_step_run(row: sqlite3.Row) -> StepRunRecord:
    """Convert a SQLite row into a StepRunRecord."""
    keys = set(row.keys())
    summary = str(row["summary"]) if row["summary"] is not None else None
    has_full_output = bool(row["has_full_output"]) if "has_full_output" in keys else False
    output_char_count = (
        int(row["output_char_count"])
        if "output_char_count" in keys and row["output_char_count"] is not None
        else None
    )
    if has_full_output and output_char_count is None:
        output_char_count = 0
    return StepRunRecord(
        id=int(row["id"]),
        task_id=str(row["task_id"]),
        stage_id=str(row["stage_id"]),
        role=str(row["role"]) if row["role"] is not None else None,
        runner=str(row["runner"]) if row["runner"] is not None else None,
        model=str(row["model"]) if row["model"] is not None else None,
        attempt=int(row["attempt"]),
        exit_code=int(row["exit_code"]),
        status=str(row["status"]),
        duration_sec=float(row["duration_sec"]),
        input_tokens=int(row["input_tokens"]),
        output_tokens=int(row["output_tokens"]),
        cached_tokens=int(row["cached_tokens"]),
        cost_usd=float(row["cost_usd"]),
        summary=summary,
        error=str(row["error"]) if row["error"] is not None else None,
        created_at=str(row["created_at"]),
        handoff_text=(
            str(row["handoff_text"])
            if "handoff_text" in keys and row["handoff_text"] is not None
            else None
        ),
        has_full_output=has_full_output,
        output_char_count=output_char_count,
        summary_truncated=(not has_full_output) and is_legacy_truncated_summary(summary),
        session_id=row["session_id"] if "session_id" in keys else None,
    )


class SqliteTaskStore(SqliteBudgetMixin):
    """Queue-first SQLite WAL persistence adapter for tasks and step runs."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path

    @contextmanager
    def _connect(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self._db_path, timeout=30.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA busy_timeout=5000;")
            conn.execute("PRAGMA foreign_keys=ON;")
            if write:
                conn.execute("BEGIN IMMEDIATE;")
            yield conn
            if write:
                conn.execute("COMMIT;")
        except Exception:
            if write and conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise
        finally:
            conn.close()

    def _require_task_row(self, conn: sqlite3.Connection, task_id: str) -> sqlite3.Row:
        row = conn.execute(
            "SELECT * FROM tasks WHERE task_id = ?;",
            (task_id,),
        ).fetchone()
        if row is None:
            raise TaskNotFoundError(f"Task '{task_id}' was not found.")
        return row

    def initialize(self) -> None:
        """Create parent directories, enable WAL mode, and initialize tables."""
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.executescript(_SCHEMA_SQL)
            conn.executescript(BUDGET_SCHEMA)

        # Web and Telegram can start together. Serialize schema inspection and ALTERs
        # after executescript, which commits any transaction that preceded it.
        with self._connect(write=True) as conn:
            columns = {
                str(row["name"])
                for row in conn.execute("PRAGMA table_info(tasks);").fetchall()
            }
            if "pr_url" not in columns:
                conn.execute("ALTER TABLE tasks ADD COLUMN pr_url TEXT;")
            if "context_brief" not in columns:
                conn.execute("ALTER TABLE tasks ADD COLUMN context_brief TEXT;")
            if "pause_after_spec" not in columns:
                conn.execute(
                    "ALTER TABLE tasks ADD COLUMN pause_after_spec INTEGER NOT NULL DEFAULT 0;"
                )
            if "pending_decision_json" not in columns:
                conn.execute("ALTER TABLE tasks ADD COLUMN pending_decision_json TEXT;")
            if "depends_on_task_id" not in columns:
                conn.execute("ALTER TABLE tasks ADD COLUMN depends_on_task_id TEXT;")
            if "workflow_name" not in columns:
                conn.execute(
                    "ALTER TABLE tasks ADD COLUMN workflow_name TEXT NOT NULL DEFAULT 'sdd';"
                )
            if "model_preset" not in columns:
                conn.execute("ALTER TABLE tasks ADD COLUMN model_preset TEXT;")
            if "role_overrides_json" not in columns:
                conn.execute("ALTER TABLE tasks ADD COLUMN role_overrides_json TEXT;")
            if "verification_evidence_json" not in columns:
                conn.execute("ALTER TABLE tasks ADD COLUMN verification_evidence_json TEXT;")
            if "source_issue_number" not in columns:
                conn.execute("ALTER TABLE tasks ADD COLUMN source_issue_number INTEGER;")
            if "source_issue_url" not in columns:
                conn.execute("ALTER TABLE tasks ADD COLUMN source_issue_url TEXT;")
            if "base_ref" not in columns:
                conn.execute("ALTER TABLE tasks ADD COLUMN base_ref TEXT;")
            if "parked_at" not in columns:
                conn.execute("ALTER TABLE tasks ADD COLUMN parked_at TEXT;")
            if "parked_reason" not in columns:
                conn.execute("ALTER TABLE tasks ADD COLUMN parked_reason TEXT;")
            if "retry_state_json" not in columns:
                conn.execute("ALTER TABLE tasks ADD COLUMN retry_state_json TEXT;")
            if "contract_json" not in columns:
                conn.execute("ALTER TABLE tasks ADD COLUMN contract_json TEXT;")
            if "enable_refuter" not in columns:
                conn.execute(
                    "ALTER TABLE tasks ADD COLUMN enable_refuter INTEGER NOT NULL DEFAULT 0;"
                )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_tasks_depends_on ON tasks (depends_on_task_id);"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_tasks_workflow_status "
                "ON tasks (workflow_name, status);"
            )
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_tasks_repo_source_issue "
                "ON tasks (repo_path, source_issue_number) "
                "WHERE source_issue_number IS NOT NULL;"
            )
            disc_columns = {
                str(row["name"])
                for row in conn.execute("PRAGMA table_info(discovery_sessions);").fetchall()
            }
            if "backlog_item_id" not in disc_columns:
                conn.execute("ALTER TABLE discovery_sessions ADD COLUMN backlog_item_id TEXT;")
            if "latest_split_json" not in disc_columns:
                conn.execute("ALTER TABLE discovery_sessions ADD COLUMN latest_split_json TEXT;")
            step_columns = {
                str(row["name"])
                for row in conn.execute("PRAGMA table_info(step_runs);").fetchall()
            }
            if "handoff_text" not in step_columns:
                conn.execute("ALTER TABLE step_runs ADD COLUMN handoff_text TEXT;")
            if "session_id" not in step_columns:
                conn.execute("ALTER TABLE step_runs ADD COLUMN session_id TEXT;")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS step_run_outputs (
                    step_id INTEGER PRIMARY KEY REFERENCES step_runs(id) ON DELETE CASCADE,
                    output_text TEXT NOT NULL,
                    char_count INTEGER NOT NULL
                );
                """
            )
            backlog_columns = {
                str(row["name"])
                for row in conn.execute("PRAGMA table_info(backlog_items);").fetchall()
            }
            if "import_base_title" not in backlog_columns:
                conn.execute("ALTER TABLE backlog_items ADD COLUMN import_base_title TEXT;")
            if "import_base_details_md" not in backlog_columns:
                conn.execute("ALTER TABLE backlog_items ADD COLUMN import_base_details_md TEXT;")
            if "origin_key" not in backlog_columns:
                conn.execute("ALTER TABLE backlog_items ADD COLUMN origin_key TEXT;")
            if "split_session_id" not in backlog_columns:
                conn.execute("ALTER TABLE backlog_items ADD COLUMN split_session_id TEXT;")
            if "import_base_priority" not in backlog_columns:
                conn.execute("ALTER TABLE backlog_items ADD COLUMN import_base_priority TEXT;")

        with self._connect(write=True) as conn:
            migrate_budget_owners(conn)

    def record_delivery_event(
        self,
        task_id: str,
        *,
        kind: str,
        source: str,
        observed_at: str,
        revision: str | None = None,
        value: str | None = None,
    ) -> bool:
        """Append an observation once without changing the task."""
        with self._connect(write=True) as conn:
            self._require_task_row(conn, task_id)
            event = observation(kind, source, observed_at, revision, value)
            cursor = conn.execute(
                "INSERT INTO delivery_events "
                "(task_id, kind, source, observed_at, revision, value) "
                "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                (task_id, kind, source, event["observed_at"], event["revision"], value),
            )
            return cursor.rowcount == 1

    def split_orders(
        self, repo_path: str | None = None
    ) -> dict[tuple[str, str], tuple[list[DiscoverySessionRecord], int]]:
        """Conversations that divided each order and how many of its parts are not launched."""
        uri = f"{self._db_path.resolve().as_uri()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=30.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        found: dict[tuple[str, str], tuple[list[DiscoverySessionRecord], int]] = {}
        try:
            conn.execute("BEGIN")
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(backlog_items)")}
            if not {"origin_key", "split_session_id"} <= columns:
                return {}
            for row in conn.execute(
                "SELECT repo_path, origin_key, SUM(task_id IS NULL AND status <> 'ARCHIVED') "
                "AS pending FROM backlog_items WHERE origin_key IS NOT NULL "
                "GROUP BY repo_path, origin_key"
            ):
                found[row["repo_path"], row["origin_key"]] = ([], int(row["pending"]))
            # One conversation can divide several orders. Each one shows what it needed.
            for row in conn.execute(
                "SELECT DISTINCT i.repo_path AS order_repo, i.origin_key, s.* "
                "FROM backlog_items i JOIN discovery_sessions s "
                "ON s.session_id = i.split_session_id WHERE i.origin_key IS NOT NULL "
                "ORDER BY s.created_at, s.session_id"
            ):
                sessions, _ = found[row["order_repo"], row["origin_key"]]
                sessions.append(_row_to_discovery_session(row))
        finally:
            conn.close()
        wanted = self._normalize_repo_path(repo_path.strip()) if repo_path is not None else None
        return {key: value for key, value in found.items() if wanted in (None, key[0])}

    def delivery_records(
        self, repo_path: str | None = None
    ) -> list[tuple[TaskRecord, list[StepRunRecord], list[DiscoverySessionRecord], list[dict]]]:
        """Read tasks and their evidence from one read-only SQLite snapshot."""
        uri = f"{self._db_path.resolve().as_uri()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=30.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA query_only=ON")
            conn.execute("BEGIN")
            tables = {
                row["name"]
                for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
            }
            where = ""
            params: tuple[str, ...] = ()
            if repo_path is not None:
                raw = repo_path.strip()
                resolved = self._normalize_repo_path(raw)
                where = " WHERE rtrim(t.repo_path, '/') IN (?, ?)"
                params = (raw.rstrip("/"), resolved.rstrip("/"))
            tasks = [
                _row_to_task(row)
                for row in conn.execute(
                    f"SELECT t.* FROM tasks t{where} ORDER BY t.created_at, t.task_id", params
                )
            ]
            steps: dict[str, list[StepRunRecord]] = {}
            sessions: dict[str, list[DiscoverySessionRecord]] = {}
            events: dict[str, list[dict]] = {}
            if "step_runs" in tables:
                output_join = (
                    " LEFT JOIN step_run_outputs o ON o.step_id = s.id"
                    if "step_run_outputs" in tables
                    else ""
                )
                output_cols = (
                    ", o.char_count AS output_char_count, "
                    "(o.step_id IS NOT NULL) AS has_full_output"
                    if "step_run_outputs" in tables
                    else ""
                )
                for row in conn.execute(
                    f"SELECT s.*{output_cols} FROM step_runs s{output_join} "
                    f"JOIN tasks t ON t.task_id = s.task_id"
                    f"{where} ORDER BY s.id",
                    params,
                ):
                    step = _row_to_step_run(row)
                    steps.setdefault(step.task_id, []).append(step)
            if "discovery_sessions" in tables:
                for row in conn.execute(
                    f"SELECT s.* FROM discovery_sessions s "
                    f"JOIN tasks t ON t.task_id = s.created_task_id{where} "
                    "ORDER BY s.created_at, s.session_id",
                    params,
                ):
                    session = _row_to_discovery_session(row)
                    if session.created_task_id is not None:
                        sessions.setdefault(session.created_task_id, []).append(session)
            if "delivery_events" in tables:
                for row in conn.execute(
                    f"SELECT e.* FROM delivery_events e JOIN tasks t ON t.task_id = e.task_id"
                    f"{where} ORDER BY julianday(e.observed_at), e.observed_at, "
                    "e.kind, e.source, e.revision, e.value",
                    params,
                ):
                    events.setdefault(str(row["task_id"]), []).append(
                        {
                            key: row[key]
                            for key in ("kind", "source", "observed_at", "revision", "value")
                        }
                    )
            return [
                (
                    task,
                    steps.get(task.task_id, []),
                    sessions.get(task.task_id, []),
                    events.get(task.task_id, []),
                )
                for task in tasks
            ]
        finally:
            conn.close()

    def create_task(
        self,
        task_id: str,
        repo_path: str,
        title: str,
        initial_stage: str = "spec",
        *,
        context_brief: str | None = None,
        pause_after_spec: bool = False,
        depends_on_task_id: str | None = None,
        workflow_name: str = "sdd",
        model_preset: str | None = None,
        role_overrides_json: str | None = None,
        source_issue_number: int | None = None,
        source_issue_url: str | None = None,
        origin_item: BacklogItemRecord | None = None,
        origin_session: DiscoverySessionRecord | None = None,
        allow_confirmed_reuse: bool = True,
        contract_json: str | None = None,
        enable_refuter: bool = False,
    ) -> TaskRecord:
        """Insert a new task in QUEUED status."""
        if source_issue_number is not None and (
            isinstance(source_issue_number, bool) or source_issue_number <= 0
        ):
            raise ValueError(
                f"source_issue_number must be a positive integer, got {source_issue_number!r}."
            )
        now = _utc_now_iso()
        with self._connect(write=True) as conn:
            item = None
            session = None
            if origin_session is not None:
                session = _row_to_discovery_session(
                    self._require_discovery_row(conn, origin_session.session_id)
                )
                if self._normalize_repo_path(session.repo_path) != self._normalize_repo_path(
                    repo_path
                ) or session.backlog_item_id != (origin_item.item_id if origin_item else None):
                    raise InvalidStateTransitionError("Discovery origin identity conflict.")
                if session.status == DiscoveryStatus.CONFIRMED and session.created_task_id:
                    if not allow_confirmed_reuse:
                        raise InvalidStateTransitionError(
                            "Discovery session was already confirmed."
                        )
                    try:
                        existing = _row_to_task(
                            self._require_task_row(conn, session.created_task_id)
                        )
                    except TaskNotFoundError as exc:
                        raise InvalidStateTransitionError(
                            "Confirmed Discovery task is missing."
                        ) from exc
                    if self._normalize_repo_path(existing.repo_path) != self._normalize_repo_path(
                        repo_path
                    ):
                        raise InvalidStateTransitionError("Confirmed task repository conflict.")
                    if origin_item is not None:
                        try:
                            linked = _row_to_backlog_item(
                                self._require_backlog_row(conn, origin_item.item_id)
                            )
                        except BacklogItemNotFoundError as exc:
                            raise InvalidStateTransitionError(
                                "Confirmed Discovery backlink is missing."
                            ) from exc
                        if (
                            linked.kind != BacklogItemKind.FEATURE
                            or linked.task_id != existing.task_id
                            or linked.discovery_session_id != session.session_id
                            or linked.repo_alias != session.repo_alias
                            or self._normalize_repo_path(linked.repo_path)
                            != self._normalize_repo_path(repo_path)
                        ):
                            raise InvalidStateTransitionError(
                                "Confirmed Discovery backlink conflict."
                            )
                        other_owner = conn.execute(
                            "SELECT 1 FROM backlog_items "
                            "WHERE task_id = ? AND item_id <> ? LIMIT 1;",
                            (existing.task_id, origin_item.item_id),
                        ).fetchone()
                        if other_owner is not None:
                            raise InvalidStateTransitionError(
                                "Confirmed task belongs to another backlog item."
                            )
                    else:
                        other_owner = conn.execute(
                            "SELECT 1 FROM backlog_items WHERE task_id = ? LIMIT 1;",
                            (existing.task_id,),
                        ).fetchone()
                        if other_owner is not None:
                            raise InvalidStateTransitionError(
                                "Confirmed task belongs to another backlog item."
                            )
                    return existing
                if session.status != DiscoveryStatus.ACTIVE or session.created_task_id:
                    raise InvalidStateTransitionError("Discovery session cannot be confirmed.")
                if session != origin_session:
                    raise InvalidStateTransitionError("Discovery session changed before enqueue.")
            if origin_item is not None:
                item = _row_to_backlog_item(self._require_backlog_row(conn, origin_item.item_id))
                if (
                    item != origin_item
                    or item.kind != BacklogItemKind.FEATURE
                    or self._normalize_repo_path(item.repo_path)
                    != self._normalize_repo_path(repo_path)
                    or item.title != title
                ):
                    raise InvalidStateTransitionError(
                        "Backlog origin identity changed or conflicts."
                    )
                if item.status not in {BacklogItemStatus.OPEN, BacklogItemStatus.IN_DISCOVERY}:
                    raise InvalidStateTransitionError(
                        "Esta ficha ya se lanzó, se dividió o se archivó. No se puede lanzar."
                    )
                if item.task_id:
                    task_row = conn.execute(
                        "SELECT * FROM tasks WHERE task_id = ?;", (item.task_id,)
                    ).fetchone()
                    if (
                        task_row is None
                        or self._normalize_repo_path(str(task_row["repo_path"]))
                        != self._normalize_repo_path(repo_path)
                        or str(task_row["status"]) != TaskStatus.CANCELLED.value
                    ):
                        raise InvalidStateTransitionError(
                            "Backlog item already has a task or an invalid link."
                        )
                sessions = conn.execute(
                    "SELECT * FROM discovery_sessions WHERE "
                    "(backlog_item_id = ? AND (status <> 'DISCARDED' "
                    "OR created_task_id IS NOT NULL)) "
                    "OR session_id = ?;",
                    (item.item_id, item.discovery_session_id),
                ).fetchall()
                if len(sessions) > 1:
                    raise InvalidStateTransitionError(
                        "Multiple Discovery sessions reference the backlog item."
                    )
                if sessions:
                    linked_session = _row_to_discovery_session(sessions[0])
                    discarded = (
                        linked_session.status == DiscoveryStatus.DISCARDED
                        and not linked_session.created_task_id
                        and session is None
                    )
                    if (
                        linked_session.backlog_item_id != item.item_id
                        or item.discovery_session_id not in {None, linked_session.session_id}
                        or linked_session.repo_alias != item.repo_alias
                        or self._normalize_repo_path(linked_session.repo_path)
                        != self._normalize_repo_path(repo_path)
                        or linked_session.status == DiscoveryStatus.CONFIRMED
                        or linked_session.created_task_id
                        or (
                            not discarded
                            and (session is None or linked_session.session_id != session.session_id)
                        )
                    ):
                        raise InvalidStateTransitionError("Backlog Discovery link conflicts.")
                elif item.discovery_session_id or session is not None:
                    raise InvalidStateTransitionError("Backlog Discovery link is missing.")
            elif session is not None and session.backlog_item_id:
                raise InvalidStateTransitionError("Backlog origin is missing.")
            normalized_dep: str | None = None
            if depends_on_task_id is not None:
                normalized_dep = depends_on_task_id.strip()
                if not normalized_dep:
                    raise InvalidDependencyError("depends_on_task_id must not be empty.")
                if normalized_dep == task_id:
                    raise InvalidDependencyError(
                        f"Task '{task_id}' cannot depend on itself."
                    )
                parent_row = self._require_task_row(conn, normalized_dep)
                parent = _row_to_task(parent_row)
                if parent.status in {TaskStatus.FAILED, TaskStatus.CANCELLED}:
                    raise InvalidDependencyError(
                        f"Cannot depend on task '{normalized_dep}' with terminal status "
                        f"{parent.status.value}."
                    )
                visited: set[str] = {task_id, normalized_dep}
                cursor_id = parent.depends_on_task_id
                while cursor_id is not None:
                    if cursor_id in visited:
                        raise InvalidDependencyError(
                            f"Dependency cycle detected involving task '{cursor_id}'."
                        )
                    visited.add(cursor_id)
                    ancestor_row = conn.execute(
                        "SELECT depends_on_task_id FROM tasks WHERE task_id = ?;",
                        (cursor_id,),
                    ).fetchone()
                    if ancestor_row is None:
                        break
                    cursor_id = (
                        str(ancestor_row["depends_on_task_id"])
                        if ancestor_row["depends_on_task_id"] is not None
                        else None
                    )

            normalized_workflow = workflow_name.strip() if workflow_name.strip() else "sdd"
            normalized_issue_url = (
                source_issue_url.strip() if source_issue_url and source_issue_url.strip() else None
            )
            try:
                conn.execute(
                    """
                    INSERT INTO tasks (
                        task_id, repo_path, title, status, current_stage,
                        context_brief, pause_after_spec, depends_on_task_id,
                        workflow_name, model_preset, role_overrides_json,
                        source_issue_number, source_issue_url,
                        created_at, updated_at, contract_json, enable_refuter
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        task_id,
                        repo_path,
                        title,
                        TaskStatus.QUEUED.value,
                        initial_stage,
                        context_brief,
                        1 if pause_after_spec else 0,
                        normalized_dep,
                        normalized_workflow,
                        model_preset,
                        role_overrides_json,
                        source_issue_number,
                        normalized_issue_url,
                        now,
                        now,
                        contract_json,
                        1 if enable_refuter else 0,
                    ),
                )
            except sqlite3.IntegrityError as exc:
                if source_issue_number is not None:
                    existing = conn.execute(
                        """
                        SELECT 1 FROM tasks
                        WHERE repo_path = ? AND source_issue_number = ?
                        LIMIT 1;
                        """,
                        (repo_path, source_issue_number),
                    ).fetchone()
                    if existing is not None:
                        raise DuplicateIssueTaskError(
                            f"Issue #{source_issue_number} for repo '{repo_path}' "
                            "is already enqueued."
                        ) from exc
                raise
            conn.execute(
                "INSERT INTO delivery_events (task_id, kind, source, observed_at, value) "
                "VALUES (?, 'version', 'factory', ?, ?)",
                (task_id, now, __version__),
            )
            if item is not None:
                link_budget_owner(conn, task_id, item.item_id)
            if normalized_dep is not None:
                link_budget_owner(conn, task_id, normalized_dep)
            if session is not None:
                link_budget_owner(conn, session.session_id, task_id)
            if item is not None:
                conn.execute(
                    "UPDATE backlog_items SET task_id = ?, "
                    "discovery_session_id = COALESCE(?, discovery_session_id), "
                    "status = ?, updated_at = ? WHERE item_id = ?;",
                    (
                        task_id,
                        session.session_id if session else None,
                        BacklogItemStatus.QUEUED.value,
                        now,
                        item.item_id,
                    ),
                )
            if session is not None:
                conn.execute(
                    "UPDATE discovery_sessions SET status = ?, created_task_id = ?, "
                    "updated_at = ? WHERE session_id = ?;",
                    (DiscoveryStatus.CONFIRMED.value, task_id, now, session.session_id),
                )
            row = self._require_task_row(conn, task_id)
            return _row_to_task(row)

    def list_dependent_tasks(self, parent_task_id: str) -> list[TaskRecord]:
        """List tasks whose depends_on_task_id equals parent_task_id."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM tasks
                WHERE depends_on_task_id = ?
                ORDER BY created_at ASC, rowid ASC;
                """,
                (parent_task_id,),
            ).fetchall()
            return [_row_to_task(row) for row in rows]

    def get_task(self, task_id: str) -> TaskRecord | None:
        """Fetch a task by id or return None."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM tasks WHERE task_id = ?;",
                (task_id,),
            ).fetchone()
            return _row_to_task(row) if row is not None else None

    def get_task_by_source_issue(self, repo_path: str, issue_number: int) -> TaskRecord | None:
        """Fetch a task linked to (repo_path, issue_number) or return None."""
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM tasks
                WHERE repo_path = ? AND source_issue_number = ?
                LIMIT 1;
                """,
                (repo_path, issue_number),
            ).fetchone()
            return _row_to_task(row) if row is not None else None

    def list_tasks(
        self,
        status: TaskStatus | None = None,
        limit: int = 50,
        *,
        repo_path: str | None = None,
        order_by_updated: bool = False,
    ) -> list[TaskRecord]:
        """List tasks ordered by most recently created (or updated) first."""
        filters: list[str] = []
        params: list[Any] = []
        if status is not None:
            filters.append("status = ?")
            params.append(status.value)
        if repo_path is not None:
            raw_repo = repo_path.strip()
            resolved_repo = self._normalize_repo_path(raw_repo)
            trimmed_raw = raw_repo.rstrip("/") or raw_repo
            trimmed_resolved = resolved_repo.rstrip("/") or resolved_repo
            candidates = list(
                dict.fromkeys([raw_repo, resolved_repo, trimmed_raw, trimmed_resolved])
            )
            placeholders = ", ".join("?" for _ in candidates)
            filters.append(f"rtrim(repo_path, '/') IN ({placeholders})")
            params.extend([c.rstrip("/") or c for c in candidates])
        where_clause = f"WHERE {' AND '.join(filters)}" if filters else ""
        order_clause = (
            "ORDER BY updated_at DESC, created_at DESC, rowid DESC"
            if order_by_updated
            else "ORDER BY created_at DESC, rowid DESC"
        )
        params.append(limit)
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT * FROM tasks
                {where_clause}
                {order_clause}
                LIMIT ?;
                """,
                tuple(params),
            ).fetchall()
            return [_row_to_task(row) for row in rows]

    def transition_task(
        self,
        task_id: str,
        target_status: TaskStatus,
        current_stage: str | None = None,
        error: str | None = None,
        worktree_path: str | None = None,
        branch_name: str | None = None,
        pr_url: str | None = None,
        pending_decision_json: str | None = None,
    ) -> TaskRecord:
        """Validate and persist a Level-1 TaskStatus transition."""
        now = _utc_now_iso()
        with self._connect(write=True) as conn:
            existing = _row_to_task(self._require_task_row(conn, task_id))
            validate_status_transition(existing.status, target_status)
            if target_status == TaskStatus.AWAITING_APPROVAL:
                next_pending = (
                    pending_decision_json
                    if pending_decision_json is not None
                    else existing.pending_decision_json
                )
            else:
                next_pending = None

            conn.execute(
                """
                UPDATE tasks
                SET status = ?,
                    current_stage = COALESCE(?, current_stage),
                    error = COALESCE(?, error),
                    worktree_path = COALESCE(?, worktree_path),
                    branch_name = COALESCE(?, branch_name),
                    pr_url = COALESCE(?, pr_url),
                    pending_decision_json = ?,
                    updated_at = ?
                WHERE task_id = ?;
                """,
                (
                    target_status.value,
                    current_stage,
                    error,
                    worktree_path,
                    branch_name,
                    pr_url,
                    next_pending,
                    now,
                    task_id,
                ),
            )
            return _row_to_task(self._require_task_row(conn, task_id))

    def pause_for_cooldown(
        self,
        task_id: str,
        retry_after: str,
        reason: str | None = None,
    ) -> TaskRecord:
        """Transition a RUNNING task to PAUSED_COOLDOWN preserving its active stage."""
        now = _utc_now_iso()
        with self._connect(write=True) as conn:
            existing = _row_to_task(self._require_task_row(conn, task_id))
            validate_status_transition(existing.status, TaskStatus.PAUSED_COOLDOWN)
            conn.execute(
                """
                UPDATE tasks
                SET status = ?,
                    paused_from_stage = ?,
                    retry_after = ?,
                    error = ?,
                    updated_at = ?
                WHERE task_id = ?;
                """,
                (
                    TaskStatus.PAUSED_COOLDOWN.value,
                    existing.current_stage,
                    retry_after,
                    reason if reason is not None else existing.error,
                    now,
                    task_id,
                ),
            )
            return _row_to_task(self._require_task_row(conn, task_id))

    def _activate_cooldown_task(
        self,
        conn: sqlite3.Connection,
        task: TaskRecord,
        updated_at: str,
    ) -> TaskRecord:
        """Transition a PAUSED_COOLDOWN task to RUNNING at its saved stage."""
        restored_stage = task.paused_from_stage or task.current_stage
        conn.execute(
            """
            UPDATE tasks
            SET status = ?,
                current_stage = ?,
                paused_from_stage = NULL,
                retry_after = NULL,
                updated_at = ?
            WHERE task_id = ?;
            """,
            (TaskStatus.RUNNING.value, restored_stage, updated_at, task.task_id),
        )
        return _row_to_task(self._require_task_row(conn, task.task_id))

    def resume_from_cooldown(self, task_id: str) -> TaskRecord:
        """Resume a PAUSED_COOLDOWN task back to RUNNING at its saved stage."""
        now = _utc_now_iso()
        with self._connect(write=True) as conn:
            existing = _row_to_task(self._require_task_row(conn, task_id))
            if existing.status != TaskStatus.PAUSED_COOLDOWN:
                raise InvalidStateTransitionError(
                    f"Cannot resume_from_cooldown from status {existing.status.value}."
                )
            validate_status_transition(existing.status, TaskStatus.RUNNING)
            return self._activate_cooldown_task(conn, existing, now)

    def claim_next_runnable_task(self, now_iso: str | None = None) -> TaskRecord | None:
        """Atomically claim an expired PAUSED_COOLDOWN task or the oldest QUEUED task."""
        effective_now_iso = now_iso or _utc_now_iso()
        now_dt = _parse_iso_utc(effective_now_iso)
        updated_at = _utc_now_iso()

        with self._connect(write=True) as conn:
            cooldown_rows = conn.execute(
                """
                SELECT t.*
                FROM tasks t
                LEFT JOIN tasks dep ON t.depends_on_task_id = dep.task_id
                WHERE t.status = ?
                  AND t.retry_after IS NOT NULL
                  AND (t.depends_on_task_id IS NULL OR dep.status = ?)
                ORDER BY t.retry_after ASC, t.created_at ASC, t.rowid ASC;
                """,
                (TaskStatus.PAUSED_COOLDOWN.value, TaskStatus.COMPLETED.value),
            ).fetchall()

            for row in cooldown_rows:
                retry_dt = _parse_iso_utc(str(row["retry_after"]))
                if retry_dt <= now_dt:
                    return self._activate_cooldown_task(conn, _row_to_task(row), updated_at)

            queued_row = conn.execute(
                """
                SELECT t.*
                FROM tasks t
                LEFT JOIN tasks dep ON t.depends_on_task_id = dep.task_id
                WHERE t.status = ?
                  AND (t.depends_on_task_id IS NULL OR dep.status = ?)
                ORDER BY t.created_at ASC, t.rowid ASC
                LIMIT 1;
                """,
                (TaskStatus.QUEUED.value, TaskStatus.COMPLETED.value),
            ).fetchone()
            if queued_row is None:
                return None

            queued_task_id = str(queued_row["task_id"])
            conn.execute(
                """
                UPDATE tasks
                SET status = ?,
                    updated_at = ?
                WHERE task_id = ?;
                """,
                (TaskStatus.RUNNING.value, updated_at, queued_task_id),
            )
            return _row_to_task(self._require_task_row(conn, queued_task_id))

    def recover_stale_running_tasks(
        self,
        reason: str = "Worker restarted while task was RUNNING",
        now_iso: str | None = None,
    ) -> list[TaskRecord]:
        """Recover orphaned RUNNING tasks into PAUSED_COOLDOWN for immediate resumption."""
        effective_retry_after = now_iso or _utc_now_iso()
        updated_at = _utc_now_iso()

        with self._connect(write=True) as conn:
            stale_rows = conn.execute(
                """
                SELECT * FROM tasks
                WHERE status = ?
                ORDER BY created_at ASC, rowid ASC;
                """,
                (TaskStatus.RUNNING.value,),
            ).fetchall()

            recovered: list[TaskRecord] = []
            for row in stale_rows:
                existing = _row_to_task(row)
                validate_status_transition(existing.status, TaskStatus.PAUSED_COOLDOWN)
                conn.execute(
                    """
                    UPDATE tasks
                    SET status = ?,
                        paused_from_stage = ?,
                        retry_after = ?,
                        error = ?,
                        updated_at = ?
                    WHERE task_id = ?;
                    """,
                    (
                        TaskStatus.PAUSED_COOLDOWN.value,
                        existing.current_stage,
                        effective_retry_after,
                        reason,
                        updated_at,
                        existing.task_id,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO step_runs (
                        task_id, stage_id, role, runner, model, attempt, exit_code,
                        status, duration_sec, input_tokens, output_tokens, cached_tokens,
                        cost_usd, summary, error, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        existing.task_id,
                        existing.current_stage,
                        None,
                        "worker_recovery",
                        None,
                        0,
                        0,
                        "recovered",
                        0.0,
                        0,
                        0,
                        0,
                        0.0,
                        reason,
                        None,
                        updated_at,
                    ),
                )
                recovered.append(_row_to_task(self._require_task_row(conn, existing.task_id)))
            return recovered

    def record_step_run(self, task_id: str, step_input: StepRunInput) -> StepRunRecord:
        """Insert a step_runs entry and atomically update parent token/cost totals."""
        now = _utc_now_iso()
        with self._connect(write=True) as conn:
            self._require_task_row(conn, task_id)
            cursor = conn.execute(
                """
                INSERT INTO step_runs (
                    task_id, stage_id, role, runner, model, attempt, exit_code,
                    status, duration_sec, input_tokens, output_tokens, cached_tokens,
                    cost_usd, summary, error, handoff_text, created_at, session_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    task_id,
                    step_input.stage_id,
                    step_input.role,
                    step_input.runner,
                    step_input.model,
                    step_input.attempt,
                    step_input.exit_code,
                    step_input.status,
                    step_input.duration_sec,
                    step_input.input_tokens,
                    step_input.output_tokens,
                    step_input.cached_tokens,
                    step_input.cost_usd,
                    step_input.summary,
                    step_input.error,
                    step_input.handoff_text,
                    now,
                    step_input.session_id,
                ),
            )
            if step_input.full_output is not None:
                conn.execute(
                    "INSERT INTO step_run_outputs (step_id, output_text, char_count) "
                    "VALUES (?, ?, ?);",
                    (
                        cursor.lastrowid,
                        step_input.full_output,
                        len(step_input.full_output),
                    ),
                )
            if step_input.audit_report is not None:
                conn.execute(
                    "INSERT INTO audit_reports (step_id, report_json) VALUES (?, ?);",
                    (
                        cursor.lastrowid,
                        json.dumps(step_input.audit_report, ensure_ascii=False),
                    ),
                )
            conn.execute(
                """
                UPDATE tasks
                SET total_input_tokens = total_input_tokens + ?,
                    total_output_tokens = total_output_tokens + ?,
                    total_cached_tokens = total_cached_tokens + ?,
                    total_cost_usd = total_cost_usd + ?,
                    updated_at = ?
                WHERE task_id = ?;
                """,
                (
                    step_input.input_tokens,
                    step_input.output_tokens,
                    step_input.cached_tokens,
                    step_input.cost_usd,
                    now,
                    task_id,
                ),
            )
            step_row = conn.execute(
                """
                SELECT s.*, o.char_count AS output_char_count,
                       (o.step_id IS NOT NULL) AS has_full_output
                FROM step_runs AS s
                LEFT JOIN step_run_outputs AS o ON o.step_id = s.id
                WHERE s.id = ?;
                """,
                (cursor.lastrowid,),
            ).fetchone()
            assert step_row is not None
            return _row_to_step_run(step_row)

    def iter_acceptance_runs(self, repo_path: str | None = None) -> Iterator[StepRunRecord]:
        """Stream only observations from the selected project, in execution order."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT s.* FROM step_runs AS s JOIN tasks AS t ON s.task_id = t.task_id
                WHERE s.runner = 'acceptance' AND (? IS NULL OR t.repo_path = ?)
                ORDER BY s.id
                """,
                (repo_path, repo_path),
            )
            for row in rows:
                yield _row_to_step_run(row)

    def list_step_runs(self, task_id: str) -> list[StepRunRecord]:
        """List step_runs for a task in insertion order."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT s.*, o.char_count AS output_char_count,
                       (o.step_id IS NOT NULL) AS has_full_output
                FROM step_runs AS s
                LEFT JOIN step_run_outputs AS o ON o.step_id = s.id
                WHERE s.task_id = ?
                ORDER BY s.id ASC;
                """,
                (task_id,),
            ).fetchall()
            return [_row_to_step_run(row) for row in rows]

    def get_step_run_output(self, task_id: str, step_id: int) -> StepRunOutput | None:
        """Fetch the full persisted output for one step of a task."""
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT o.step_id, s.task_id, s.stage_id, o.output_text, o.char_count
                FROM step_run_outputs AS o
                JOIN step_runs AS s ON s.id = o.step_id
                WHERE o.step_id = ? AND s.task_id = ?;
                """,
                (step_id, task_id),
            ).fetchone()
            if row is None:
                return None
            return StepRunOutput(
                step_id=int(row["step_id"]),
                task_id=str(row["task_id"]),
                stage_id=str(row["stage_id"]),
                output=str(row["output_text"]),
                char_count=int(row["char_count"]),
            )

    def list_audit_reports(self, task_id: str) -> list[dict]:
        """List audit reports for a task, ordered by step ID."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT a.report_json, s.id AS step_id, s.stage_id, s.attempt, s.created_at
                FROM audit_reports AS a
                JOIN step_runs AS s ON s.id = a.step_id
                WHERE s.task_id = ?
                ORDER BY s.id ASC;
                """,
                (task_id,),
            ).fetchall()
            reports = []
            for row in rows:
                report = json.loads(str(row["report_json"]))
                if not isinstance(report, dict):
                    continue
                report.update(
                    step_id=int(row["step_id"]),
                    stage_id=str(row["stage_id"]),
                    attempt=int(row["attempt"]),
                    created_at=str(row["created_at"]),
                )
                reports.append(report)
            return reports

    def update_task_progress(
        self,
        task_id: str,
        *,
        current_stage: str | None = None,
        worktree_path: str | None = None,
        branch_name: str | None = None,
        pr_url: str | None = None,
        base_ref: str | None = None,
    ) -> TaskRecord:
        """Update active stage or worktree metadata on a RUNNING task."""
        now = _utc_now_iso()
        with self._connect(write=True) as conn:
            existing = _row_to_task(self._require_task_row(conn, task_id))
            if existing.status != TaskStatus.RUNNING:
                raise InvalidStateTransitionError(
                    f"Cannot update progress from status {existing.status.value}."
                )
            conn.execute(
                """
                UPDATE tasks
                SET current_stage = COALESCE(?, current_stage),
                    worktree_path = COALESCE(?, worktree_path),
                    branch_name = COALESCE(?, branch_name),
                    pr_url = COALESCE(?, pr_url),
                    base_ref = COALESCE(?, base_ref),
                    updated_at = ?
                WHERE task_id = ?;
                """,
                (current_stage, worktree_path, branch_name, pr_url, base_ref, now, task_id),
            )
            return _row_to_task(self._require_task_row(conn, task_id))

    def retry_task(
        self,
        task_id: str,
        *,
        target_stage: str,
        step_input: StepRunInput,
        role_overrides_json: str | None | _UnsetType = UNSET,
        verification_evidence_json: str | None | _UnsetType = UNSET,
        retry_state_json: str | None = None,
        worktree_path: str | None | _UnsetType = UNSET,
        branch_name: str | None | _UnsetType = UNSET,
        base_ref: str | None | _UnsetType = UNSET,
        clear_error: bool = True,
    ) -> TaskRecord:
        """Atomically transition a FAILED task to QUEUED and record its retry step_run."""
        now = _utc_now_iso()
        with self._connect(write=True) as conn:
            existing = _row_to_task(self._require_task_row(conn, task_id))
            if existing.status not in {TaskStatus.FAILED, TaskStatus.CANCELLED}:
                raise InvalidStateTransitionError(
                    f"Cannot retry task '{task_id}' from status {existing.status.value}."
                )
            validate_status_transition(existing.status, TaskStatus.QUEUED)
            if existing.depends_on_task_id is not None:
                dep_row = conn.execute(
                    "SELECT status FROM tasks WHERE task_id = ?;",
                    (existing.depends_on_task_id,),
                ).fetchone()
                dep_status = str(dep_row["status"]) if dep_row is not None else "MISSING"
                if dep_status != TaskStatus.COMPLETED.value:
                    raise DependencyNotMetError(
                        f"Task '{task_id}' depends on '{existing.depends_on_task_id}' "
                        f"(status: {dep_status})."
                    )

            next_overrides = (
                existing.role_overrides_json
                if isinstance(role_overrides_json, _UnsetType)
                else role_overrides_json
            )
            next_evidence = (
                existing.verification_evidence_json
                if isinstance(verification_evidence_json, _UnsetType)
                else verification_evidence_json
            )
            next_retry_state = (
                retry_state_json if retry_state_json is not None else existing.retry_state_json
            )
            next_worktree_path = (
                existing.worktree_path
                if isinstance(worktree_path, _UnsetType)
                else worktree_path
            )
            next_branch_name = (
                existing.branch_name if isinstance(branch_name, _UnsetType) else branch_name
            )
            next_base_ref = (
                existing.base_ref if isinstance(base_ref, _UnsetType) else base_ref
            )
            next_error = None if clear_error else existing.error

            conn.execute(
                """
                UPDATE tasks
                SET status = ?,
                    current_stage = ?,
                    paused_from_stage = NULL,
                    retry_after = NULL,
                    pending_decision_json = NULL,
                    parked_at = NULL,
                    parked_reason = NULL,
                    error = ?,
                    worktree_path = ?,
                    branch_name = ?,
                    base_ref = ?,
                    role_overrides_json = ?,
                    verification_evidence_json = ?,
                    retry_state_json = ?,
                    updated_at = ?
                WHERE task_id = ?;
                """,
                (
                    TaskStatus.QUEUED.value,
                    target_stage,
                    next_error,
                    next_worktree_path,
                    next_branch_name,
                    next_base_ref,
                    next_overrides,
                    next_evidence,
                    next_retry_state,
                    now,
                    task_id,
                ),
            )
            conn.execute(
                """
                INSERT INTO step_runs (
                    task_id, stage_id, role, runner, model, attempt, exit_code,
                    status, duration_sec, input_tokens, output_tokens, cached_tokens,
                    cost_usd, summary, error, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    task_id,
                    step_input.stage_id,
                    step_input.role,
                    step_input.runner,
                    step_input.model,
                    step_input.attempt,
                    step_input.exit_code,
                    step_input.status,
                    step_input.duration_sec,
                    step_input.input_tokens,
                    step_input.output_tokens,
                    step_input.cached_tokens,
                    step_input.cost_usd,
                    step_input.summary,
                    step_input.error,
                    now,
                ),
            )
            return _row_to_task(self._require_task_row(conn, task_id))

    def resolve_task(
        self,
        task_id: str,
        *,
        step_input: StepRunInput,
        pr_url: str | None = None,
        clear_worktree: bool = True,
    ) -> TaskRecord:
        """Atomically transition a FAILED task to COMPLETED and record manual resolution."""
        now = _utc_now_iso()
        with self._connect(write=True) as conn:
            existing = _row_to_task(self._require_task_row(conn, task_id))
            if existing.status not in {TaskStatus.FAILED, TaskStatus.CANCELLED}:
                raise InvalidStateTransitionError(
                    f"Cannot resolve task '{task_id}' from status {existing.status.value}."
                )
            validate_status_transition(existing.status, TaskStatus.COMPLETED)
            next_pr_url = pr_url.strip() if pr_url and pr_url.strip() else existing.pr_url
            next_worktree_path = None if clear_worktree else existing.worktree_path
            conn.execute(
                """
                UPDATE tasks
                SET status = ?,
                    current_stage = 'risk_gate',
                    paused_from_stage = NULL,
                    retry_after = NULL,
                    pending_decision_json = NULL,
                    parked_at = NULL,
                    parked_reason = NULL,
                    error = NULL,
                    worktree_path = ?,
                    pr_url = ?,
                    updated_at = ?
                WHERE task_id = ?;
                """,
                (
                    TaskStatus.COMPLETED.value,
                    next_worktree_path,
                    next_pr_url,
                    now,
                    task_id,
                ),
            )
            conn.execute(
                """
                INSERT INTO step_runs (
                    task_id, stage_id, role, runner, model, attempt, exit_code,
                    status, duration_sec, input_tokens, output_tokens, cached_tokens,
                    cost_usd, summary, error, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    task_id,
                    step_input.stage_id,
                    step_input.role,
                    step_input.runner,
                    step_input.model,
                    step_input.attempt,
                    step_input.exit_code,
                    step_input.status,
                    step_input.duration_sec,
                    step_input.input_tokens,
                    step_input.output_tokens,
                    step_input.cached_tokens,
                    step_input.cost_usd,
                    step_input.summary,
                    step_input.error,
                    now,
                ),
            )
            return _row_to_task(self._require_task_row(conn, task_id))

    def park_task(
        self,
        task_id: str,
        *,
        reason: str | None = None,
        step_input: StepRunInput | None = None,
    ) -> TaskRecord:
        """Mark a FAILED task as parked/postponed without losing work."""
        now = _utc_now_iso()
        with self._connect(write=True) as conn:
            existing = _row_to_task(self._require_task_row(conn, task_id))
            if existing.status not in {TaskStatus.FAILED, TaskStatus.CANCELLED}:
                raise InvalidStateTransitionError(
                    f"Cannot park task '{task_id}' from status {existing.status.value}."
                )
            conn.execute(
                """
                UPDATE tasks
                SET parked_at = ?,
                    parked_reason = ?,
                    updated_at = ?
                WHERE task_id = ?;
                """,
                (now, reason, now, task_id),
            )
            if step_input is not None:
                conn.execute(
                    """
                    INSERT INTO step_runs (
                        task_id, stage_id, role, runner, model, attempt, exit_code,
                        status, duration_sec, input_tokens, output_tokens, cached_tokens,
                        cost_usd, summary, error, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        task_id,
                        step_input.stage_id,
                        step_input.role,
                        step_input.runner,
                        step_input.model,
                        step_input.attempt,
                        step_input.exit_code,
                        step_input.status,
                        step_input.duration_sec,
                        step_input.input_tokens,
                        step_input.output_tokens,
                        step_input.cached_tokens,
                        step_input.cost_usd,
                        step_input.summary,
                        step_input.error,
                        now,
                    ),
                )
            return _row_to_task(self._require_task_row(conn, task_id))

    def save_verification_evidence(
        self,
        task_id: str,
        evidence_json: str | None,
    ) -> TaskRecord:
        """Persist serialized VerificationEvidence JSON for a task."""
        now = _utc_now_iso()
        with self._connect(write=True) as conn:
            self._require_task_row(conn, task_id)
            conn.execute(
                """
                UPDATE tasks
                SET verification_evidence_json = ?,
                    updated_at = ?
                WHERE task_id = ?;
                """,
                (evidence_json, now, task_id),
            )
            return _row_to_task(self._require_task_row(conn, task_id))

    def _require_discovery_row(
        self,
        conn: sqlite3.Connection,
        session_id: str,
    ) -> sqlite3.Row:
        row = conn.execute(
            "SELECT * FROM discovery_sessions WHERE session_id = ?;",
            (session_id,),
        ).fetchone()
        if row is None:
            raise DiscoverySessionNotFoundError(
                f"Discovery session '{session_id}' was not found."
            )
        return row

    def create_discovery_session(
        self,
        session_id: str,
        chat_id: int,
        repo_alias: str,
        repo_path: str,
        initial_idea: str,
        *,
        backlog_item_id: str | None = None,
    ) -> DiscoverySessionRecord:
        """Insert a new Discovery session in ACTIVE status."""
        now = _utc_now_iso()
        with self._connect(write=True) as conn:
            conn.execute(
                """
                INSERT INTO discovery_sessions (
                    session_id, chat_id, repo_alias, repo_path, initial_idea,
                    status, turns_json, backlog_item_id, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, '[]', ?, ?, ?);
                """,
                (
                    session_id,
                    chat_id,
                    repo_alias,
                    repo_path,
                    initial_idea,
                    DiscoveryStatus.ACTIVE.value,
                    backlog_item_id,
                    now,
                    now,
                ),
            )
            if backlog_item_id:
                link_budget_owner(conn, session_id, backlog_item_id)
            row = self._require_discovery_row(conn, session_id)
            return _row_to_discovery_session(row)

    def get_discovery_session(self, session_id: str) -> DiscoverySessionRecord | None:
        """Fetch a Discovery session by id or return None."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM discovery_sessions WHERE session_id = ?;",
                (session_id,),
            ).fetchone()
            return _row_to_discovery_session(row) if row is not None else None

    def get_active_discovery_session(self, chat_id: int) -> DiscoverySessionRecord | None:
        """Fetch the active Discovery session for a chat_id or return None."""
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM discovery_sessions
                WHERE chat_id = ? AND status = ?
                ORDER BY updated_at DESC, rowid DESC
                LIMIT 1;
                """,
                (chat_id, DiscoveryStatus.ACTIVE.value),
            ).fetchone()
            return _row_to_discovery_session(row) if row is not None else None

    def list_discovery_sessions(
        self,
        status: DiscoveryStatus | None = None,
        limit: int = 50,
    ) -> list[DiscoverySessionRecord]:
        """List Discovery sessions ordered by most recently updated, optionally filtered."""
        if limit <= 0:
            return []
        with self._connect() as conn:
            if status is not None:
                rows = conn.execute(
                    """
                    SELECT * FROM discovery_sessions
                    WHERE status = ?
                    ORDER BY updated_at DESC, rowid DESC
                    LIMIT ?;
                    """,
                    (status.value, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM discovery_sessions
                    ORDER BY updated_at DESC, rowid DESC
                    LIMIT ?;
                    """,
                    (limit,),
                ).fetchall()
            return [_row_to_discovery_session(row) for row in rows]

    def append_discovery_turn(
        self,
        session_id: str,
        role: str,
        content: str,
        *,
        latest_brief: str | None = None,
        latest_split: tuple[BacklogSplitProposal, ...] | None = None,
        input_tokens: int = 0,
        output_tokens: int = 0,
        cached_tokens: int = 0,
        cost_usd: float = 0.0,
    ) -> DiscoverySessionRecord:
        """Append a turn to an ACTIVE Discovery session and accumulate metrics."""
        now = _utc_now_iso()
        split_json = _serialize_split_proposals(latest_split)
        with self._connect(write=True) as conn:
            existing_row = self._require_discovery_row(conn, session_id)
            existing = _row_to_discovery_session(existing_row)
            if existing.status != DiscoveryStatus.ACTIVE:
                raise InvalidStateTransitionError(
                    f"Cannot append turn to Discovery session in status {existing.status.value}."
                )
            raw_turns = json.loads(str(existing_row["turns_json"] or "[]"))
            raw_turns.append({"role": role, "content": content, "created_at": now})
            conn.execute(
                """
                UPDATE discovery_sessions
                SET turns_json = ?,
                    latest_brief = COALESCE(?, latest_brief),
                    latest_split_json = COALESCE(?, latest_split_json),
                    total_input_tokens = total_input_tokens + ?,
                    total_output_tokens = total_output_tokens + ?,
                    total_cached_tokens = total_cached_tokens + ?,
                    total_cost_usd = total_cost_usd + ?,
                    updated_at = ?
                WHERE session_id = ?;
                """,
                (
                    json.dumps(raw_turns, ensure_ascii=False),
                    latest_brief,
                    split_json,
                    input_tokens,
                    output_tokens,
                    cached_tokens,
                    cost_usd,
                    now,
                    session_id,
                ),
            )
            return _row_to_discovery_session(self._require_discovery_row(conn, session_id))

    def set_discovery_backlog_item(
        self,
        session_id: str,
        backlog_item_id: str | None,
    ) -> DiscoverySessionRecord:
        """Link or unlink a Discovery session with a backlog item id."""
        now = _utc_now_iso()
        with self._connect(write=True) as conn:
            self._require_discovery_row(conn, session_id)
            conn.execute(
                """
                UPDATE discovery_sessions
                SET backlog_item_id = ?,
                    updated_at = ?
                WHERE session_id = ?;
                """,
                (backlog_item_id, now, session_id),
            )
            if backlog_item_id:
                link_budget_owner(conn, session_id, backlog_item_id)
            return _row_to_discovery_session(self._require_discovery_row(conn, session_id))

    def complete_discovery_session(
        self,
        session_id: str,
        status: DiscoveryStatus,
        *,
        created_task_id: str | None = None,
    ) -> DiscoverySessionRecord:
        """Transition an ACTIVE Discovery session to CONFIRMED or DISCARDED."""
        if status not in {DiscoveryStatus.CONFIRMED, DiscoveryStatus.DISCARDED}:
            raise InvalidStateTransitionError(
                f"Invalid target DiscoveryStatus '{status.value}'; expected CONFIRMED or DISCARDED."
            )
        now = _utc_now_iso()
        with self._connect(write=True) as conn:
            existing = _row_to_discovery_session(self._require_discovery_row(conn, session_id))
            if existing.status != DiscoveryStatus.ACTIVE:
                raise InvalidStateTransitionError(
                    f"Cannot transition Discovery session from {existing.status.value} "
                    f"to {status.value}."
                )
            conn.execute(
                """
                UPDATE discovery_sessions
                SET status = ?,
                    created_task_id = COALESCE(?, created_task_id),
                    updated_at = ?
                WHERE session_id = ?;
                """,
                (status.value, created_task_id, now, session_id),
            )
            if created_task_id:
                link_budget_owner(conn, session_id, created_task_id)
            return _row_to_discovery_session(self._require_discovery_row(conn, session_id))

    def prune_discovery_sessions(
        self,
        *,
        older_than_days: int = 30,
        now_iso: str | None = None,
    ) -> int:
        """Delete closed Discovery sessions older than older_than_days, preserving active/needed."""
        if older_than_days < 0:
            raise ValueError("older_than_days must be non-negative.")
        if older_than_days == 0:
            return 0
        now_dt = _parse_iso_utc(now_iso) if now_iso is not None else datetime.now(UTC)
        cutoff_dt = now_dt - timedelta(days=older_than_days)
        with self._connect(write=True) as conn:
            rows = conn.execute(
                """
                SELECT session_id, status, created_task_id, backlog_item_id, updated_at
                FROM discovery_sessions
                WHERE status IN (?, ?);
                """,
                (DiscoveryStatus.CONFIRMED.value, DiscoveryStatus.DISCARDED.value),
            ).fetchall()
            to_delete: list[str] = []
            for row in rows:
                if _parse_iso_utc(str(row["updated_at"])) >= cutoff_dt:
                    continue
                sid = str(row["session_id"])
                status_val = str(row["status"])
                created_task_id = (
                    str(row["created_task_id"]) if row["created_task_id"] is not None else None
                )
                backlog_item_id = (
                    str(row["backlog_item_id"]) if row["backlog_item_id"] is not None else None
                )
                if created_task_id is not None:
                    if status_val == DiscoveryStatus.DISCARDED.value:
                        continue
                    task_row = conn.execute(
                        "SELECT status FROM tasks WHERE task_id = ?;",
                        (created_task_id,),
                    ).fetchone()
                    if (
                        task_row is not None
                        and str(task_row["status"]) != TaskStatus.COMPLETED.value
                    ):
                        continue
                    if status_val == DiscoveryStatus.CONFIRMED.value:
                        unlinked_item = conn.execute(
                            """
                            SELECT 1 FROM backlog_items
                            WHERE (item_id = ? OR discovery_session_id = ?)
                              AND (task_id IS NULL OR task_id <> ?)
                            LIMIT 1;
                            """,
                            (backlog_item_id, sid, created_task_id),
                        ).fetchone()
                        if unlinked_item is not None:
                            continue
                to_delete.append(sid)
            if not to_delete:
                return 0
            placeholders = ", ".join("?" for _ in to_delete)
            now = _utc_now_iso()
            conn.execute(
                f"""
                UPDATE backlog_items
                SET discovery_session_id = NULL,
                    status = CASE
                        WHEN status = ? AND (
                            task_id IS NULL OR EXISTS (
                                SELECT 1 FROM tasks t
                                WHERE t.task_id = backlog_items.task_id AND t.status = ?
                            )
                        ) THEN ?
                        ELSE status
                    END,
                    updated_at = ?
                WHERE discovery_session_id IN ({placeholders});
                """,
                (
                    BacklogItemStatus.IN_DISCOVERY.value,
                    TaskStatus.CANCELLED.value,
                    BacklogItemStatus.OPEN.value,
                    now,
                    *to_delete,
                ),
            )
            cursor = conn.execute(
                f"DELETE FROM discovery_sessions WHERE session_id IN ({placeholders});",
                tuple(to_delete),
            )
            return int(cursor.rowcount)

    def get_runtime_setting(self, scope: str, key: str) -> str | None:
        """Fetch a persisted runtime setting JSON string for (scope, key)."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT value_json FROM runtime_settings WHERE scope = ? AND key = ?;",
                (scope, key),
            ).fetchone()
            return str(row["value_json"]) if row is not None else None

    def set_runtime_setting(self, scope: str, key: str, value_json: str) -> None:
        """Upsert a persisted runtime setting JSON string for (scope, key)."""
        now = _utc_now_iso()
        with self._connect(write=True) as conn:
            conn.execute(
                """
                INSERT INTO runtime_settings (scope, key, value_json, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(scope, key) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at = excluded.updated_at;
                """,
                (scope, key, value_json, now),
            )

    def delete_runtime_setting(self, scope: str, key: str) -> bool:
        """Delete a persisted runtime setting, returning True if a row was removed."""
        with self._connect(write=True) as conn:
            cursor = conn.execute(
                "DELETE FROM runtime_settings WHERE scope = ? AND key = ?;",
                (scope, key),
            )
            return int(cursor.rowcount) > 0

    def list_runtime_settings(self, scope: str | None = None) -> dict[tuple[str, str], str]:
        """List persisted runtime settings as {(scope, key): value_json}."""
        with self._connect() as conn:
            if scope is not None:
                rows = conn.execute(
                    "SELECT scope, key, value_json FROM runtime_settings WHERE scope = ? "
                    "ORDER BY scope ASC, key ASC;",
                    (scope,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT scope, key, value_json FROM runtime_settings "
                    "ORDER BY scope ASC, key ASC;"
                ).fetchall()
            return {(str(row["scope"]), str(row["key"])): str(row["value_json"]) for row in rows}

    def get_workflow_metrics(
        self,
        repo_path: str | None = None,
        workflow_name: str | None = None,
    ) -> list[WorkflowMetricsSummary]:
        """Compute comparable workflow execution metrics from tasks and step_runs."""
        filters: list[str] = []
        params: list[str] = []
        if repo_path is not None:
            filters.append("t.repo_path = ?")
            params.append(repo_path)
        if workflow_name is not None:
            filters.append("t.workflow_name = ?")
            params.append(workflow_name)
        where_clause = f"WHERE {' AND '.join(filters)}" if filters else ""

        query = f"""
            SELECT
                t.workflow_name AS workflow_name,
                COUNT(*) AS total_tasks,
                SUM(CASE WHEN t.status = 'COMPLETED' THEN 1 ELSE 0 END) AS completed_tasks,
                SUM(CASE WHEN t.status = 'FAILED' THEN 1 ELSE 0 END) AS failed_tasks,
                SUM(CASE WHEN t.status = 'CANCELLED' THEN 1 ELSE 0 END) AS cancelled_tasks,
                SUM(
                    CASE WHEN t.status IN (
                        'QUEUED', 'RUNNING', 'PAUSED_COOLDOWN', 'AWAITING_APPROVAL'
                    ) THEN 1 ELSE 0 END
                ) AS active_tasks,
                COALESCE(SUM(t.total_cost_usd), 0.0) AS total_cost_usd,
                COALESCE(AVG(t.total_cost_usd), 0.0) AS avg_cost_usd,
                COALESCE(SUM(t.total_input_tokens), 0) AS total_input_tokens,
                COALESCE(SUM(t.total_output_tokens), 0) AS total_output_tokens,
                COALESCE(SUM(t.total_cached_tokens), 0) AS total_cached_tokens,
                COALESCE(AVG(COALESCE(sr.task_duration_sec, 0.0)), 0.0) AS avg_duration_sec,
                COALESCE(AVG(COALESCE(sr.step_count, 0.0)), 0.0) AS avg_step_runs
            FROM tasks t
            LEFT JOIN (
                SELECT
                    task_id,
                    COUNT(*) AS step_count,
                    COALESCE(SUM(duration_sec), 0.0) AS task_duration_sec
                FROM step_runs
                GROUP BY task_id
            ) sr ON sr.task_id = t.task_id
            {where_clause}
            GROUP BY t.workflow_name
            ORDER BY t.workflow_name ASC;
        """
        with self._connect() as conn:
            rows = conn.execute(query, tuple(params)).fetchall()

        summaries: list[WorkflowMetricsSummary] = []
        for row in rows:
            completed = int(row["completed_tasks"] or 0)
            failed = int(row["failed_tasks"] or 0)
            terminal_outcomes = completed + failed
            success_rate = (completed / terminal_outcomes) if terminal_outcomes > 0 else 0.0
            summaries.append(
                WorkflowMetricsSummary(
                    workflow_name=str(row["workflow_name"]),
                    total_tasks=int(row["total_tasks"] or 0),
                    completed_tasks=completed,
                    failed_tasks=failed,
                    cancelled_tasks=int(row["cancelled_tasks"] or 0),
                    active_tasks=int(row["active_tasks"] or 0),
                    success_rate=success_rate,
                    total_cost_usd=float(row["total_cost_usd"] or 0.0),
                    avg_cost_usd=float(row["avg_cost_usd"] or 0.0),
                    total_input_tokens=int(row["total_input_tokens"] or 0),
                    total_output_tokens=int(row["total_output_tokens"] or 0),
                    total_cached_tokens=int(row["total_cached_tokens"] or 0),
                    avg_duration_sec=float(row["avg_duration_sec"] or 0.0),
                    avg_step_runs=float(row["avg_step_runs"] or 0.0),
                )
            )
        return summaries

    def _require_backlog_row(self, conn: sqlite3.Connection, item_id: str) -> sqlite3.Row:
        row = conn.execute(
            "SELECT * FROM backlog_items WHERE item_id = ?;",
            (item_id,),
        ).fetchone()
        if row is None:
            raise BacklogItemNotFoundError(f"Backlog item '{item_id}' was not found.")
        return row

    def save_discovery_backlog(
        self,
        session: DiscoverySessionRecord,
        *,
        existing: BacklogItemRecord | None,
        new_item_id: str,
        title: str,
        summary: str,
        details_md: str,
        kind: BacklogItemKind,
        parent_id: str | None,
        priority: BacklogPriority,
    ) -> tuple[BacklogItemRecord, DiscoverySessionRecord]:
        """Persist a Discovery brief and both links in one write transaction."""
        now = _utc_now_iso()
        with self._connect(write=True) as conn:
            current = _row_to_discovery_session(
                self._require_discovery_row(conn, session.session_id)
            )
            if (
                current != session
                or current.status != DiscoveryStatus.ACTIVE
                or current.created_task_id
                or current.backlog_item_id != (existing.item_id if existing else None)
            ):
                raise InvalidStateTransitionError("Discovery session changed before saving.")
            if existing is not None:
                item = _row_to_backlog_item(self._require_backlog_row(conn, existing.item_id))
                if (
                    item != existing
                    or item.task_id
                    or item.status not in {BacklogItemStatus.OPEN, BacklogItemStatus.IN_DISCOVERY}
                    or item.discovery_session_id not in {None, session.session_id}
                    or item.repo_alias != session.repo_alias
                    or self._normalize_repo_path(item.repo_path)
                    != self._normalize_repo_path(session.repo_path)
                ):
                    raise InvalidStateTransitionError(
                        "Backlog Discovery link changed or conflicts."
                    )
                other_session = conn.execute(
                    "SELECT 1 FROM discovery_sessions WHERE backlog_item_id = ? "
                    "AND session_id <> ? AND (status <> 'DISCARDED' "
                    "OR created_task_id IS NOT NULL) LIMIT 1;",
                    (item.item_id, session.session_id),
                ).fetchone()
                if other_session is not None:
                    raise InvalidStateTransitionError("Backlog has another Discovery session.")
                item_id = item.item_id
                conn.execute(
                    """UPDATE backlog_items SET title = ?, summary = ?, details_md = ?,
                       status = ?, discovery_session_id = ?, updated_at = ? WHERE item_id = ?;""",
                    (title, summary, details_md, BacklogItemStatus.OPEN.value,
                     session.session_id, now, item_id),
                )
            else:
                if parent_id is not None:
                    parent = _row_to_backlog_item(self._require_backlog_row(conn, parent_id))
                    if (
                        kind != BacklogItemKind.FEATURE
                        or parent.kind != BacklogItemKind.PHASE
                        or parent.parent_id is not None
                        or parent.repo_alias != session.repo_alias
                    ):
                        raise InvalidStateTransitionError("Backlog parent changed or conflicts.")
                item_id = new_item_id
                conn.execute(
                    """INSERT INTO backlog_items (
                       item_id, repo_alias, repo_path, parent_id, kind, title, summary,
                       details_md, priority, status, position, discovery_session_id,
                       created_at, updated_at
                       ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?);""",
                    (item_id, session.repo_alias.strip(),
                     self._normalize_repo_path(session.repo_path),
                     parent_id, kind.value, title, summary, details_md, priority.value,
                     BacklogItemStatus.OPEN.value, session.session_id, now, now),
                )
                conn.execute(
                    "UPDATE discovery_sessions SET backlog_item_id = ?, updated_at = ? "
                    "WHERE session_id = ?;",
                    (item_id, now, session.session_id),
                )
            link_budget_owner(conn, session.session_id, item_id)
            return (
                _row_to_backlog_item(self._require_backlog_row(conn, item_id)),
                _row_to_discovery_session(self._require_discovery_row(conn, session.session_id)),
            )

    def create_backlog_item(
        self,
        item_id: str,
        repo_alias: str,
        repo_path: str,
        title: str,
        *,
        parent_id: str | None = None,
        kind: BacklogItemKind = BacklogItemKind.FEATURE,
        summary: str = "",
        details_md: str = "",
        priority: BacklogPriority = BacklogPriority.P2,
        status: BacklogItemStatus = BacklogItemStatus.OPEN,
        position: int = 0,
        discovery_session_id: str | None = None,
        task_id: str | None = None,
        source_key: str | None = None,
        import_base_title: str | None = None,
        import_base_details_md: str | None = None,
        import_base_priority: BacklogPriority | None = None,
    ) -> BacklogItemRecord:
        """Insert a new backlog item."""
        now = _utc_now_iso()
        with self._connect(write=True) as conn:
            conn.execute(
                """
                INSERT INTO backlog_items (
                    item_id, repo_alias, repo_path, parent_id, kind, title,
                    summary, details_md, priority, status, position,
                    discovery_session_id, task_id, source_key, created_at, updated_at,
                    import_base_title, import_base_details_md, import_base_priority
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    item_id,
                    repo_alias,
                    repo_path,
                    parent_id,
                    kind.value,
                    title,
                    summary,
                    details_md,
                    priority.value,
                    status.value,
                    position,
                    discovery_session_id,
                    task_id,
                    source_key,
                    now,
                    now,
                    import_base_title,
                    import_base_details_md,
                    import_base_priority.value if import_base_priority is not None else None,
                ),
            )
            return _row_to_backlog_item(self._require_backlog_row(conn, item_id))

    def split_backlog_item(
        self,
        origin: BacklogItemRecord,
        parts: Sequence[BacklogItemRecord],
        *,
        session: DiscoverySessionRecord,
    ) -> tuple[BacklogItemRecord, tuple[BacklogItemRecord, ...]]:
        """Create every part of an order or none. A single feature leaves the queue.

        A part that already exists comes from the same split. It has to say the same.
        """
        now = _utc_now_iso()
        with self._connect(write=True) as conn:
            current = _row_to_backlog_item(self._require_backlog_row(conn, origin.item_id))
            rows = [
                conn.execute(
                    "SELECT * FROM backlog_items WHERE item_id = ?;", (part.item_id,)
                ).fetchone()
                for part in parts
            ]
            for row, part in zip(rows, parts, strict=True):
                if row and (row["details_md"], row["summary"], row["priority"]) != (
                    part.details_md, part.summary, part.priority.value
                ):
                    raise InvalidStateTransitionError(
                        f"«{part.title}» ya existe con otro contenido. Edita esa ficha o cambia "
                        "el título de la parte."
                    )
            if all(rows):
                return current, tuple(map(_row_to_backlog_item, rows))
            if origin.kind != BacklogItemKind.PHASE and current.status not in {
                BacklogItemStatus.OPEN,
                BacklogItemStatus.IN_DISCOVERY,
            }:
                raise InvalidStateTransitionError(
                    "Esta ficha ya se lanzó, se dividió o se archivó. No se puede dividir."
                )
            if current != origin:
                raise InvalidStateTransitionError(
                    "La ficha ha cambiado mientras se dividía. Revísala y vuelve a intentarlo."
                )
            stored = _row_to_discovery_session(
                self._require_discovery_row(conn, session.session_id)
            )
            if stored != session:
                raise InvalidStateTransitionError(
                    "La conversación ha cambiado mientras se dividía. Revísala y vuelve a "
                    "intentarlo."
                )
            last = conn.execute(
                "SELECT COALESCE(MAX(position), -1) AS last FROM backlog_items "
                "WHERE repo_alias = ? AND parent_id IS ?;",
                (origin.repo_alias, parts[0].parent_id),
            ).fetchone()["last"]
            for offset, part in enumerate(parts, start=1):
                conn.execute(
                    """
                    INSERT OR IGNORE INTO backlog_items (
                        item_id, repo_alias, repo_path, parent_id, kind, title, summary,
                        details_md, priority, status, position, origin_key, split_session_id,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        part.item_id, part.repo_alias, part.repo_path, part.parent_id,
                        part.kind.value, part.title, part.summary, part.details_md,
                        part.priority.value, part.status.value, last + offset, part.origin_key,
                        session.session_id, now, now,
                    ),
                )
            if origin.kind != BacklogItemKind.PHASE:
                conn.execute(
                    "UPDATE backlog_items SET status = ?, updated_at = ? WHERE item_id = ?;",
                    (BacklogItemStatus.ARCHIVED.value, now, origin.item_id),
                )
            return (
                _row_to_backlog_item(self._require_backlog_row(conn, origin.item_id)),
                tuple(
                    _row_to_backlog_item(self._require_backlog_row(conn, part.item_id))
                    for part in parts
                ),
            )

    def get_backlog_item(self, item_id: str) -> BacklogItemRecord:
        """Fetch a backlog item by id or raise BacklogItemNotFoundError."""
        with self._connect() as conn:
            return _row_to_backlog_item(self._require_backlog_row(conn, item_id))

    def list_backlog_items(
        self,
        *,
        repo_alias: str | None = None,
        status: BacklogItemStatus | None = None,
        kind: BacklogItemKind | None = None,
        parent_id: str | None = None,
        include_archived: bool = False,
        order_by_updated: bool = False,
    ) -> list[BacklogItemRecord]:
        """List backlog items ordered by position/priority or most recently updated."""
        filters: list[str] = []
        params: list[Any] = []
        if repo_alias is not None:
            filters.append("repo_alias = ?")
            params.append(repo_alias)
        if status is not None:
            filters.append("status = ?")
            params.append(status.value)
        elif not include_archived:
            filters.append("status != ?")
            params.append(BacklogItemStatus.ARCHIVED.value)
        if kind is not None:
            filters.append("kind = ?")
            params.append(kind.value)
        if parent_id is not None:
            filters.append("parent_id = ?")
            params.append(parent_id)
        where_clause = f"WHERE {' AND '.join(filters)}" if filters else ""
        order_clause = (
            "ORDER BY updated_at DESC, created_at DESC, rowid DESC"
            if order_by_updated
            else """ORDER BY
                position ASC,
                CASE priority
                    WHEN 'P0' THEN 0
                    WHEN 'P1' THEN 1
                    WHEN 'P2' THEN 2
                    WHEN 'P3' THEN 3
                    ELSE 4
                END ASC,
                created_at ASC,
                rowid ASC"""
        )
        query = f"""
            SELECT * FROM backlog_items
            {where_clause}
            {order_clause};
        """
        with self._connect() as conn:
            rows = conn.execute(query, tuple(params)).fetchall()
            return [_row_to_backlog_item(row) for row in rows]

    def update_backlog_item(
        self,
        item_id: str,
        *,
        parent_id: str | None | _UnsetType = UNSET,
        kind: BacklogItemKind | _UnsetType = UNSET,
        title: str | _UnsetType = UNSET,
        summary: str | _UnsetType = UNSET,
        details_md: str | _UnsetType = UNSET,
        priority: BacklogPriority | _UnsetType = UNSET,
        status: BacklogItemStatus | _UnsetType = UNSET,
        position: int | _UnsetType = UNSET,
        discovery_session_id: str | None | _UnsetType = UNSET,
        task_id: str | None | _UnsetType = UNSET,
        source_key: str | None | _UnsetType = UNSET,
    ) -> BacklogItemRecord:
        """Update fields of an existing backlog item."""
        now = _utc_now_iso()
        updates: list[str] = []
        params: list[Any] = []

        if not isinstance(parent_id, _UnsetType):
            updates.append("parent_id = ?")
            params.append(parent_id)
        if not isinstance(kind, _UnsetType):
            updates.append("kind = ?")
            params.append(BacklogItemKind(kind).value)
        if not isinstance(title, _UnsetType):
            updates.append("title = ?")
            params.append(title)
        if not isinstance(summary, _UnsetType):
            updates.append("summary = ?")
            params.append(summary)
        if not isinstance(details_md, _UnsetType):
            updates.append("details_md = ?")
            params.append(details_md)
        if not isinstance(priority, _UnsetType):
            updates.append("priority = ?")
            params.append(BacklogPriority(priority).value)
        if not isinstance(status, _UnsetType):
            updates.append("status = ?")
            params.append(BacklogItemStatus(status).value)
        if not isinstance(position, _UnsetType):
            updates.append("position = ?")
            params.append(position)
        if not isinstance(discovery_session_id, _UnsetType):
            updates.append("discovery_session_id = ?")
            params.append(discovery_session_id)
        if not isinstance(task_id, _UnsetType):
            updates.append("task_id = ?")
            params.append(task_id)
        if not isinstance(source_key, _UnsetType):
            updates.append("source_key = ?")
            params.append(source_key)

        with self._connect(write=True) as conn:
            self._require_backlog_row(conn, item_id)
            if not updates:
                return _row_to_backlog_item(self._require_backlog_row(conn, item_id))
            updates.append("updated_at = ?")
            params.append(now)
            params.append(item_id)
            conn.execute(
                f"UPDATE backlog_items SET {', '.join(updates)} WHERE item_id = ?;",
                tuple(params),
            )
            return _row_to_backlog_item(self._require_backlog_row(conn, item_id))

    def revise_backlog_item(
        self,
        item_id: str,
        expected_rev: str,
        *,
        title: str,
        summary: str,
        details_md: str,
        priority: BacklogPriority,
    ) -> BacklogItemRecord:
        """Replace the text of an item, only if it still is the one with ``expected_rev``."""
        with self._connect(write=True) as conn:
            current = _row_to_backlog_item(self._require_backlog_row(conn, item_id))
            revised = replace(
                current, title=title, summary=summary, details_md=details_md, priority=priority
            )
            if revised == current:
                return current
            if content_rev(current) != expected_rev:
                raise BacklogItemChangedError(f"Backlog item '{item_id}' changed meanwhile.")
            conn.execute(
                "UPDATE backlog_items SET title = ?, summary = ?, details_md = ?, priority = ?,"
                " updated_at = ? WHERE item_id = ?;",
                (title, summary, details_md, priority.value, _utc_now_iso(), item_id),
            )
            return _row_to_backlog_item(self._require_backlog_row(conn, item_id))

    def delete_backlog_item(self, item_id: str) -> int:
        """Delete a backlog item (cascading children if phase) and return deleted count."""
        with self._connect(write=True) as conn:
            self._require_backlog_row(conn, item_id)
            count_row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM backlog_items WHERE item_id = ? OR parent_id = ?;",
                (item_id, item_id),
            ).fetchone()
            expected_deleted = int(count_row["cnt"]) if count_row is not None else 1
            conn.execute("DELETE FROM backlog_items WHERE item_id = ?;", (item_id,))
            return expected_deleted

    def find_backlog_item_by_source_key(
        self,
        repo_alias: str,
        source_key: str,
    ) -> BacklogItemRecord | None:
        """Fetch a backlog item by (repo_alias, source_key) or return None."""
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM backlog_items
                WHERE repo_alias = ? AND source_key = ?
                LIMIT 1;
                """,
                (repo_alias, source_key),
            ).fetchone()
            return _row_to_backlog_item(row) if row is not None else None

    @staticmethod
    def _normalize_repo_path(raw: str) -> str:
        try:
            return str(Path(raw).resolve())
        except OSError:
            return raw.strip()

    @staticmethod
    def _is_task_protected_for_import(
        conn: sqlite3.Connection,
        task_id: str,
        current_status: BacklogItemStatus,
        target_status: BacklogItemStatus,
    ) -> bool:
        """Check active task statuses and completed-task anti-oscillation for a task_id."""
        active_task_statuses = {
            TaskStatus.QUEUED.value,
            TaskStatus.RUNNING.value,
            TaskStatus.PAUSED_COOLDOWN.value,
            TaskStatus.AWAITING_APPROVAL.value,
            TaskStatus.FAILED.value,
        }
        task_row = conn.execute(
            "SELECT status FROM tasks WHERE task_id = ?;",
            (task_id,),
        ).fetchone()
        if task_row is None:
            return False
        task_status = str(task_row["status"])
        if task_status in active_task_statuses:
            return True
        if (
            task_status == TaskStatus.COMPLETED.value
            and current_status
            in {
                BacklogItemStatus.QUEUED,
                BacklogItemStatus.DONE,
                BacklogItemStatus.ARCHIVED,
                BacklogItemStatus.IN_DISCOVERY,
            }
            and target_status not in {BacklogItemStatus.DONE, BacklogItemStatus.ARCHIVED}
        ):
            return True
        return False

    @classmethod
    def _is_import_status_protected(
        cls,
        conn: sqlite3.Connection,
        current: BacklogItemRecord,
        target_status: BacklogItemStatus,
    ) -> bool:
        """Check active task/discovery and completed-task guards in the active transaction."""
        if current.task_id and cls._is_task_protected_for_import(
            conn,
            current.task_id,
            current.status,
            target_status,
        ):
            return True

        if current.discovery_session_id:
            disc_rows = conn.execute(
                """
                SELECT session_id, status, created_task_id
                FROM discovery_sessions
                WHERE session_id = ? OR backlog_item_id = ?;
                """,
                (current.discovery_session_id, current.item_id),
            ).fetchall()
        else:
            disc_rows = conn.execute(
                """
                SELECT session_id, status, created_task_id
                FROM discovery_sessions
                WHERE backlog_item_id = ?;
                """,
                (current.item_id,),
            ).fetchall()

        for row in disc_rows:
            if str(row["status"]) == DiscoveryStatus.ACTIVE.value:
                return True
            created_task_id = row["created_task_id"]
            if created_task_id and cls._is_task_protected_for_import(
                conn,
                str(created_task_id),
                current.status,
                target_status,
            ):
                return True

        return False

    def update_backlog_item_from_import(
        self,
        item_id: str,
        *,
        expected_repo_path: str,
        repo_alias: str | _UnsetType = UNSET,
        title: str | _UnsetType = UNSET,
        details_md: str | _UnsetType = UNSET,
        priority: BacklogPriority | _UnsetType = UNSET,
        parent_id: str | None | _UnsetType = UNSET,
        status: BacklogItemStatus | _UnsetType = UNSET,
    ) -> BacklogImportItemResult:
        """Atomically reconcile an imported backlog item inside one write transaction."""
        now = _utc_now_iso()
        expected_norm = self._normalize_repo_path(expected_repo_path)

        with self._connect(write=True) as conn:
            current = _row_to_backlog_item(self._require_backlog_row(conn, item_id))
            if self._normalize_repo_path(current.repo_path) != expected_norm:
                raise ValueError(
                    f"Repository identity conflict for item '{item_id}': "
                    f"belongs to '{current.repo_path}', not '{expected_repo_path}'."
                )

            field_updates: list[str] = []
            field_params: list[Any] = []
            base_updates: list[str] = []
            base_params: list[Any] = []

            if not isinstance(repo_alias, _UnsetType):
                cleaned_alias = repo_alias.strip()
                if not cleaned_alias:
                    raise ValueError("repo_alias must not be empty.")
                if cleaned_alias != current.repo_alias:
                    alias_rows = conn.execute(
                        (
                            "SELECT item_id, repo_path, source_key FROM backlog_items "
                            "WHERE repo_alias = ?;"
                        ),
                        (cleaned_alias,),
                    ).fetchall()
                    for row in alias_rows:
                        if self._normalize_repo_path(str(row["repo_path"])) != expected_norm:
                            raise ValueError(
                                f"Repository identity conflict for alias '{cleaned_alias}': "
                                f"existing item '{row['item_id']}' belongs to "
                                f"'{row['repo_path']}', not '{expected_repo_path}'."
                            )
                        if (
                            current.source_key is not None
                            and row["source_key"] == current.source_key
                            and str(row["item_id"]) != current.item_id
                        ):
                            raise ValueError(
                                f"Duplicate backlog source_key '{current.source_key}' already "
                                f"exists under alias '{cleaned_alias}'."
                            )
                    field_updates.append("repo_alias = ?")
                    field_params.append(cleaned_alias)

            reconciled = reconcile_import_fields(
                current,
                title=title,
                details_md=details_md,
                priority=priority,
            )
            if reconciled.title_update is not None:
                field_updates.append("title = ?")
                field_params.append(reconciled.title_update)
            if reconciled.details_md_update is not None:
                field_updates.append("details_md = ?")
                field_params.append(reconciled.details_md_update)
            if reconciled.priority_update is not None:
                field_updates.append("priority = ?")
                field_params.append(reconciled.priority_update.value)

            if not isinstance(reconciled.base_title_update, _UnsetType):
                base_updates.append("import_base_title = ?")
                base_params.append(reconciled.base_title_update)
            if not isinstance(reconciled.base_details_md_update, _UnsetType):
                base_updates.append("import_base_details_md = ?")
                base_params.append(reconciled.base_details_md_update)
            if not isinstance(reconciled.base_priority_update, _UnsetType):
                base_updates.append("import_base_priority = ?")
                base_params.append(reconciled.base_priority_update.value)

            if not isinstance(parent_id, _UnsetType) and current.kind == BacklogItemKind.FEATURE:
                norm_parent = parent_id.strip() if isinstance(parent_id, str) else None
                if norm_parent == "":
                    norm_parent = None
                if norm_parent != current.parent_id:
                    field_updates.append("parent_id = ?")
                    field_params.append(norm_parent)

            if not isinstance(status, _UnsetType):
                target_status = BacklogItemStatus(status)
                if target_status != current.status and not self._is_import_status_protected(
                    conn, current, target_status
                ):
                    field_updates.append("status = ?")
                    field_params.append(target_status.value)

            if not field_updates and not base_updates:
                return BacklogImportItemResult(
                    item=current,
                    changed=False,
                    conflict_fields=reconciled.conflict_fields,
                )

            all_updates = [*field_updates, *base_updates]
            all_params = [*field_params, *base_params]
            changed = bool(field_updates)
            if changed:
                all_updates.append("updated_at = ?")
                all_params.append(now)
            all_params.append(item_id)
            conn.execute(
                f"UPDATE backlog_items SET {', '.join(all_updates)} WHERE item_id = ?;",
                tuple(all_params),
            )
            return BacklogImportItemResult(
                item=_row_to_backlog_item(self._require_backlog_row(conn, item_id)),
                changed=changed,
                conflict_fields=reconciled.conflict_fields,
            )

    def repair_backlog_link(self, item_id: str, *, apply: bool = False) -> BacklogLinkRepair:
        """Take one snapshot. On apply, acquire the writer lock before checking provenance."""
        if not self._db_path.is_file():
            raise ValueError("Se necesita una base de datos existente.")
        try:
            if not apply:
                ro_uri = f"{self._db_path.resolve().as_uri()}?mode=ro"
                conn = sqlite3.connect(ro_uri, uri=True, timeout=30.0, isolation_level=None)
                conn.row_factory = sqlite3.Row
                try:
                    conn.execute("PRAGMA query_only=ON")
                    conn.execute("BEGIN")
                    return self._run_repair_backlog_link(conn, item_id, apply=False)
                finally:
                    conn.close()
            with self._connect(write=True) as conn:
                return self._run_repair_backlog_link(conn, item_id, apply=True)
        except sqlite3.Error as exc:
            raise ValueError(f"Base SQLite no válida o esquema incompleto: {exc}") from exc

    def _run_repair_backlog_link(
        self,
        conn: sqlite3.Connection,
        item_id: str,
        *,
        apply: bool,
    ) -> BacklogLinkRepair:
        item = _row_to_backlog_item(self._require_backlog_row(conn, item_id))
        if not item.discovery_session_id:
            raise ValueError("La ficha no conserva un enlace a Discovery.")
        session = _row_to_discovery_session(
            self._require_discovery_row(conn, item.discovery_session_id)
        )
        if not session.created_task_id:
            raise ValueError("La sesión no conserva un identificador de tarea.")
        task = _row_to_task(self._require_task_row(conn, session.created_task_id))
        paths = (item.repo_path, session.repo_path, task.repo_path)
        if (
            not all(Path(p).is_absolute() for p in paths)
            or len({self._normalize_repo_path(p) for p in paths}) != 1
        ):
            raise ValueError("Las referencias no corresponden al mismo repositorio.")
        plan = plan_backlog_link(item, session, task)
        conflict = conn.execute(
            """
            SELECT 1 FROM discovery_sessions
            WHERE session_id <> ? AND (
                created_task_id = ? OR (
                    backlog_item_id = ?
                    AND (created_task_id IS NOT NULL OR status IN ('ACTIVE', 'CONFIRMED'))
                )
            )
            UNION ALL
            SELECT 1 FROM backlog_items
            WHERE item_id <> ? AND (task_id = ? OR discovery_session_id = ?)
            LIMIT 1
            """,
            (
                session.session_id,
                task.task_id,
                item_id,
                item_id,
                task.task_id,
                session.session_id,
            ),
        ).fetchone()
        if conflict:
            raise ValueError("Hay otra sesión, tarea o ficha vinculada. Revisar manualmente.")
        if not apply or plan.action == "unchanged":
            return plan
        conn.execute(
            "UPDATE backlog_items SET task_id = ?, status = ?, updated_at = ? "
            "WHERE item_id = ?",
            (task.task_id, plan.item_status.value, _utc_now_iso(), item_id),
        )
        return replace(plan, action="linked")


    def find_backlog_item_for_task(self, task: TaskRecord) -> str | None:
        """Return the sole persisted backlink, scoped to the task repository."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT item_id, repo_path FROM backlog_items WHERE task_id = ? LIMIT 2",
                (task.task_id,),
            ).fetchall()
        if len(rows) == 1 and self._normalize_repo_path(
            rows[0]["repo_path"]
        ) == self._normalize_repo_path(task.repo_path):
            return str(rows[0]["item_id"])
        return None
