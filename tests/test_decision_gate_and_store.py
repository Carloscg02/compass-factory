"""TDD tests for pure semantic decision gate domain and SQLite pending_decision_json migration."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.core.decision_gate import (
    deserialize_human_decision,
    extract_decision_context_from_texts,
    format_decision_for_notification,
    parse_spec_decision,
    serialize_human_decision,
)
from compass_factory.core.models import (
    HumanDecisionPrompt,
    NotificationEvent,
    SpecDecisionOutcome,
    TaskRecord,
    TaskStatus,
)


def test_models_preserve_defaults_and_new_fields() -> None:
    record = TaskRecord(
        task_id="task-1",
        repo_path="/tmp/repo",
        title="Add feature",
        status=TaskStatus.QUEUED,
        current_stage="spec",
        paused_from_stage=None,
        retry_after=None,
        worktree_path=None,
        branch_name=None,
        error=None,
        total_input_tokens=0,
        total_output_tokens=0,
        total_cached_tokens=0,
        total_cost_usd=0.0,
        created_at="2026-01-01T00:00:00+00:00",
        updated_at="2026-01-01T00:00:00+00:00",
    )
    assert record.pending_decision_json is None

    event = NotificationEvent(
        event_type="task_awaiting_approval",
        task_id="task-1",
        repo_path="/tmp/repo",
        title="Add feature",
        status=TaskStatus.AWAITING_APPROVAL,
        stage_id="spec",
        total_cost_usd=0.0,
        message="Need decision",
        created_at="2026-01-01T00:00:00+00:00",
    )
    assert event.decision_options == ()


def test_parse_spec_decision_default_proceed_cases() -> None:
    assert parse_spec_decision("Spec completed cleanly without marker.") == (
        SpecDecisionOutcome.PROCEED,
        None,
    )
    assert parse_spec_decision("All clear.\nSPEC_DECISION: PROCEED\n") == (
        SpecDecisionOutcome.PROCEED,
        None,
    )


@pytest.mark.parametrize(
    "output",
    [
        "SPEC_DECISION: NEEDS_HUMAN_DECISION\n   \n",
        "SPEC_DECISION: NEEDS_HUMAN_DECISION\n---HUMAN_DECISION---\n---END_HUMAN_DECISION---\n",
        "SPEC_DECISION: NEEDS_HUMAN_DECISION\n---HUMAN_DECISION---\nADRs: ADR-0001\n",
        "SPEC_DECISION: NEEDS_HUMAN_DECISION\n---HUMAN_DECISION---\n1. CSV\n2. JSON\n"
        "---END_HUMAN_DECISION---",
        "**SPEC_DECISION:** `NEEDS_HUMAN_DECISION`\n",
    ],
    ids=["nothing", "empty block", "only adrs", "only options", "emphasis"],
)
def test_an_explicit_request_with_an_invalid_block_still_asks(output) -> None:
    outcome, prompt = parse_spec_decision(f"¿Exportamos en CSV o en JSON?\n\n{output}")
    assert outcome == SpecDecisionOutcome.NEEDS_HUMAN_DECISION
    assert prompt is not None
    assert "¿Exportamos en CSV o en JSON?" in prompt.summary
    assert prompt.options == (("CSV", "JSON") if "1. CSV" in output else ())
    assert deserialize_human_decision(serialize_human_decision(prompt)).summary == prompt.summary


def test_a_final_proceed_overrides_an_earlier_broken_request() -> None:
    output = "SPEC_DECISION: NEEDS_HUMAN_DECISION was considered.\n\nSPEC_DECISION: PROCEED"
    assert parse_spec_decision(output) == (SpecDecisionOutcome.PROCEED, None)


def test_parse_spec_decision_uses_last_marker_and_extracts_full_block() -> None:
    output = """
    Initial note: SPEC_DECISION: PROCEED was considered.

    SPEC_DECISION: NEEDS_HUMAN_DECISION
    ---HUMAN_DECISION---
    Affected ADRs: ADR-0001, ADR-0002; ADR-0003
    Summary: Changing persistence from SQLite to Redis breaks ADR-0001 and adds an external service.
    Options:
    1. Keep SQLite WAL and add an in-memory cache (Recommended)
    2. Migrate primary queue to Redis and write a new ADR
    3. Defer persistence changes and only optimize queries
    4. Extra option that must be ignored
    ---END_HUMAN_DECISION---
    """
    outcome, prompt = parse_spec_decision(output)
    assert outcome == SpecDecisionOutcome.NEEDS_HUMAN_DECISION
    assert prompt is not None
    assert prompt.affected_adrs == ("ADR-0001", "ADR-0002", "ADR-0003")
    assert "Changing persistence from SQLite to Redis" in prompt.summary
    assert "Affected ADRs:" not in prompt.summary
    assert prompt.options == (
        "Keep SQLite WAL and add an in-memory cache (Recommended)",
        "Migrate primary queue to Redis and write a new ADR",
        "Defer persistence changes and only optimize queries",
    )
    assert "---HUMAN_DECISION---" not in prompt.raw_block
    assert "Affected ADRs:" in prompt.raw_block


def test_parse_spec_decision_without_delimiters_and_case_insensitive() -> None:
    output = """
    spec_decision: needs_human_decision
    ADRs: none
    We need to choose the authentication flow for webhooks before writing code.
    1) Shared HMAC-SHA256 secret header (Recommended)
    2) Mutual TLS client certificates
    """
    outcome, prompt = parse_spec_decision(output)
    assert outcome == SpecDecisionOutcome.NEEDS_HUMAN_DECISION
    assert prompt is not None
    assert prompt.affected_adrs == ()
    assert "authentication flow for webhooks" in prompt.summary
    assert prompt.options == (
        "Shared HMAC-SHA256 secret header (Recommended)",
        "Mutual TLS client certificates",
    )


def test_serialize_deserialize_and_format_notification() -> None:
    prompt = HumanDecisionPrompt(
        summary="Elige si añadir dependencia externa para colas distribuidas.",
        affected_adrs=("ADR-0001",),
        options=("Mantener SQLite WAL", "Añadir Redis"),
        raw_block="raw",
    )
    raw_json = serialize_human_decision(prompt)
    restored = deserialize_human_decision(raw_json)
    assert restored == prompt

    with pytest.raises(ValueError):
        deserialize_human_decision("not-json")

    formatted = format_decision_for_notification(prompt)
    assert "ADR-0001" in formatted
    assert "Elige si añadir dependencia externa" in formatted
    assert "1. Mantener SQLite WAL" in formatted
    assert "2. Añadir Redis" in formatted


def test_extract_decision_context_from_texts_respects_max_chars() -> None:
    assert extract_decision_context_from_texts(None, None) is None
    assert extract_decision_context_from_texts("   ", "  ") is None

    decisions_md = "# ADRs\n" + ("ADR-0001: Hexagonal architecture.\n" * 40)
    arch_md = "# Architecture\n" + ("Pure domain in core/.\n" * 40)
    excerpt = extract_decision_context_from_texts(decisions_md, arch_md, max_chars=250)
    assert excerpt is not None
    assert len(excerpt) <= 250
    assert "ADR-0001" in excerpt


def test_sqlite_store_migrates_legacy_db_and_clears_pending_decision(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_factory.db"
    # Create Spec 06 schema without pending_decision_json column
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE tasks (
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
            pause_after_spec INTEGER NOT NULL DEFAULT 0
        );
        INSERT INTO tasks (
            task_id, repo_path, title, status, current_stage, created_at, updated_at
        ) VALUES (
            'task-legacy', '/tmp/repo', 'Legacy task', 'RUNNING', 'spec',
            '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00'
        );
        """
    )
    conn.close()

    store = SqliteTaskStore(db_path)
    store.initialize()
    # Idempotent re-initialization
    store.initialize()

    legacy_task = store.get_task("task-legacy")
    assert legacy_task is not None
    assert legacy_task.pending_decision_json is None

    payload = serialize_human_decision(
        HumanDecisionPrompt(
            summary="Need choice",
            affected_adrs=("ADR-0001",),
            options=("Option A", "Option B"),
        )
    )
    awaiting = store.transition_task(
        "task-legacy",
        TaskStatus.AWAITING_APPROVAL,
        current_stage="spec",
        pending_decision_json=payload,
    )
    assert awaiting.pending_decision_json == payload

    # Transitioning AWAITING_APPROVAL -> AWAITING_APPROVAL without passing payload preserves it
    # (or transitioning to QUEUED clears it automatically)
    queued = store.transition_task(
        "task-legacy",
        TaskStatus.QUEUED,
        current_stage="spec",
    )
    assert queued.pending_decision_json is None

    # Also verify transition to COMPLETED/CANCELLED clears pending_decision_json
    running = store.transition_task("task-legacy", TaskStatus.RUNNING, current_stage="spec")
    assert running.pending_decision_json is None
    awaiting_again = store.transition_task(
        "task-legacy",
        TaskStatus.AWAITING_APPROVAL,
        current_stage="spec",
        pending_decision_json=payload,
    )
    assert awaiting_again.pending_decision_json == payload
    cancelled = store.transition_task("task-legacy", TaskStatus.CANCELLED, current_stage="spec")
    assert cancelled.pending_decision_json is None


