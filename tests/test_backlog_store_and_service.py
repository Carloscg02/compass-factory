"""TDD tests for Task 1: Backlog models, SQLite WAL store, and BacklogService (CA-1..3)."""

from __future__ import annotations

import json
import sqlite3
import subprocess
from pathlib import Path

import pytest

from compass_factory.adapters.notifiers import JsonlFileNotifier
from compass_factory.adapters.sqlite_store import (
    BacklogItemNotFoundError,
    SqliteTaskStore,
)
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.adapters.workflow_loader import FileWorkflowLoader
from compass_factory.core.backlog import BacklogService
from compass_factory.core.fsm import DEFAULT_PIPELINE_STAGES, InvalidStateTransitionError
from compass_factory.core.models import (
    BacklogItemKind,
    BacklogItemRecord,
    BacklogItemStatus,
    BacklogPriority,
    BacklogSplitProposal,
    DiscoverySessionRecord,
    DiscoveryStatus,
    FactoryConfig,
    ModelPresetConfig,
    RiskPolicyConfig,
    RoleRoutingConfig,
    RunRequest,
    RunResult,
    RunStatus,
    TaskStatus,
    TimeoutConfig,
    VerificationCommands,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.core.registry import RunnerRegistry
from compass_factory.ports.backlog_store import BacklogStorePort


class _StubRunner:
    def __init__(self, name: str = "agy") -> None:
        self.name = name

    def run(self, request: RunRequest) -> RunResult:
        _ = request
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok")


class _StubWorktreeManager:
    pass


def _init_git_repo(repo_path: Path) -> None:
    repo_path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.name", "Test User"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )
    (repo_path / "README.md").write_text("# Demo\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "Initial commit"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )


def _make_config(tmp_path: Path) -> FactoryConfig:
    return FactoryConfig(
        db_path=tmp_path / "factory.db",
        worktree_base_dir=tmp_path / "worktrees",
        brain_path=None,
        commands=VerificationCommands(test_cmd="true", lint_cmd="true", e2e_cmd="N/A"),
        roles={
            "spec_writer": RoleRoutingConfig(runner="agy", model="fast"),
            "builder": RoleRoutingConfig(runner="agy", model="fast"),
            "auditor": RoleRoutingConfig(runner="opencode", model="fast"),
        },
        stages=DEFAULT_PIPELINE_STAGES,
        timeouts=TimeoutConfig(agent_timeout_sec=30, command_timeout_sec=30),
        risk_policy=RiskPolicyConfig(auto_merge_low_risk=True, max_diff_lines=400),
        active_preset="balanced",
        presets={
            "balanced": ModelPresetConfig(
                name="balanced",
                description="Balanced",
                roles={"builder": RoleRoutingConfig(runner="agy", model="pro")},
            )
        },
    )


def _make_orchestrator(store: SqliteTaskStore) -> SddPipelineOrchestrator:
    registry = RunnerRegistry()
    registry.register("agy", _StubRunner("agy"))
    registry.register("opencode", _StubRunner("opencode"))
    return SddPipelineOrchestrator(
        store=store,
        worktree_manager=_StubWorktreeManager(),  # type: ignore[arg-type]
        runner_registry=registry,
        checker=SubprocessChecker(),
        workflow_loader=FileWorkflowLoader(),
    )


def test_domain_models_and_discovery_session_retrocompatibility() -> None:
    assert BacklogItemKind.FEATURE == "feature"
    assert BacklogItemKind.PHASE == "phase"
    assert BacklogItemStatus.OPEN == "OPEN"
    assert BacklogItemStatus.IN_DISCOVERY == "IN_DISCOVERY"
    assert BacklogItemStatus.QUEUED == "QUEUED"
    assert BacklogItemStatus.DONE == "DONE"
    assert BacklogItemStatus.ARCHIVED == "ARCHIVED"
    assert BacklogPriority.P0 == "P0"
    assert BacklogPriority.P2 == "P2"

    proposal = BacklogSplitProposal(
        title="Spec 1: Store",
        summary="SQLite schema",
        details_md="## Details",
        priority=BacklogPriority.P1,
    )
    assert proposal.title == "Spec 1: Store"

    legacy_session = DiscoverySessionRecord(
        session_id="disc-1234",
        chat_id=1,
        repo_alias="demo",
        repo_path="/repos/demo",
        initial_idea="Idea",
        status=DiscoveryStatus.ACTIVE,
        turns=(),
        latest_brief=None,
        created_task_id=None,
        total_input_tokens=0,
        total_output_tokens=0,
        total_cached_tokens=0,
        total_cost_usd=0.0,
        created_at="2026-12-12T00:00:00+00:00",
        updated_at="2026-12-12T00:00:00+00:00",
    )
    assert legacy_session.backlog_item_id is None
    assert legacy_session.latest_split == ()


def test_sqlite_migrates_from_spec16_preserving_tasks_and_discovery(tmp_path: Path) -> None:
    db_path = tmp_path / "spec16.db"
    with sqlite3.connect(db_path) as conn:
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
                pause_after_spec INTEGER NOT NULL DEFAULT 0,
                pending_decision_json TEXT,
                depends_on_task_id TEXT,
                workflow_name TEXT NOT NULL DEFAULT 'sdd',
                model_preset TEXT,
                role_overrides_json TEXT,
                verification_evidence_json TEXT,
                source_issue_number INTEGER,
                source_issue_url TEXT
            );
            CREATE TABLE discovery_sessions (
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
                updated_at TEXT NOT NULL
            );
            INSERT INTO tasks (
                task_id, repo_path, title, status, current_stage, created_at, updated_at
            ) VALUES (
                'task-legacy1', '/repos/demo', 'Legacy task', 'COMPLETED', 'deliver',
                '2026-12-01T10:00:00+00:00', '2026-12-01T10:00:00+00:00'
            );
            INSERT INTO discovery_sessions (
                session_id, chat_id, repo_alias, repo_path, initial_idea, status,
                created_at, updated_at
            ) VALUES (
                'disc-legacy1', 42, 'demo', '/repos/demo', 'Existing session', 'ACTIVE',
                '2026-12-01T10:00:00+00:00', '2026-12-01T10:00:00+00:00'
            );
            """
        )

    store = SqliteTaskStore(db_path)
    store.initialize()
    store.initialize()  # idempotent

    task = store.get_task("task-legacy1")
    assert task is not None
    assert task.title == "Legacy task"

    session = store.get_discovery_session("disc-legacy1")
    assert session is not None
    assert session.backlog_item_id is None
    assert session.latest_split == ()

    with sqlite3.connect(db_path) as conn:
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table';").fetchall()
        }
        assert "backlog_items" in tables
        disc_cols = {
            row[1] for row in conn.execute("PRAGMA table_info(discovery_sessions);").fetchall()
        }
        assert {"backlog_item_id", "latest_split_json"}.issubset(disc_cols)


def test_backlog_store_crud_cascade_delete_and_source_key(tmp_path: Path) -> None:
    store: BacklogStorePort = SqliteTaskStore(tmp_path / "factory.db")
    assert isinstance(store, SqliteTaskStore)
    store.initialize()

    with pytest.raises(BacklogItemNotFoundError):
        store.get_backlog_item("bl-missing000")

    phase = store.create_backlog_item(
        "bl-phase00001",
        "demo",
        "/repos/demo",
        "Fase 4",
        kind=BacklogItemKind.PHASE,
        summary="Control center",
        details_md="Phase details",
        priority=BacklogPriority.P1,
        source_key="phase-fase-4",
    )
    assert isinstance(phase, BacklogItemRecord)
    assert phase.kind == BacklogItemKind.PHASE
    assert phase.status == BacklogItemStatus.OPEN

    child_1 = store.create_backlog_item(
        "bl-child00001",
        "demo",
        "/repos/demo",
        "Spec 1",
        parent_id=phase.item_id,
        kind=BacklogItemKind.FEATURE,
        priority=BacklogPriority.P0,
        position=0,
        source_key="spec-1",
    )
    child_2 = store.create_backlog_item(
        "bl-child00002",
        "demo",
        "/repos/demo",
        "Spec 2",
        parent_id=phase.item_id,
        kind=BacklogItemKind.FEATURE,
        priority=BacklogPriority.P2,
        position=1,
    )
    archived = store.create_backlog_item(
        "bl-arch000001",
        "demo",
        "/repos/demo",
        "Old item",
        status=BacklogItemStatus.ARCHIVED,
    )

    assert store.get_backlog_item(child_1.item_id) == child_1
    assert store.find_backlog_item_by_source_key("demo", "phase-fase-4") == phase
    assert store.find_backlog_item_by_source_key("other", "phase-fase-4") is None

    visible = store.list_backlog_items(repo_alias="demo")
    assert [i.item_id for i in visible] == [child_1.item_id, phase.item_id, child_2.item_id]

    all_items = store.list_backlog_items(repo_alias="demo", include_archived=True)
    assert archived.item_id in [i.item_id for i in all_items]

    children = store.list_backlog_items(parent_id=phase.item_id)
    assert [c.item_id for c in children] == [child_1.item_id, child_2.item_id]

    updated = store.update_backlog_item(
        child_2.item_id,
        title="Spec 2 Updated",
        priority=BacklogPriority.P1,
        status=BacklogItemStatus.IN_DISCOVERY,
        discovery_session_id="disc-abc",
    )
    assert updated.title == "Spec 2 Updated"
    assert updated.priority == BacklogPriority.P1
    assert updated.status == BacklogItemStatus.IN_DISCOVERY
    assert updated.discovery_session_id == "disc-abc"

    # Deleting parent phase cascades to both child features and returns deleted count = 3
    deleted_count = store.delete_backlog_item(phase.item_id)
    assert deleted_count == 3
    with pytest.raises(BacklogItemNotFoundError):
        store.get_backlog_item(child_1.item_id)
    with pytest.raises(BacklogItemNotFoundError):
        store.get_backlog_item(child_2.item_id)


def test_backlog_service_hierarchy_invariants(tmp_path: Path) -> None:
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()
    svc = BacklogService(store=store)

    with pytest.raises(ValueError, match="title"):
        svc.create_item(repo_alias="demo", repo_path=Path("/repos/demo"), title="   ")

    phase_a = svc.create_item(
        repo_alias="demo",
        repo_path=Path("/repos/demo"),
        title="Phase A",
        kind=BacklogItemKind.PHASE,
    )
    feature_a = svc.create_item(
        repo_alias="demo",
        repo_path=Path("/repos/demo"),
        title="Feature A1",
        parent_id=phase_a.item_id,
    )
    other_repo_phase = svc.create_item(
        repo_alias="other",
        repo_path=Path("/repos/other"),
        title="Phase Other",
        kind=BacklogItemKind.PHASE,
    )

    # Non-existent parent
    with pytest.raises(ValueError):
        svc.create_item(
            repo_alias="demo",
            repo_path=Path("/repos/demo"),
            title="Orphan",
            parent_id="bl-doesnotexist",
        )

    # Cross-repo parent
    with pytest.raises(ValueError):
        svc.create_item(
            repo_alias="demo",
            repo_path=Path("/repos/demo"),
            title="Cross repo",
            parent_id=other_repo_phase.item_id,
        )

    # Parent is not PHASE (cannot nest under FEATURE -> max 1 level)
    with pytest.raises(ValueError):
        svc.create_item(
            repo_alias="demo",
            repo_path=Path("/repos/demo"),
            title="Grandchild",
            parent_id=feature_a.item_id,
        )

    # Cannot create PHASE with parent_id
    with pytest.raises(ValueError):
        svc.create_item(
            repo_alias="demo",
            repo_path=Path("/repos/demo"),
            title="Subphase",
            kind=BacklogItemKind.PHASE,
            parent_id=phase_a.item_id,
        )

    # Cannot downgrade PHASE with children to FEATURE
    with pytest.raises(ValueError):
        svc.update_item(phase_a.item_id, kind=BacklogItemKind.FEATURE)


def test_backlog_service_launch_item_context_and_task_status_sync(tmp_path: Path) -> None:
    repo_path = tmp_path / "repo-demo"
    _init_git_repo(repo_path)
    cfg = _make_config(tmp_path)
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    events_path = tmp_path / "events.jsonl"
    notifier = JsonlFileNotifier(events_path)
    orchestrator = _make_orchestrator(store)
    svc = BacklogService(store=store, orchestrator=orchestrator, notifier=notifier)

    phase = svc.create_item(
        repo_alias="demo",
        repo_path=repo_path,
        title="Fase 4B",
        kind=BacklogItemKind.PHASE,
        summary="Backlog unificado",
        details_md="Restricción: mantener 1 nivel.",
    )
    spec1 = svc.create_item(
        repo_alias="demo",
        repo_path=repo_path,
        title="Spec 1: Store",
        parent_id=phase.item_id,
        summary="Persistencia SQLite",
        details_md="- Tabla backlog_items\n- Migración idempotente",
        position=0,
    )
    spec2 = svc.create_item(
        repo_alias="demo",
        repo_path=repo_path,
        title="Spec 2: API",
        parent_id=phase.item_id,
        summary="Endpoints REST",
        details_md="- GET /api/backlog",
        position=1,
    )

    # Reject launching PHASE directly
    with pytest.raises(ValueError):
        svc.launch_item(phase.item_id, config=cfg)

    launched_1, task_1 = svc.launch_item(
        spec1.item_id,
        config=cfg,
        workflow_name="sdd",
        model_preset="balanced",
        role_overrides={"spec_writer": RoleRoutingConfig(runner="opencode", model="smart")},
        pause_after_spec=True,
    )
    assert launched_1.status == BacklogItemStatus.QUEUED
    assert launched_1.task_id == task_1.task_id
    assert task_1.workflow_name == "sdd"
    assert task_1.model_preset == "balanced"
    assert task_1.pause_after_spec is True
    assert task_1.role_overrides_json is not None
    assert "Parent Phase: Fase 4B" in (task_1.context_brief or "")
    assert "Restricción: mantener 1 nivel." in (task_1.context_brief or "")
    assert "Persistencia SQLite" in (task_1.context_brief or "")
    assert "- Tabla backlog_items" in (task_1.context_brief or "")

    # Reject re-launching an already QUEUED item
    with pytest.raises(InvalidStateTransitionError):
        svc.launch_item(spec1.item_id, config=cfg)

    # Launch spec2 depending on task_1
    launched_2, task_2 = svc.launch_item(
        spec2.item_id,
        config=cfg,
        depends_on_task_id=task_1.task_id,
    )
    assert task_2.depends_on_task_id == task_1.task_id
    assert launched_2.status == BacklogItemStatus.QUEUED

    # Verify backlog_updated events emitted
    events = [json.loads(line) for line in events_path.read_text(encoding="utf-8").splitlines()]
    assert any(e["event_type"] == "backlog_updated" for e in events)

    # Task 1 COMPLETED -> Backlog item syncs to DONE
    store.transition_task(task_1.task_id, TaskStatus.RUNNING, current_stage="spec")
    store.transition_task(task_1.task_id, TaskStatus.COMPLETED, current_stage="deliver")
    synced_1 = svc.get_item(spec1.item_id)
    assert synced_1.status == BacklogItemStatus.DONE

    # Task 2 CANCELLED -> Backlog item syncs back to OPEN (ready to re-launch)
    store.transition_task(task_2.task_id, TaskStatus.CANCELLED, current_stage="spec")
    synced_2 = svc.get_item(spec2.item_id)
    assert synced_2.status == BacklogItemStatus.OPEN


def test_backlog_not_found_error_port_and_hexagonal_boundary() -> None:
    import ast

    from compass_factory.ports.backlog_store import (
        BacklogItemNotFoundError as PortBacklogItemNotFoundError,
    )

    assert issubclass(PortBacklogItemNotFoundError, LookupError)
    assert PortBacklogItemNotFoundError is BacklogItemNotFoundError

    backlog_src = (
        Path(__file__).resolve().parent.parent
        / "src"
        / "compass_factory"
        / "core"
        / "backlog.py"
    )
    tree = ast.parse(backlog_src.read_text(encoding="utf-8"))
    adapter_imports: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            if node.module.startswith("compass_factory.adapters"):
                adapter_imports.append(node.module)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("compass_factory.adapters"):
                    adapter_imports.append(alias.name)
    assert adapter_imports == []