def test_parse_spec_decision_filters_none_with_parenthetical_and_strips_file_links() -> None:
    output = (
        "SPEC_DECISION: NEEDS_HUMAN_DECISION\n"
        "---HUMAN_DECISION---\n"
        "ADRs: none (creates new persistence ADR)\n"
        "Update [calculator.py](file:///tmp/worktree/src/sandbox_app/calculator.py) "
        "and file:///tmp/worktree/store.py for history.\n"
        "1. Use SQLite in [db.py](file:///tmp/worktree/db.py)\n"
        "2. Use JSON storage\n"
        "---END_HUMAN_DECISION---\n"
    )
    outcome, prompt = parse_spec_decision(output)
    assert outcome == SpecDecisionOutcome.NEEDS_HUMAN_DECISION
    assert prompt is not None
    assert prompt.affected_adrs == ()
    assert "file://" not in prompt.summary
    assert "calculator.py" in prompt.summary
    assert "store.py" in prompt.summary
    assert prompt.options == ("Use SQLite in db.py", "Use JSON storage")

    output_real_adrs = """
SPEC_DECISION: NEEDS_HUMAN_DECISION
---HUMAN_DECISION---
ADRs: ADR-0001 (hexagonal), ADR-0002 (FSM)
Need decision on core boundary.
1. Keep boundary
---END_HUMAN_DECISION---
"""
    outcome2, prompt2 = parse_spec_decision(output_real_adrs)
    assert outcome2 == SpecDecisionOutcome.NEEDS_HUMAN_DECISION
    assert prompt2 is not None
    assert prompt2.affected_adrs == ("ADR-0001 (hexagonal)", "ADR-0002 (FSM)")
