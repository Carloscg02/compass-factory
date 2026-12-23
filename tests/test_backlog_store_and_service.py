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


def test_import_from_markdown_updates_existing_items_safely_and_guards_active_states(
    tmp_path: Path,
) -> None:
    repo_path = tmp_path / "repo-refresh"
    _init_git_repo(repo_path)
    (repo_path / "docs" / "brain").mkdir(parents=True, exist_ok=True)
    backlog_md = repo_path / "docs" / "brain" / "backlog.md"

    backlog_md.write_text(
        """# Backlog — demo

## Phase: Fase Uno [P1] [OPEN]
<!-- key: phase-uno -->
Resumen fase uno.

### Spec Alpha [P2] [OPEN]
<!-- key: spec-alpha -->
Detalle inicial alpha.

## Standalone Features

### [P2] Spec Beta [OPEN]
<!-- key: spec-beta -->
Detalle inicial beta.

### [P1] Spec Gamma [OPEN]
<!-- key: spec-gamma -->
Detalle inicial gamma.

### [P1] Spec Delta [OPEN]
<!-- key: spec-delta -->
Detalle inicial delta.

### [P1] Spec Epsilon [OPEN]
<!-- key: spec-epsilon -->
Detalle inicial epsilon.
""",
        encoding="utf-8",
    )

    cfg = _make_config(tmp_path)
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    orchestrator = _make_orchestrator(store)
    svc = BacklogService(store=store, orchestrator=orchestrator)

    first = svc.import_from_markdown("demo", repo_path)
    assert first.created == 6
    assert first.updated == 0
    assert first.skipped_existing == 0

    by_key = {item.source_key: item for item in svc.list_items(repo_alias="demo")}
    phase_id = by_key["phase-uno"].item_id
    alpha_id = by_key["spec-alpha"].item_id
    beta_id = by_key["spec-beta"].item_id
    gamma_id = by_key["spec-gamma"].item_id
    delta_id = by_key["spec-delta"].item_id
    epsilon_id = by_key["spec-epsilon"].item_id

    # Link historical COMPLETED task to alpha
    t_alpha = store.create_task("task-alpha-done", str(repo_path), "Spec Alpha")
    store.transition_task(t_alpha.task_id, TaskStatus.RUNNING, current_stage="build")
    store.transition_task(t_alpha.task_id, TaskStatus.COMPLETED, current_stage="risk_gate")
    store.update_backlog_item(alpha_id, task_id=t_alpha.task_id, status=BacklogItemStatus.OPEN)

    # Link active QUEUED, RUNNING, AWAITING_APPROVAL tasks to gamma & delta
    t_gamma = store.create_task("task-gamma-run", str(repo_path), "Spec Gamma")
    store.transition_task(t_gamma.task_id, TaskStatus.RUNNING, current_stage="build")
    store.update_backlog_item(gamma_id, task_id=t_gamma.task_id, status=BacklogItemStatus.QUEUED)

    t_delta = store.create_task("task-delta-wait", str(repo_path), "Spec Delta")
    store.transition_task(t_delta.task_id, TaskStatus.RUNNING, current_stage="risk_gate")
    store.transition_task(t_delta.task_id, TaskStatus.AWAITING_APPROVAL, current_stage="risk_gate")
    store.update_backlog_item(delta_id, task_id=t_delta.task_id, status=BacklogItemStatus.QUEUED)

    # Link active IN_DISCOVERY session to epsilon
    store.create_discovery_session(
        session_id="disc-eps-1",
        chat_id=10,
        repo_alias="demo",
        repo_path=str(repo_path),
        initial_idea="Spec Epsilon",
        backlog_item_id=epsilon_id,
    )
    store.update_backlog_item(
        epsilon_id,
        discovery_session_id="disc-eps-1",
        status=BacklogItemStatus.IN_DISCOVERY,
    )

    # Update markdown:
    # - alpha: title/details/priority/status -> DONE, moved out to standalone (parent_id=None)
    # - beta: title/details/priority updated and moved under phase-uno (parent_id=phase_id)
    # - gamma/delta/epsilon: marked [DONE] in markdown, but active state protects status!
    backlog_md.write_text(
        """# Backlog — demo

## Phase: Fase Uno [P1] [OPEN]
<!-- key: phase-uno -->
Resumen fase uno.

### [P0] Spec Beta Renombrado [OPEN]
<!-- key: spec-beta -->
Detalle beta actualizado bajo fase uno.

## Standalone Features

### [P0] Spec Alpha Entregado [DONE]
<!-- key: spec-alpha -->
Detalle alpha entregado.

### [P1] Spec Gamma Activo [DONE]
<!-- key: spec-gamma -->
Detalle inicial gamma.

### [P1] Spec Delta Awaiting [DONE]
<!-- key: spec-delta -->
Detalle inicial delta.

### [P1] Spec Epsilon Discovery [DONE]
<!-- key: spec-epsilon -->
Detalle inicial epsilon.
""",
        encoding="utf-8",
    )

    second = svc.import_from_markdown("demo", repo_path)
    assert second.created == 0
    assert second.updated == 5
    assert second.skipped_existing == 1

    all_after = svc.list_items(repo_alias="demo", include_archived=True)
    assert len(all_after) == 6  # zero duplicate rows
    after_by_key = {item.source_key: item for item in all_after}

    alpha_after = after_by_key["spec-alpha"]
    assert alpha_after.item_id == alpha_id
    assert alpha_after.task_id == t_alpha.task_id
    assert alpha_after.title == "Spec Alpha Entregado"
    assert alpha_after.details_md == "Detalle alpha entregado."
    assert alpha_after.priority == BacklogPriority.P0
    assert alpha_after.parent_id is None
    assert alpha_after.status == BacklogItemStatus.DONE

    beta_after = after_by_key["spec-beta"]
    assert beta_after.item_id == beta_id
    assert beta_after.title == "Spec Beta Renombrado"
    assert beta_after.details_md == "Detalle beta actualizado bajo fase uno."
    assert beta_after.priority == BacklogPriority.P0
    assert beta_after.parent_id == phase_id

    gamma_after = after_by_key["spec-gamma"]
    assert gamma_after.item_id == gamma_id
    assert gamma_after.task_id == t_gamma.task_id
    assert gamma_after.title == "Spec Gamma Activo"
    assert gamma_after.status == BacklogItemStatus.QUEUED  # status protected (RUNNING task)

    delta_after = after_by_key["spec-delta"]
    assert delta_after.item_id == delta_id
    assert delta_after.task_id == t_delta.task_id
    assert delta_after.status == BacklogItemStatus.QUEUED  # status protected (AWAITING_APPROVAL)

    epsilon_after = after_by_key["spec-epsilon"]
    assert epsilon_after.item_id == epsilon_id
    assert epsilon_after.discovery_session_id == "disc-eps-1"
    # status protected (ACTIVE discovery)
    assert epsilon_after.status == BacklogItemStatus.IN_DISCOVERY

    # Re-importing unchanged markdown is strictly idempotent
    third = svc.import_from_markdown("demo", repo_path)
    assert third.created == 0
    assert third.updated == 0
    assert third.skipped_existing == 6


def test_import_from_markdown_rejects_cross_repo_alias_collision(tmp_path: Path) -> None:
    repo_a = tmp_path / "dir_a" / "shared"
    repo_b = tmp_path / "dir_b" / "shared"
    _init_git_repo(repo_a)
    _init_git_repo(repo_b)
    (repo_a / "docs" / "brain").mkdir(parents=True, exist_ok=True)
    (repo_b / "docs" / "brain").mkdir(parents=True, exist_ok=True)

    (repo_a / "docs" / "brain" / "backlog.md").write_text(
        """# Backlog — shared

## Standalone Features

### [P0] Repo A Spec [OPEN]
<!-- key: shared-spec -->
Original Repo A details.
""",
        encoding="utf-8",
    )
    (repo_b / "docs" / "brain" / "backlog.md").write_text(
        """# Backlog — shared

## Standalone Features

### [P2] Repo B Hijack [DONE]
<!-- key: shared-spec -->
Overwritten from Repo B.
""",
        encoding="utf-8",
    )

    cfg = _make_config(tmp_path)
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    svc = BacklogService(store=store)

    first = svc.import_from_markdown("shared", repo_a)
    assert first.created == 1

    with pytest.raises(ValueError, match="conflict|repository|repo_path"):
        svc.import_from_markdown("shared", repo_b)

    preserved = svc.list_items(repo_alias="shared", include_archived=True)
    assert len(preserved) == 1
    assert preserved[0].title == "Repo A Spec"
    assert preserved[0].status == BacklogItemStatus.OPEN
    assert preserved[0].details_md == "Original Repo A details."
    assert Path(preserved[0].repo_path).resolve() == repo_a.resolve()


def test_import_from_markdown_protects_concurrent_launch_and_discovery_atomically(
    tmp_path: Path,
) -> None:
    repo_path = tmp_path / "repo-race"
    _init_git_repo(repo_path)
    (repo_path / "docs" / "brain").mkdir(parents=True, exist_ok=True)
    backlog_md = repo_path / "docs" / "brain" / "backlog.md"
    backlog_md.write_text(
        """# Backlog — demo

## Standalone Features

### [P1] Concurrent Launch Item [OPEN]
<!-- key: concurrent-launch -->
Details for launch race.

### [P1] Concurrent Discovery Item [OPEN]
<!-- key: concurrent-discovery -->
Details for discovery race.
""",
        encoding="utf-8",
    )

    cfg = _make_config(tmp_path)
    real_store = SqliteTaskStore(cfg.db_path)
    real_store.initialize()
    orchestrator = _make_orchestrator(real_store)
    direct_svc = BacklogService(store=real_store, orchestrator=orchestrator)
    direct_svc.import_from_markdown("demo", repo_path)

    # Mark both [DONE] in markdown while concurrent launch/discovery happens before write
    backlog_md.write_text(
        """# Backlog — demo

## Standalone Features

### [P1] Concurrent Launch Item [DONE]
<!-- key: concurrent-launch -->
Details for launch race.

### [P1] Concurrent Discovery Item [DONE]
<!-- key: concurrent-discovery -->
Details for discovery race.
""",
        encoding="utf-8",
    )

    class _RacingBacklogStore:
        def __init__(self) -> None:
            self._launch_injected = False
            self._disc_injected = False

        def find_backlog_item_by_source_key(
            self,
            repo_alias: str,
            source_key: str,
        ) -> object:
            found = real_store.find_backlog_item_by_source_key(repo_alias, source_key)
            if (
                found is not None
                and source_key == "concurrent-launch"
                and not self._launch_injected
            ):
                self._launch_injected = True
                # Simulate concurrent launch_item after import read `found` as OPEN
                direct_svc.launch_item(found.item_id, config=cfg)
            elif (
                found is not None
                and source_key == "concurrent-discovery"
                and not self._disc_injected
            ):
                self._disc_injected = True
                # Simulate concurrent start_discovery_from_item after import read `found` as OPEN
                real_store.create_discovery_session(
                    session_id="disc-race-1",
                    chat_id=99,
                    repo_alias="demo",
                    repo_path=str(repo_path),
                    initial_idea="Concurrent discovery",
                    backlog_item_id=found.item_id,
                )
                real_store.update_backlog_item(
                    found.item_id,
                    status=BacklogItemStatus.IN_DISCOVERY,
                    discovery_session_id="disc-race-1",
                )
            return found

        def __getattr__(self, name: str) -> object:
            return getattr(real_store, name)

    racing_svc = BacklogService(
        store=_RacingBacklogStore(),  # type: ignore[arg-type]
        orchestrator=orchestrator,
    )
    report = racing_svc.import_from_markdown("demo", repo_path)
    assert report.updated == 0
    assert report.skipped_existing == 2

    items = {i.source_key: i for i in direct_svc.list_items(repo_alias="demo")}
    launch_item = items["concurrent-launch"]
    assert launch_item.status == BacklogItemStatus.QUEUED
    assert launch_item.task_id is not None
    linked_task = real_store.get_task(launch_item.task_id)
    assert linked_task is not None
    assert linked_task.status == TaskStatus.QUEUED

    disc_item = items["concurrent-discovery"]
    assert disc_item.status == BacklogItemStatus.IN_DISCOVERY
    assert disc_item.discovery_session_id == "disc-race-1"


def test_import_from_markdown_does_not_oscillate_completed_task_item_with_open_markdown(
    tmp_path: Path,
) -> None:
    repo_path = tmp_path / "repo-osc"
    _init_git_repo(repo_path)
    (repo_path / "docs" / "brain").mkdir(parents=True, exist_ok=True)
    backlog_md = repo_path / "docs" / "brain" / "backlog.md"
    backlog_md.write_text(
        """# Backlog — demo

## Standalone Features

### [P1] Completed Task Item [OPEN]
<!-- key: completed-task-item -->
Details stay same.
""",
        encoding="utf-8",
    )

    cfg = _make_config(tmp_path)
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    svc = BacklogService(store=store)
    svc.import_from_markdown("demo", repo_path)
    item = svc.list_items(repo_alias="demo")[0]

    t = store.create_task("task-done-osc", str(repo_path), "Completed Task Item")
    store.transition_task(t.task_id, TaskStatus.RUNNING, current_stage="verify")
    store.transition_task(t.task_id, TaskStatus.COMPLETED, current_stage="risk_gate")
    store.update_backlog_item(item.item_id, task_id=t.task_id, status=BacklogItemStatus.DONE)

    for _ in range(2):
        report = svc.import_from_markdown("demo", repo_path)
        assert report.updated == 0
        assert report.skipped_existing == 1
        current = svc.list_items(repo_alias="demo")[0]
        assert current.status == BacklogItemStatus.DONE


def test_import_from_markdown_migrates_alias_for_same_repo_without_duplicating(
    tmp_path: Path,
) -> None:
    repo_path = tmp_path / "compass-factory"
    _init_git_repo(repo_path)
    (repo_path / "docs" / "brain").mkdir(parents=True, exist_ok=True)
    backlog_md = repo_path / "docs" / "brain" / "backlog.md"
    backlog_md.write_text(
        """# Backlog — compass-factory

## Phase: Bloque Historico [P1] [OPEN]
<!-- key: phase-bloque-hist -->
Resumen fase.

### Spec Historica [P1] [OPEN]
<!-- key: spec-historica -->
Detalle v1.

## Standalone Features

### [P2] Spec Pendiente Sync [OPEN]
<!-- key: spec-pendiente-sync -->
Detalle sync.
""",
        encoding="utf-8",
    )

    cfg = _make_config(tmp_path)
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    svc = BacklogService(store=store)

    # Historical import under directory basename alias
    first = svc.import_from_markdown("compass-factory", repo_path)
    assert first.created == 3
    hist_by_key = {
        i.source_key: i for i in store.list_backlog_items(repo_alias="compass-factory")
    }
    phase_id = hist_by_key["phase-bloque-hist"].item_id
    spec_id = hist_by_key["spec-historica"].item_id
    sync_id = hist_by_key["spec-pendiente-sync"].item_id

    t_hist = store.create_task("task-hist-99", str(repo_path), "Spec Historica")
    store.transition_task(t_hist.task_id, TaskStatus.RUNNING, current_stage="build")
    store.transition_task(t_hist.task_id, TaskStatus.COMPLETED, current_stage="risk_gate")
    store.update_backlog_item(spec_id, task_id=t_hist.task_id, status=BacklogItemStatus.DONE)

    # Also simulate QUEUED item linked to a COMPLETED task before sync_task_status ran
    t_unsynced = store.create_task("task-unsynced-1", str(repo_path), "Spec Pendiente Sync")
    store.transition_task(t_unsynced.task_id, TaskStatus.RUNNING, current_stage="verify")
    store.transition_task(t_unsynced.task_id, TaskStatus.COMPLETED, current_stage="risk_gate")
    store.update_backlog_item(
        sync_id,
        task_id=t_unsynced.task_id,
        status=BacklogItemStatus.QUEUED,
    )

    # Re-import same repo_path under new configured alias 'kband' + add a new child under phase
    backlog_md.write_text(
        """# Backlog — kband

## Phase: Bloque Historico [P1] [OPEN]
<!-- key: phase-bloque-hist -->
Resumen fase.

### Spec Historica Entregada [P0] [DONE]
<!-- key: spec-historica -->
Detalle v2.

### Spec Nueva Hija [P2] [OPEN]
<!-- key: spec-nueva-hija -->
Nueva hija.

## Standalone Features

### [P2] Spec Pendiente Sync [OPEN]
<!-- key: spec-pendiente-sync -->
Detalle sync.
""",
        encoding="utf-8",
    )

    second = svc.import_from_markdown("kband", repo_path)
    assert second.created == 1
    assert second.updated == 3
    assert second.skipped_existing == 0

    all_rows = store.list_backlog_items(include_archived=True)
    assert len(all_rows) == 4  # zero duplicate rows across aliases
    assert store.list_backlog_items(repo_alias="compass-factory", include_archived=True) == []

    by_key = {i.source_key: i for i in all_rows}
    assert by_key["phase-bloque-hist"].item_id == phase_id
    assert by_key["phase-bloque-hist"].repo_alias == "kband"

    assert by_key["spec-historica"].item_id == spec_id
    assert by_key["spec-historica"].task_id == t_hist.task_id
    assert by_key["spec-historica"].repo_alias == "kband"
    assert by_key["spec-historica"].title == "Spec Historica Entregada"
    assert by_key["spec-historica"].priority == BacklogPriority.P0
    assert by_key["spec-historica"].parent_id == phase_id

    assert by_key["spec-nueva-hija"].parent_id == phase_id
    assert by_key["spec-nueva-hija"].repo_alias == "kband"

    # QUEUED item with COMPLETED task must not be downgraded back to OPEN by stale markdown
    assert by_key["spec-pendiente-sync"].item_id == sync_id
    assert by_key["spec-pendiente-sync"].status == BacklogItemStatus.QUEUED


def test_import_from_markdown_protects_confirmed_discovery_active_task_and_allows_done(
    tmp_path: Path,
) -> None:
    from compass_factory.core.discovery import DiscoveryService

    repo_path = tmp_path / "repo-disc-confirm"
    _init_git_repo(repo_path)
    (repo_path / "docs" / "brain").mkdir(parents=True, exist_ok=True)
    backlog_md = repo_path / "docs" / "brain" / "backlog.md"
    backlog_md.write_text(
        """# Backlog — demo

## Standalone Features

### [P1] Discovery Confirmed Item [OPEN]
<!-- key: discovery-confirmed-item -->
Initial discovery details.
""",
        encoding="utf-8",
    )

    cfg = FactoryConfig(
        db_path=tmp_path / "factory.db",
        worktree_base_dir=tmp_path / "worktrees",
        brain_path=None,
        commands=VerificationCommands(test_cmd="true", lint_cmd="true", e2e_cmd="N/A"),
        roles={
            "spec_writer": RoleRoutingConfig(runner="agy", model="fast"),
            "builder": RoleRoutingConfig(runner="agy", model="fast"),
            "auditor": RoleRoutingConfig(runner="agy", model="fast"),
            "discovery": RoleRoutingConfig(runner="agy", model="fast"),
        },
        stages=DEFAULT_PIPELINE_STAGES,
        timeouts=TimeoutConfig(agent_timeout_sec=30, command_timeout_sec=30),
        risk_policy=RiskPolicyConfig(auto_merge_low_risk=True, max_diff_lines=400),
    )

    class _DiscoveryStubRunner:
        name = "agy"

        def run(self, request: RunRequest) -> RunResult:
            _ = request
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output=(
                    "Ready.\n"
                    "---DISCOVERY_BRIEF---\n"
                    "Title: Discovery Confirmed Item\n"
                    "Agreed brief.\n"
                    "---END_DISCOVERY_BRIEF---"
                ),
            )

    class _DiscoveryStubWorktree:
        def capture_snapshot(self, path: Path) -> None:
            _ = path
            return None

        def restore_snapshot(self, path: Path, snap: object) -> tuple[str, ...]:
            _ = path, snap
            return ()

    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    registry = RunnerRegistry()
    registry.register("agy", _DiscoveryStubRunner())
    orchestrator = SddPipelineOrchestrator(
        store=store,
        worktree_manager=_DiscoveryStubWorktree(),  # type: ignore[arg-type]
        runner_registry=registry,
        checker=SubprocessChecker(),
        workflow_loader=FileWorkflowLoader(),
    )
    discovery = DiscoveryService(
        store=store,
        orchestrator=orchestrator,
        runner_registry=registry,
    )
    svc = BacklogService(
        store=store,
        orchestrator=orchestrator,
        discovery_service=discovery,
    )

    svc.import_from_markdown("demo", repo_path)
    item = svc.list_items(repo_alias="demo")[0]

    in_disc_item, session, _ = svc.start_discovery_from_item(item.item_id, config=cfg)
    assert in_disc_item.status == BacklogItemStatus.IN_DISCOVERY
    assert in_disc_item.task_id is None

    confirmed_session, created_task = discovery.confirm_session(
        session_id=session.session_id,
        config=cfg,
    )
    assert confirmed_session.status == DiscoveryStatus.CONFIRMED
    assert confirmed_session.created_task_id == created_task.task_id
    assert (created_task.context_brief or "").count("Initial discovery details.") == 1
    assert created_task.status == TaskStatus.QUEUED

    # Stale [OPEN] markdown must NOT downgrade QUEUED while confirmed task is QUEUED
    report_open = svc.import_from_markdown("demo", repo_path)
    assert report_open.updated == 0
    assert report_open.skipped_existing == 1
    after_open = svc.get_item(item.item_id)
    assert after_open.status == BacklogItemStatus.QUEUED

    # Even if markdown says [DONE] while task is RUNNING, active task protects status
    store.transition_task(created_task.task_id, TaskStatus.RUNNING, current_stage="build")
    backlog_md.write_text(
        backlog_md.read_text(encoding="utf-8").replace("[OPEN]", "[DONE]"),
        encoding="utf-8",
    )
    report_done_while_running = svc.import_from_markdown("demo", repo_path)
    assert report_done_while_running.updated == 0
    assert svc.get_item(item.item_id).status == BacklogItemStatus.QUEUED

    # Once task completes, stale [OPEN] still cannot downgrade, while [DONE] promotes to DONE
    store.transition_task(created_task.task_id, TaskStatus.COMPLETED, current_stage="risk_gate")
    backlog_md.write_text(
        backlog_md.read_text(encoding="utf-8").replace("[DONE]", "[OPEN]"),
        encoding="utf-8",
    )
    assert svc.import_from_markdown("demo", repo_path).updated == 0
    assert svc.get_item(item.item_id).status == BacklogItemStatus.DONE

    backlog_md.write_text(
        backlog_md.read_text(encoding="utf-8").replace("[OPEN]", "[DONE]"),
        encoding="utf-8",
    )
    report_done = svc.import_from_markdown("demo", repo_path)
    assert report_done.updated == 0
    assert svc.get_item(item.item_id).status == BacklogItemStatus.DONE


def test_import_from_markdown_updates_unbacked_queued_and_in_discovery_statuses(
    tmp_path: Path,
) -> None:
    repo_path = tmp_path / "repo-unbacked"
    _init_git_repo(repo_path)
    (repo_path / "docs" / "brain").mkdir(parents=True, exist_ok=True)
    backlog_md = repo_path / "docs" / "brain" / "backlog.md"
    backlog_md.write_text(
        """# Backlog — demo

## Standalone Features

### [P1] Queued Without Task [QUEUED]
<!-- key: queued-no-task -->
Imported as QUEUED without a linked task.

### [P1] Queued With Missing Task [OPEN]
<!-- key: queued-missing-task -->
Will point to a nonexistent task row.

### [P1] Discovery Without Session [IN_DISCOVERY]
<!-- key: disc-no-session -->
Imported as IN_DISCOVERY without a linked session.

### [P1] Discovery With Missing Session [OPEN]
<!-- key: disc-missing-session -->
Will point to a nonexistent discovery session row.
""",
        encoding="utf-8",
    )

    cfg = _make_config(tmp_path)
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    svc = BacklogService(store=store)

    first = svc.import_from_markdown("demo", repo_path)
    assert first.created == 4
    by_key = {item.source_key: item for item in svc.list_items(repo_alias="demo")}

    store.update_backlog_item(
        by_key["queued-missing-task"].item_id,
        status=BacklogItemStatus.QUEUED,
        task_id="task-nonexistent-999",
    )
    store.update_backlog_item(
        by_key["disc-missing-session"].item_id,
        status=BacklogItemStatus.IN_DISCOVERY,
        discovery_session_id="disc-nonexistent-999",
    )

    # None of these items have an actual active task or active discovery session;
    # markdown status updates must succeed and preserve item_id/historical links.
    backlog_md.write_text(
        """# Backlog — demo

## Standalone Features

### [P1] Queued Without Task [DONE]
<!-- key: queued-no-task -->
Imported as QUEUED without a linked task.

### [P1] Queued With Missing Task [OPEN]
<!-- key: queued-missing-task -->
Will point to a nonexistent task row.

### [P1] Discovery Without Session [DONE]
<!-- key: disc-no-session -->
Imported as IN_DISCOVERY without a linked session.

### [P1] Discovery With Missing Session [OPEN]
<!-- key: disc-missing-session -->
Will point to a nonexistent discovery session row.
""",
        encoding="utf-8",
    )

    second = svc.import_from_markdown("demo", repo_path)
    assert second.created == 0
    assert second.updated == 4
    assert second.skipped_existing == 0

    after = {item.source_key: item for item in svc.list_items(repo_alias="demo")}
    assert after["queued-no-task"].item_id == by_key["queued-no-task"].item_id
    assert after["queued-no-task"].status == BacklogItemStatus.DONE

    assert after["queued-missing-task"].item_id == by_key["queued-missing-task"].item_id
    assert after["queued-missing-task"].task_id == "task-nonexistent-999"
    assert after["queued-missing-task"].status == BacklogItemStatus.OPEN

    assert after["disc-no-session"].item_id == by_key["disc-no-session"].item_id
    assert after["disc-no-session"].status == BacklogItemStatus.DONE

    assert after["disc-missing-session"].item_id == by_key["disc-missing-session"].item_id
    assert after["disc-missing-session"].discovery_session_id == "disc-nonexistent-999"
    assert after["disc-missing-session"].status == BacklogItemStatus.OPEN


def test_import_from_markdown_consolidates_remaining_same_repo_alias_items_for_export(
    tmp_path: Path,
) -> None:
    repo_path = tmp_path / "compass-factory"
    _init_git_repo(repo_path)
    (repo_path / "docs" / "brain").mkdir(parents=True, exist_ok=True)
    backlog_md = repo_path / "docs" / "brain" / "backlog.md"
    backlog_md.write_text(
        """# Backlog — compass-factory

## Phase: Fase Consolidacion [P1] [OPEN]
<!-- key: phase-consolidacion -->
Resumen fase.

### Spec En Markdown [P1] [OPEN]
<!-- key: spec-en-markdown -->
Detalle markdown.
""",
        encoding="utf-8",
    )

    cfg = _make_config(tmp_path)
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    svc = BacklogService(store=store)

    svc.import_from_markdown("compass-factory", repo_path)
    phase = store.find_backlog_item_by_source_key("compass-factory", "phase-consolidacion")
    assert phase is not None

    # Create a UI-only child under the old alias (not present in backlog.md)
    ui_child = svc.create_item(
        repo_alias="compass-factory",
        repo_path=repo_path,
        title="Item Creado En UI",
        parent_id=phase.item_id,
    )

    # Re-import under new configured alias 'kband': must consolidate all same-repo items
    report = svc.import_from_markdown("kband", repo_path)
    assert report.created == 0
    assert report.updated == 2
    assert report.skipped_existing == 0
    assert report.created + report.updated + report.skipped_existing == report.scanned

    assert store.list_backlog_items(repo_alias="compass-factory", include_archived=True) == []
    kband_items = svc.list_items(repo_alias="kband", include_archived=True)
    assert len(kband_items) == 3
    migrated_ui = next(item for item in kband_items if item.item_id == ui_child.item_id)
    assert migrated_ui.repo_alias == "kband"
    assert migrated_ui.parent_id == phase.item_id

    # Hierarchy updates and export_to_markdown must now work cleanly under 'kband'
    updated_ui = svc.update_item(ui_child.item_id, title="Item UI Editado")
    assert updated_ui.title == "Item UI Editado"
    exported = svc.export_to_markdown("kband", repo_path)
    assert "Item UI Editado" in exported.read_text(encoding="utf-8")


def test_confirm_links_feature_and_repeats_same_task(tmp_path: Path) -> None:
    from compass_factory.core.discovery import DiscoveryService

    cfg = _make_config(tmp_path)
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    orch = _make_orchestrator(store)
    discovery = DiscoveryService(store=store, orchestrator=orch, runner_registry=RunnerRegistry())
    svc = BacklogService(store=store, orchestrator=orch, discovery_service=discovery)
    item = svc.create_item(repo_alias="demo", repo_path=tmp_path, title="Child", source_key="child")
    store.create_discovery_session(
        "discarded", 1, "demo", str(tmp_path), "Old idea", backlog_item_id=item.item_id
    )
    store.complete_discovery_session("discarded", DiscoveryStatus.DISCARDED)
    session = store.create_discovery_session(
        "disc-test", 1, "demo", str(tmp_path), "Idea", backlog_item_id=item.item_id
    )
    store.update_backlog_item(item.item_id, discovery_session_id=session.session_id)
    confirmed, task = discovery.confirm_session(session_id=session.session_id, config=cfg)
    assert svc.get_item(item.item_id).task_id == task.task_id
    assert task.title == "Child"
    assert item.item_id in (task.context_brief or "")
    repeated, same = discovery.confirm_session(session_id=session.session_id, config=cfg)
    assert repeated.created_task_id == confirmed.created_task_id == same.task_id == task.task_id


def test_confirm_rolls_back_task_when_backlink_write_fails(tmp_path: Path) -> None:
    from compass_factory.core.discovery import DiscoveryService

    cfg = _make_config(tmp_path)
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    orch = _make_orchestrator(store)
    discovery = DiscoveryService(store=store, orchestrator=orch, runner_registry=RunnerRegistry())
    svc = BacklogService(store=store, orchestrator=orch)
    item = svc.create_item(repo_alias="demo", repo_path=tmp_path, title="Child")
    session = store.create_discovery_session(
        "disc-test", 1, "demo", str(tmp_path), "Idea", backlog_item_id=item.item_id
    )
    store.update_backlog_item(item.item_id, discovery_session_id=session.session_id)
    with sqlite3.connect(cfg.db_path) as conn:
        conn.execute(
            "CREATE TRIGGER fail_link BEFORE UPDATE OF task_id ON backlog_items "
            "BEGIN SELECT RAISE(ABORT, 'link failed'); END"
        )
    with pytest.raises(sqlite3.IntegrityError, match="link failed"):
        discovery.confirm_session(session_id=session.session_id, config=cfg)
    assert store.list_tasks() == []
    assert store.get_discovery_session(session.session_id).status == DiscoveryStatus.ACTIVE
    assert store.get_backlog_item(item.item_id).task_id is None


def test_confirm_and_direct_launch_cannot_duplicate(tmp_path: Path) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from compass_factory.core.discovery import DiscoveryService

    cfg = _make_config(tmp_path)
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    orch = _make_orchestrator(store)
    discovery = DiscoveryService(store=store, orchestrator=orch, runner_registry=RunnerRegistry())
    svc = BacklogService(store=store, orchestrator=orch)
    item = svc.create_item(repo_alias="demo", repo_path=tmp_path, title="Child")
    session = store.create_discovery_session(
        "disc-test", 1, "demo", str(tmp_path), "Idea", backlog_item_id=item.item_id
    )
    store.update_backlog_item(item.item_id, discovery_session_id=session.session_id)
    barrier = Barrier(2)

    def launch() -> None:
        barrier.wait()
        try:
            svc.launch_item(item.item_id, config=cfg)
        except InvalidStateTransitionError:
            pass

    def confirm() -> None:
        barrier.wait()
        discovery.confirm_session(session_id=session.session_id, config=cfg)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(launch), pool.submit(confirm)]
        for future in futures:
            future.result()
    tasks = store.list_tasks()
    assert len(tasks) == 1
    assert store.get_backlog_item(item.item_id).task_id == tasks[0].task_id
    assert store.get_discovery_session(session.session_id).created_task_id == tasks[0].task_id


def test_historical_confirmed_session_without_item_task_blocks_launch(tmp_path: Path) -> None:
    cfg = _make_config(tmp_path)
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    orch = _make_orchestrator(store)
    svc = BacklogService(store=store, orchestrator=orch)
    item = svc.create_item(repo_alias="demo", repo_path=tmp_path, title="Child")
    session = store.create_discovery_session(
        "disc-test", 1, "demo", str(tmp_path), "Idea", backlog_item_id=item.item_id
    )
    task = orch.enqueue_task(repo_path=tmp_path, title="Child", config=cfg)
    store.complete_discovery_session(
        session.session_id, DiscoveryStatus.CONFIRMED, created_task_id=task.task_id
    )
    with pytest.raises(InvalidStateTransitionError):
        svc.launch_item(item.item_id, config=cfg)
    assert len(store.list_tasks()) == 1


def test_failed_discovery_task_survives_import_and_retries_same_id(tmp_path: Path) -> None:
    from compass_factory.core.discovery import DiscoveryService

    cfg = _make_config(tmp_path)
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    orch = _make_orchestrator(store)
    discovery = DiscoveryService(store=store, orchestrator=orch, runner_registry=RunnerRegistry())
    svc = BacklogService(store=store, orchestrator=orch)
    item = svc.create_item(repo_alias="demo", repo_path=tmp_path, title="Child", source_key="child")
    session = store.create_discovery_session(
        "disc-test", 1, "demo", str(tmp_path), "Idea", backlog_item_id=item.item_id
    )
    store.update_backlog_item(item.item_id, discovery_session_id=session.session_id)
    _, task = discovery.confirm_session(session_id=session.session_id, config=cfg)
    store.transition_task(task.task_id, TaskStatus.RUNNING, current_stage="spec")
    store.transition_task(task.task_id, TaskStatus.FAILED, error="recoverable")
    backlog_file = tmp_path / "docs" / "brain" / "backlog.md"
    backlog_file.parent.mkdir(parents=True)
    backlog_file.write_text(
        "# Backlog — demo\n\n## Standalone Features\n\n"
        "### [P1] Child [OPEN]\n<!-- key: child -->\n",
        encoding="utf-8",
    )
    svc.import_from_markdown("demo", tmp_path)
    svc.import_from_markdown("demo", tmp_path)
    linked = svc.get_item(item.item_id)
    assert linked.task_id == task.task_id
    assert linked.status == BacklogItemStatus.QUEUED
    retried = orch.retry_task(task.task_id, config=cfg)
    assert retried.task_id == task.task_id
    assert retried.status == TaskStatus.QUEUED
    assert len(store.list_tasks()) == 1


def test_confirm_child_preserves_phase_context_options_and_free_session(tmp_path: Path) -> None:
    from compass_factory.core.discovery import DiscoveryService

    cfg = _make_config(tmp_path)
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    orch = _make_orchestrator(store)
    discovery = DiscoveryService(store=store, orchestrator=orch, runner_registry=RunnerRegistry())
    svc = BacklogService(store=store, orchestrator=orch, discovery_service=discovery)

    phase = svc.create_item(
        repo_alias="demo",
        repo_path=tmp_path,
        title="Bloque 3 · Autonomía verificable",
        kind=BacklogItemKind.PHASE,
        details_md="Contexto de fase padre.",
    )
    child = svc.create_item(
        repo_alias="demo",
        repo_path=tmp_path,
        title="Vincular ficha y tarea",
        parent_id=phase.item_id,
        source_key="vinculo-discovery-tarea-backlog",
        details_md="Detalle base de la ficha.",
    )
    session = store.create_discovery_session(
        "disc-child", 1, "demo", str(tmp_path), "Idea inicial", backlog_item_id=child.item_id
    )
    store.append_discovery_turn(
        session.session_id,
        "user",
        "Añadir comprobación idempotente.",
        latest_brief="Brief confirmado con invariantes.",
    )
    store.update_backlog_item(
        child.item_id,
        status=BacklogItemStatus.IN_DISCOVERY,
        discovery_session_id=session.session_id,
    )

    confirmed, task = discovery.confirm_session(
        session_id=session.session_id,
        config=cfg,
        pause_after_spec=True,
        workflow_name="sdd",
        model_preset="balanced",
        role_overrides={"builder": RoleRoutingConfig(runner="agy", model="pro")},
    )
    brief = task.context_brief or ""
    assert task.title == child.title
    assert Path(task.repo_path).resolve() == tmp_path.resolve()
    assert child.item_id in brief
    assert "vinculo-discovery-tarea-backlog" in brief
    assert "Bloque 3 · Autonomía verificable" in brief
    assert "Contexto de fase padre." in brief
    assert "Brief confirmado con invariantes." in brief
    assert task.pause_after_spec is True
    assert task.workflow_name == "sdd"
    assert task.model_preset == "balanced"
    assert task.role_overrides_json is not None and "pro" in task.role_overrides_json
    assert confirmed.created_task_id == task.task_id
    assert svc.get_item(child.item_id).task_id == task.task_id
    assert store.find_backlog_item_for_task(task) == child.item_id

    # Free session without backlog origin continues to confirm cleanly.
    free = store.create_discovery_session("disc-free", 2, "demo", str(tmp_path), "Idea libre")
    free_confirmed, free_task = discovery.confirm_session(session_id=free.session_id, config=cfg)
    assert free_confirmed.created_task_id == free_task.task_id
    assert store.find_backlog_item_for_task(free_task) is None


def test_phase_discovery_cannot_be_confirmed_or_launched(tmp_path: Path) -> None:
    from compass_factory.core.discovery import DiscoveryService

    cfg = _make_config(tmp_path)
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    orch = _make_orchestrator(store)
    discovery = DiscoveryService(store=store, orchestrator=orch, runner_registry=RunnerRegistry())
    svc = BacklogService(store=store, orchestrator=orch, discovery_service=discovery)

    phase = svc.create_item(
        repo_alias="demo",
        repo_path=tmp_path,
        title="Bloque 3 · Autonomía verificable desde Discovery hasta el despliegue",
        kind=BacklogItemKind.PHASE,
    )
    session = store.create_discovery_session(
        "disc-phase", 1, "demo", str(tmp_path), phase.title, backlog_item_id=phase.item_id
    )
    store.update_backlog_item(
        phase.item_id,
        status=BacklogItemStatus.IN_DISCOVERY,
        discovery_session_id=session.session_id,
    )

    with pytest.raises(ValueError, match="phase"):
        discovery.confirm_session(session_id=session.session_id, config=cfg)
    with pytest.raises(ValueError, match="phase"):
        svc.launch_item(phase.item_id, config=cfg)
    assert store.list_tasks() == []
    assert store.get_discovery_session(session.session_id).status == DiscoveryStatus.ACTIVE


def test_historical_or_foreign_confirmed_session_rejected_on_confirm(tmp_path: Path) -> None:
    from compass_factory.core.discovery import DiscoveryService

    cfg = _make_config(tmp_path)
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    orch = _make_orchestrator(store)
    discovery = DiscoveryService(store=store, orchestrator=orch, runner_registry=RunnerRegistry())
    svc = BacklogService(store=store, orchestrator=orch)

    # 1. Historical confirmed session where item lost task_id link
    item_unlinked = svc.create_item(repo_alias="demo", repo_path=tmp_path, title="Unlinked")
    task_unlinked = orch.enqueue_task(repo_path=tmp_path, title="Unlinked", config=cfg)
    s_unlinked = store.create_discovery_session(
        "disc-unlinked", 1, "demo", str(tmp_path), "Idea", backlog_item_id=item_unlinked.item_id
    )
    store.update_backlog_item(
        item_unlinked.item_id,
        status=BacklogItemStatus.IN_DISCOVERY,
        discovery_session_id=s_unlinked.session_id,
    )
    store.complete_discovery_session(
        s_unlinked.session_id, DiscoveryStatus.CONFIRMED, created_task_id=task_unlinked.task_id
    )
    with pytest.raises(InvalidStateTransitionError):
        discovery.confirm_session(session_id=s_unlinked.session_id, config=cfg)

    # 2. Historical confirmed session pointing to a deleted backlog item (not LookupError/404)
    task_deleted = orch.enqueue_task(repo_path=tmp_path, title="Deleted", config=cfg)
    s_deleted = store.create_discovery_session(
        "disc-deleted", 2, "demo", str(tmp_path), "Idea", backlog_item_id="bl-gone"
    )
    store.complete_discovery_session(
        s_deleted.session_id, DiscoveryStatus.CONFIRMED, created_task_id=task_deleted.task_id
    )
    with pytest.raises(InvalidStateTransitionError):
        discovery.confirm_session(session_id=s_deleted.session_id, config=cfg)

    # 3. Historical confirmed phase session
    phase = svc.create_item(
        repo_alias="demo", repo_path=tmp_path, title="Phase Hist", kind=BacklogItemKind.PHASE
    )
    task_phase = orch.enqueue_task(repo_path=tmp_path, title="Phase Hist", config=cfg)
    s_phase = store.create_discovery_session(
        "disc-phase-hist", 3, "demo", str(tmp_path), "Idea", backlog_item_id=phase.item_id
    )
    store.update_backlog_item(phase.item_id, discovery_session_id=s_phase.session_id)
    store.complete_discovery_session(
        s_phase.session_id, DiscoveryStatus.CONFIRMED, created_task_id=task_phase.task_id
    )
    with pytest.raises(InvalidStateTransitionError):
        discovery.confirm_session(session_id=s_phase.session_id, config=cfg)

    # 4. Foreign task ownership: confirmed free session pointing to a task owned by another item
    owner = svc.create_item(repo_alias="demo", repo_path=tmp_path, title="Owner")
    owned_task = orch.enqueue_task(repo_path=tmp_path, title="Owned", config=cfg)
    store.update_backlog_item(owner.item_id, task_id=owned_task.task_id)
    s_foreign = store.create_discovery_session(
        "disc-foreign", 4, "demo", str(tmp_path), "Foreign"
    )
    store.complete_discovery_session(
        s_foreign.session_id, DiscoveryStatus.CONFIRMED, created_task_id=owned_task.task_id
    )
    with pytest.raises(InvalidStateTransitionError, match="another backlog item"):
        discovery.confirm_session(session_id=s_foreign.session_id, config=cfg)
    with pytest.raises(InvalidStateTransitionError, match="another backlog item"):
        store.create_task(
            "new-task",
            str(tmp_path),
            "Foreign",
            origin_session=store.get_discovery_session(s_foreign.session_id),
        )
    assert len(store.list_tasks()) == 4


def test_prune_discarded_session_resets_item_for_launch_and_rediscovery(tmp_path: Path) -> None:
    from compass_factory.core.discovery import DiscoveryService

    repo_path = tmp_path / "repo"
    _init_git_repo(repo_path)
    cfg = _make_config(tmp_path)
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    orch = _make_orchestrator(store)
    registry = RunnerRegistry()
    registry.register("agy", _StubRunner("agy"))
    discovery = DiscoveryService(store=store, orchestrator=orch, runner_registry=registry)
    svc = BacklogService(store=store, orchestrator=orch, discovery_service=discovery)

    item_launch = svc.create_item(
        repo_alias="demo", repo_path=repo_path, title="Launch after prune"
    )
    item_redisc = svc.create_item(
        repo_alias="demo", repo_path=repo_path, title="Rediscover item"
    )
    for idx, item in enumerate((item_launch, item_redisc), start=1):
        sid = f"disc-old-{idx}"
        store.create_discovery_session(
            sid, idx, "demo", str(repo_path), item.title, backlog_item_id=item.item_id
        )
        store.update_backlog_item(
            item.item_id,
            status=BacklogItemStatus.IN_DISCOVERY,
            discovery_session_id=sid,
        )
        store.complete_discovery_session(sid, DiscoveryStatus.DISCARDED)

    with sqlite3.connect(cfg.db_path) as conn:
        conn.execute(
            "UPDATE discovery_sessions SET updated_at = ?;",
            ("2026-10-01T00:00:00+00:00",),
        )
        conn.commit()

    deleted = store.prune_discovery_sessions(
        older_than_days=30, now_iso="2026-11-15T00:00:00+00:00"
    )
    assert deleted == 2
    for item in (item_launch, item_redisc):
        refreshed = svc.get_item(item.item_id)
        assert refreshed.discovery_session_id is None
        assert refreshed.status == BacklogItemStatus.OPEN

    launched_item, launched_task = svc.launch_item(item_launch.item_id, config=cfg)
    assert launched_item.task_id == launched_task.task_id
    assert launched_item.status == BacklogItemStatus.QUEUED

    redisc_item, redisc_session, reply = svc.start_discovery_from_item(
        item_redisc.item_id, config=cfg
    )
    assert reply == "ok"
    assert redisc_item.discovery_session_id == redisc_session.session_id
    assert redisc_session.backlog_item_id == item_redisc.item_id
    assert redisc_item.status == BacklogItemStatus.IN_DISCOVERY


def test_prune_preserves_needed_confirmed_and_clears_completed_backlink(tmp_path: Path) -> None:
    cfg = _make_config(tmp_path)
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    orch = _make_orchestrator(store)
    svc = BacklogService(store=store, orchestrator=orch)

    # (a) Old CONFIRMED session with FAILED task -> preserved for retry
    item_failed = svc.create_item(repo_alias="demo", repo_path=tmp_path, title="Failed task")
    t_failed = orch.enqueue_task(repo_path=tmp_path, title="Failed task", config=cfg)
    store.transition_task(t_failed.task_id, TaskStatus.RUNNING, current_stage="build")
    store.transition_task(t_failed.task_id, TaskStatus.FAILED, error="boom")
    store.create_discovery_session(
        "disc-failed", 1, "demo", str(tmp_path), "Failed", backlog_item_id=item_failed.item_id
    )
    store.update_backlog_item(
        item_failed.item_id, task_id=t_failed.task_id, discovery_session_id="disc-failed"
    )
    store.complete_discovery_session(
        "disc-failed", DiscoveryStatus.CONFIRMED, created_task_id=t_failed.task_id
    )

    # (b) Old CONFIRMED session with COMPLETED task & unlinked DONE item -> kept for repair-link
    item_unlinked = svc.create_item(
        repo_alias="demo",
        repo_path=tmp_path,
        title="Unlinked done",
        status=BacklogItemStatus.DONE,
    )
    t_unlinked = orch.enqueue_task(repo_path=tmp_path, title="Unlinked done", config=cfg)
    store.transition_task(t_unlinked.task_id, TaskStatus.RUNNING, current_stage="risk_gate")
    store.transition_task(t_unlinked.task_id, TaskStatus.COMPLETED, current_stage="risk_gate")
    store.create_discovery_session(
        "disc-unlinked", 2, "demo", str(tmp_path), "Unlinked", backlog_item_id=item_unlinked.item_id
    )
    store.update_backlog_item(item_unlinked.item_id, discovery_session_id="disc-unlinked")
    store.complete_discovery_session(
        "disc-unlinked", DiscoveryStatus.CONFIRMED, created_task_id=t_unlinked.task_id
    )

    # (c) Old CONFIRMED session with COMPLETED task & already linked -> pruned, backlink cleared
    item_done = svc.create_item(
        repo_alias="demo",
        repo_path=tmp_path,
        title="Done linked",
        status=BacklogItemStatus.DONE,
    )
    t_done = orch.enqueue_task(repo_path=tmp_path, title="Done linked", config=cfg)
    store.transition_task(t_done.task_id, TaskStatus.RUNNING, current_stage="risk_gate")
    store.transition_task(t_done.task_id, TaskStatus.COMPLETED, current_stage="risk_gate")
    store.create_discovery_session(
        "disc-done", 3, "demo", str(tmp_path), "Done", backlog_item_id=item_done.item_id
    )
    store.update_backlog_item(
        item_done.item_id, task_id=t_done.task_id, discovery_session_id="disc-done"
    )
    store.complete_discovery_session(
        "disc-done", DiscoveryStatus.CONFIRMED, created_task_id=t_done.task_id
    )

    with sqlite3.connect(cfg.db_path) as conn:
        conn.execute(
            "UPDATE discovery_sessions SET updated_at = ?;",
            ("2026-10-01T00:00:00+00:00",),
        )
        conn.commit()

    deleted = store.prune_discovery_sessions(
        older_than_days=30, now_iso="2026-11-15T00:00:00+00:00"
    )
    assert deleted == 1
    assert store.get_discovery_session("disc-failed") is not None
    assert store.get_discovery_session("disc-unlinked") is not None
    assert store.get_discovery_session("disc-done") is None

    done_after = svc.get_item(item_done.item_id)
    assert done_after.discovery_session_id is None
    assert done_after.task_id == t_done.task_id
    assert done_after.status == BacklogItemStatus.DONE

    repaired = store.repair_backlog_link(item_unlinked.item_id, apply=True)
    assert repaired.action == "linked"
    assert repaired.task_id == t_unlinked.task_id
    assert svc.get_item(item_unlinked.item_id).status == BacklogItemStatus.DONE


def test_direct_launch_consumes_active_discovery_with_full_brief(tmp_path: Path) -> None:
    cfg = _make_config(tmp_path)
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    orch = _make_orchestrator(store)
    # Deliberately test with discovery_service=None so BacklogService uses pure helper.
    svc = BacklogService(store=store, orchestrator=orch)
    item = svc.create_item(
        repo_alias="demo",
        repo_path=tmp_path,
        title="Audit header",
        source_key="audit-header",
        details_md="Base requirement from backlog.",
    )
    session = store.create_discovery_session(
        "disc-req", 1, "demo", str(tmp_path), "Initial brief", backlog_item_id=item.item_id
    )
    requirement = "Requisito exclusivo de Discovery: exigir cabecera X-Trace-Id"
    store.append_discovery_turn(
        session.session_id,
        "user",
        requirement,
        latest_brief=f"Brief actualizado.\n- {requirement}",
    )
    store.update_backlog_item(
        item.item_id,
        status=BacklogItemStatus.IN_DISCOVERY,
        discovery_session_id=session.session_id,
    )

    launched, task = svc.launch_item(item.item_id, config=cfg)
    assert launched.task_id == task.task_id
    assert len(store.list_tasks()) == 1
    assert store.get_discovery_session(session.session_id).status == DiscoveryStatus.CONFIRMED
    assert store.get_discovery_session(session.session_id).created_task_id == task.task_id
    assert "Base requirement from backlog." in (task.context_brief or "")
    assert requirement in (task.context_brief or "")


def test_concurrent_confirm_and_launch_separate_stores_keep_single_task_and_brief(
    tmp_path: Path,
) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from compass_factory.core.discovery import DiscoveryService

    cfg = _make_config(tmp_path)
    setup_store = SqliteTaskStore(cfg.db_path)
    setup_store.initialize()
    setup_orch = _make_orchestrator(setup_store)
    setup_svc = BacklogService(store=setup_store, orchestrator=setup_orch)
    item = setup_svc.create_item(
        repo_alias="demo", repo_path=tmp_path, title="Race item", details_md="Ficha base."
    )
    requirement = "Requisito exclusivo de Discovery: exigir cabecera X-Trace-Id"
    session = setup_store.create_discovery_session(
        "disc-race", 1, "demo", str(tmp_path), "Ficha base.", backlog_item_id=item.item_id
    )
    setup_store.append_discovery_turn(
        session.session_id,
        "user",
        requirement,
        latest_brief=f"Acuerdo final: {requirement}",
    )
    setup_store.update_backlog_item(
        item.item_id,
        status=BacklogItemStatus.IN_DISCOVERY,
        discovery_session_id=session.session_id,
    )

    events_path = tmp_path / "events.jsonl"
    barrier = Barrier(2)
    launch_outcome: list[str] = []

    def run_launch() -> None:
        s1 = SqliteTaskStore(cfg.db_path)
        o1 = _make_orchestrator(s1)
        svc1 = BacklogService(
            store=s1, orchestrator=o1, notifier=JsonlFileNotifier(events_path)
        )
        barrier.wait()
        try:
            svc1.launch_item(item.item_id, config=cfg)
            launch_outcome.append("launched")
        except InvalidStateTransitionError:
            launch_outcome.append("rejected")

    def run_confirm() -> None:
        s2 = SqliteTaskStore(cfg.db_path)
        o2 = _make_orchestrator(s2)
        disc2 = DiscoveryService(store=s2, orchestrator=o2, runner_registry=RunnerRegistry())
        barrier.wait()
        disc2.confirm_session(session_id=session.session_id, config=cfg)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(run_launch), pool.submit(run_confirm)]
        for future in futures:
            future.result()

    tasks = setup_store.list_tasks()
    assert len(tasks) == 1
    assert setup_store.get_backlog_item(item.item_id).task_id == tasks[0].task_id
    assert setup_store.get_discovery_session(session.session_id).created_task_id == tasks[0].task_id
    assert requirement in (tasks[0].context_brief or "")
    events = (
        [json.loads(line) for line in events_path.read_text(encoding="utf-8").splitlines()]
        if events_path.exists()
        else []
    )
    if launch_outcome == ["rejected"]:
        assert events == []
    else:
        assert len(events) == 1


def test_start_discovery_blocks_item_with_confirmed_session_and_preserves_repair_link(
    tmp_path: Path,
) -> None:
    from compass_factory.core.discovery import DiscoveryService

    class _CountingRunner(_StubRunner):
        def __init__(self) -> None:
            super().__init__("agy")
            self.calls = 0

        def run(self, request: RunRequest) -> RunResult:
            self.calls += 1
            return super().run(request)

    repo_path = tmp_path / "repo"
    _init_git_repo(repo_path)
    cfg = _make_config(tmp_path)
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    orch = _make_orchestrator(store)
    runner = _CountingRunner()
    registry = RunnerRegistry()
    registry.register("agy", runner)
    discovery = DiscoveryService(store=store, orchestrator=orch, runner_registry=registry)
    svc = BacklogService(store=store, orchestrator=orch, discovery_service=discovery)

    # Case 1: item points to CONFIRMED session without task_id (3.2 incident shape)
    item = svc.create_item(
        repo_alias="demo",
        repo_path=repo_path,
        title="Recovered 3.2",
        status=BacklogItemStatus.IN_DISCOVERY,
    )
    task = orch.enqueue_task(repo_path=repo_path, title="Recovered 3.2", config=cfg)
    store.create_discovery_session(
        "disc-conf-linked", 1, "demo", str(repo_path), "Idea", backlog_item_id=item.item_id
    )
    store.update_backlog_item(item.item_id, discovery_session_id="disc-conf-linked")
    store.complete_discovery_session(
        "disc-conf-linked", DiscoveryStatus.CONFIRMED, created_task_id=task.task_id
    )

    with pytest.raises(InvalidStateTransitionError, match="confirmed Discovery session"):
        svc.start_discovery_from_item(item.item_id, config=cfg)
    assert runner.calls == 0
    assert svc.get_item(item.item_id).discovery_session_id == "disc-conf-linked"
    assert store.repair_backlog_link(item.item_id, apply=False).action == "would_link"

    # Case 2: one-way historical confirmed session (item.discovery_session_id is None)
    item_one_way = svc.create_item(repo_alias="demo", repo_path=repo_path, title="One-way hist")
    task_two = orch.enqueue_task(repo_path=repo_path, title="One-way hist", config=cfg)
    store.create_discovery_session(
        "disc-conf-oneway", 2, "demo", str(repo_path), "Idea", backlog_item_id=item_one_way.item_id
    )
    store.complete_discovery_session(
        "disc-conf-oneway", DiscoveryStatus.CONFIRMED, created_task_id=task_two.task_id
    )
    with pytest.raises(InvalidStateTransitionError, match="confirmed Discovery session"):
        svc.start_discovery_from_item(item_one_way.item_id, config=cfg)
    assert runner.calls == 0
    assert svc.get_item(item_one_way.item_id).discovery_session_id is None


def test_prune_discarded_session_with_cancelled_task_resets_in_discovery_to_open(
    tmp_path: Path,
) -> None:
    cfg = _make_config(tmp_path)
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    orch = _make_orchestrator(store)
    svc = BacklogService(store=store, orchestrator=orch)

    item = svc.create_item(repo_alias="demo", repo_path=tmp_path, title="Retry after cancel")
    cancelled = orch.enqueue_task(repo_path=tmp_path, title="Retry after cancel", config=cfg)
    store.transition_task(cancelled.task_id, TaskStatus.CANCELLED, error="aborted")
    store.create_discovery_session(
        "disc-after-cancel", 1, "demo", str(tmp_path), "Idea", backlog_item_id=item.item_id
    )
    store.update_backlog_item(
        item.item_id,
        task_id=cancelled.task_id,
        status=BacklogItemStatus.IN_DISCOVERY,
        discovery_session_id="disc-after-cancel",
    )
    store.complete_discovery_session("disc-after-cancel", DiscoveryStatus.DISCARDED)
    with sqlite3.connect(cfg.db_path) as conn:
        conn.execute(
            "UPDATE discovery_sessions SET updated_at = ?;",
            ("2026-10-01T00:00:00+00:00",),
        )
        conn.commit()

    assert (
        store.prune_discovery_sessions(older_than_days=30, now_iso="2026-11-15T00:00:00+00:00")
        == 1
    )
    refreshed = svc.get_item(item.item_id)
    assert refreshed.discovery_session_id is None
    assert refreshed.status == BacklogItemStatus.OPEN


def test_import_from_markdown_preserves_kband_and_discovery_edits_on_reimport(
    tmp_path: Path,
) -> None:
    from compass_factory.core.discovery import DiscoveryService

    repo_path = tmp_path / "repo-keep-edits"
    _init_git_repo(repo_path)
    (repo_path / "docs" / "brain").mkdir(parents=True, exist_ok=True)
    backlog_md = repo_path / "docs" / "brain" / "backlog.md"
    backlog_md.write_text(
        """# Backlog — demo

## Standalone Features

### [P2] Ficha editada en kband [OPEN]
<!-- key: ficha-kband -->
Texto original kband.

### [P2] Ficha editada en Discovery [OPEN]
<!-- key: ficha-discovery -->
Texto original discovery.
""",
        encoding="utf-8",
    )

    cfg = _make_config(tmp_path)
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    orch = _make_orchestrator(store)
    registry = RunnerRegistry()
    registry.register("agy", _StubRunner("agy"))
    discovery = DiscoveryService(store=store, orchestrator=orch, runner_registry=registry)
    svc = BacklogService(store=store, orchestrator=orch, discovery_service=discovery)

    # 1. Import items from backlog.md
    first = svc.import_from_markdown("demo", repo_path)
    assert first.created == 2
    by_key = {it.source_key: it for it in svc.list_items(repo_alias="demo")}
    kband_item = by_key["ficha-kband"]
    disc_item = by_key["ficha-discovery"]

    # 2. Edit first item in kband and save second from ACTIVE Discovery session
    svc.update_item(
        kband_item.item_id,
        title="Ficha editada en kband v2",
        details_md="Nuevo detalle acordado en kband.",
        priority=BacklogPriority.P0,
    )
    session = store.create_discovery_session(
        "disc-active-edit",
        1,
        "demo",
        str(repo_path),
        "Idea inicial",
        backlog_item_id=disc_item.item_id,
    )
    store.append_discovery_turn(
        session.session_id,
        "assistant",
        "Brief acordado en Discovery.",
        latest_brief="Brief acordado en Discovery.",
    )
    store.update_backlog_item(
        disc_item.item_id,
        status=BacklogItemStatus.IN_DISCOVERY,
        discovery_session_id=session.session_id,
    )
    svc.save_discovery_to_backlog(session.session_id, title="Ficha Discovery v2")

    # 3. Re-import the exact same unchanged backlog.md twice
    for _ in range(2):
        report = svc.import_from_markdown("demo", repo_path)
        assert report.updated == 0
        assert report.conflicted == 0

    # 4. Both items must preserve local kband / Discovery edits
    after_kband = svc.get_item(kband_item.item_id)
    assert after_kband.title == "Ficha editada en kband v2"
    assert after_kband.details_md == "Nuevo detalle acordado en kband."
    assert after_kband.priority == BacklogPriority.P0

    after_disc = svc.get_item(disc_item.item_id)
    assert after_disc.title == "Ficha Discovery v2"
    assert after_disc.details_md == "Brief acordado en Discovery."


def test_import_from_markdown_applies_markdown_edits_and_updates_base(tmp_path: Path) -> None:
    repo_path = tmp_path / "repo-md-updates"
    _init_git_repo(repo_path)
    (repo_path / "docs" / "brain").mkdir(parents=True, exist_ok=True)
    backlog_md = repo_path / "docs" / "brain" / "backlog.md"
    backlog_md.write_text(
        """# Backlog — demo

## Standalone Features

### [P2] Titulo v1 [OPEN]
<!-- key: ficha-md -->
Detalle v1.
""",
        encoding="utf-8",
    )

    cfg = _make_config(tmp_path)
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    svc = BacklogService(store=store)
    svc.import_from_markdown("demo", repo_path)

    # Untouched item receives Markdown edits and advances base
    backlog_md.write_text(
        """# Backlog — demo

## Standalone Features

### [P0] Titulo v2 [OPEN]
<!-- key: ficha-md -->
Detalle v2.
""",
        encoding="utf-8",
    )
    second = svc.import_from_markdown("demo", repo_path)
    assert second.updated == 1
    assert second.conflicted == 0
    item = svc.list_items(repo_alias="demo")[0]
    assert item.title == "Titulo v2"
    assert item.details_md == "Detalle v2."
    assert item.priority == BacklogPriority.P0
    assert item.import_base_title == "Titulo v2"
    assert item.import_base_details_md == "Detalle v2."
    assert item.import_base_priority == BacklogPriority.P0

    # Later local edit against the updated base is preserved cleanly
    svc.update_item(item.item_id, title="Titulo local v3")
    third = svc.import_from_markdown("demo", repo_path)
    assert third.updated == 0
    assert third.conflicted == 0
    assert svc.get_item(item.item_id).title == "Titulo local v3"


def test_import_from_markdown_reports_and_repeats_field_conflicts_until_aligned(
    tmp_path: Path,
) -> None:
    repo_path = tmp_path / "repo-conflicts"
    _init_git_repo(repo_path)
    (repo_path / "docs" / "brain").mkdir(parents=True, exist_ok=True)
    backlog_md = repo_path / "docs" / "brain" / "backlog.md"
    backlog_md.write_text(
        """# Backlog — demo

## Standalone Features

### [P2] Titulo base [OPEN]
<!-- key: ficha-conflicto -->
Detalle base.
""",
        encoding="utf-8",
    )

    cfg = _make_config(tmp_path)
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    svc = BacklogService(store=store)
    svc.import_from_markdown("demo", repo_path)
    item = svc.list_items(repo_alias="demo")[0]

    # Local edits details_md; Markdown edits BOTH details_md (conflict) and priority (clean apply)
    svc.update_item(item.item_id, details_md="Detalle kband.")
    backlog_md.write_text(
        """# Backlog — demo

## Standalone Features

### [P0] Titulo base [OPEN]
<!-- key: ficha-conflicto -->
Detalle markdown.
""",
        encoding="utf-8",
    )

    for expected_updated in (1, 0):
        report = svc.import_from_markdown("demo", repo_path)
        assert report.updated == expected_updated
        assert report.conflicted == 1
        assert len(report.conflicts) == 1
        conflict = report.conflicts[0]
        assert conflict.item_id == item.item_id
        assert conflict.source_key == "ficha-conflicto"
        assert conflict.fields == ("details_md",)
        current = svc.get_item(item.item_id)
        assert current.details_md == "Detalle kband."
        assert current.priority == BacklogPriority.P0
        assert current.import_base_priority == BacklogPriority.P0
        assert current.import_base_details_md == "Detalle base."

    # Once Markdown matches kband, conflict clears and base catches up
    backlog_md.write_text(
        """# Backlog — demo

## Standalone Features

### [P0] Titulo base [OPEN]
<!-- key: ficha-conflicto -->
Detalle kband.
""",
        encoding="utf-8",
    )
    resolved = svc.import_from_markdown("demo", repo_path)
    assert resolved.updated == 0
    assert resolved.conflicted == 0
    assert resolved.conflicts == ()
    assert svc.get_item(item.item_id).import_base_details_md == "Detalle kband."


def test_import_from_markdown_reconciles_inside_write_transaction_under_race(
    tmp_path: Path,
) -> None:
    repo_path = tmp_path / "repo-field-race"
    _init_git_repo(repo_path)
    (repo_path / "docs" / "brain").mkdir(parents=True, exist_ok=True)
    backlog_md = repo_path / "docs" / "brain" / "backlog.md"
    backlog_md.write_text(
        """# Backlog — demo

## Standalone Features

### [P2] Item Carrera Limpia [OPEN]
<!-- key: carrera-limpia -->
Detalle base limpio.

### [P2] Item Carrera Conflicto [OPEN]
<!-- key: carrera-conflicto -->
Detalle base conflicto.
""",
        encoding="utf-8",
    )

    cfg = _make_config(tmp_path)
    real_store = SqliteTaskStore(cfg.db_path)
    real_store.initialize()
    direct_svc = BacklogService(store=real_store)
    direct_svc.import_from_markdown("demo", repo_path)

    # Markdown leaves carrera-limpia untouched, modifies carrera-conflicto
    backlog_md.write_text(
        """# Backlog — demo

## Standalone Features

### [P2] Item Carrera Limpia [OPEN]
<!-- key: carrera-limpia -->
Detalle base limpio.

### [P2] Item Carrera Conflicto MD [OPEN]
<!-- key: carrera-conflicto -->
Detalle markdown conflicto.
""",
        encoding="utf-8",
    )

    class _ConcurrentEditStore:
        def __init__(self) -> None:
            self._injected: set[str] = set()

        def find_backlog_item_by_source_key(self, repo_alias: str, source_key: str) -> object:
            found = real_store.find_backlog_item_by_source_key(repo_alias, source_key)
            if found is not None and source_key not in self._injected:
                self._injected.add(source_key)
                if source_key == "carrera-limpia":
                    direct_svc.update_item(found.item_id, title="Item Carrera Limpia kband")
                elif source_key == "carrera-conflicto":
                    direct_svc.update_item(
                        found.item_id,
                        title="Item Carrera Conflicto kband",
                        details_md="Detalle kband conflicto.",
                    )
            return found

        def __getattr__(self, name: str) -> object:
            return getattr(real_store, name)

    racing_svc = BacklogService(store=_ConcurrentEditStore())  # type: ignore[arg-type]
    report = racing_svc.import_from_markdown("demo", repo_path)
    assert report.updated == 0
    assert report.conflicted == 1
    assert report.conflicts[0].source_key == "carrera-conflicto"
    assert report.conflicts[0].fields == ("title", "details_md")

    by_key = {it.source_key: it for it in direct_svc.list_items(repo_alias="demo")}
    assert by_key["carrera-limpia"].title == "Item Carrera Limpia kband"
    assert by_key["carrera-conflicto"].title == "Item Carrera Conflicto kband"
    assert by_key["carrera-conflicto"].details_md == "Detalle kband conflicto."


def test_import_from_markdown_concurrent_feature_to_phase_never_assigns_parent_id(
    tmp_path: Path,
) -> None:
    repo_path = tmp_path / "repo-race-phase"
    _init_git_repo(repo_path)
    (repo_path / "docs" / "brain").mkdir(parents=True, exist_ok=True)
    backlog_md = repo_path / "docs" / "brain" / "backlog.md"
    backlog_md.write_text(
        """# Backlog — demo

## Phase: Fase Carrera [P1] [OPEN]
<!-- key: phase-race -->
Fase contenedor.

### [P2] Hija Convertida [OPEN]
<!-- key: child-race -->
Detalle inicial.
""",
        encoding="utf-8",
    )

    cfg = _make_config(tmp_path)
    real_store = SqliteTaskStore(cfg.db_path)
    real_store.initialize()
    direct_svc = BacklogService(store=real_store)
    direct_svc.import_from_markdown("demo", repo_path)

    class _ConvertToPhaseStore:
        def __init__(self) -> None:
            self._injected = False

        def find_backlog_item_by_source_key(self, repo_alias: str, source_key: str) -> object:
            found = real_store.find_backlog_item_by_source_key(repo_alias, source_key)
            if found is not None and source_key == "child-race" and not self._injected:
                self._injected = True
                direct_svc.update_item(
                    found.item_id,
                    kind=BacklogItemKind.PHASE,
                    parent_id=None,
                )
            return found

        def __getattr__(self, name: str) -> object:
            return getattr(real_store, name)

    racing_svc = BacklogService(store=_ConvertToPhaseStore())  # type: ignore[arg-type]
    racing_svc.import_from_markdown("demo", repo_path)

    by_key = {it.source_key: it for it in direct_svc.list_items(repo_alias="demo")}
    assert by_key["child-race"].kind == BacklogItemKind.PHASE
    assert by_key["child-race"].parent_id is None


def test_import_from_markdown_migrates_legacy_table_without_base_columns(tmp_path: Path) -> None:
    repo_path = tmp_path / "repo-legacy-base"
    _init_git_repo(repo_path)
    (repo_path / "docs" / "brain").mkdir(parents=True, exist_ok=True)
    backlog_md = repo_path / "docs" / "brain" / "backlog.md"
    backlog_md.write_text(
        """# Backlog — demo

## Standalone Features

### [P1] Igual [OPEN]
<!-- key: igual -->
Mismo detalle.

### [P1] Divergente [OPEN]
<!-- key: divergente -->
Texto markdown antiguo.
""",
        encoding="utf-8",
    )

    db_path = tmp_path / "legacy.db"
    with sqlite3.connect(db_path) as conn:
        conn.executescript(
            f"""
            CREATE TABLE backlog_items (
                item_id TEXT PRIMARY KEY,
                repo_alias TEXT NOT NULL,
                repo_path TEXT NOT NULL,
                parent_id TEXT,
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
                updated_at TEXT NOT NULL
            );
            INSERT INTO backlog_items VALUES (
                'bl-igual', 'demo', '{repo_path.resolve()}', NULL, 'feature',
                'Igual', '', 'Mismo detalle.', 'P1', 'OPEN', 0, NULL, NULL,
                'igual', '2026-12-01T00:00:00+00:00', '2026-12-01T00:00:00+00:00'
            );
            INSERT INTO backlog_items VALUES (
                'bl-div', 'demo', '{repo_path.resolve()}', NULL, 'feature',
                'Divergente kband', '', 'Texto editado en kband.', 'P0', 'OPEN', 1, NULL, NULL,
                'divergente', '2026-12-01T00:00:00+00:00', '2026-12-01T00:00:00+00:00'
            );
            """
        )

    store = SqliteTaskStore(db_path)
    store.initialize()
    store.initialize()  # idempotent migration
    svc = BacklogService(store=store)

    report = svc.import_from_markdown("demo", repo_path)
    assert report.updated == 0
    assert report.conflicted == 1
    assert report.conflicts[0].source_key == "divergente"
    assert report.conflicts[0].fields == ("title", "details_md", "priority")

    igual = svc.get_item("bl-igual")
    assert igual.import_base_title == "Igual"
    assert igual.import_base_details_md == "Mismo detalle."
    assert igual.import_base_priority == BacklogPriority.P1
    assert igual.updated_at == "2026-12-01T00:00:00+00:00"

    div = svc.get_item("bl-div")
    assert div.title == "Divergente kband"
    assert div.details_md == "Texto editado en kband."
    assert div.priority == BacklogPriority.P0
    assert div.import_base_title is None
    assert div.updated_at == "2026-12-01T00:00:00+00:00"


def test_import_from_markdown_preserves_format_item_body_and_export_roundtrip(
    tmp_path: Path,
) -> None:
    repo_path = tmp_path / "repo-roundtrip"
    _init_git_repo(repo_path)
    cfg = _make_config(tmp_path)
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    svc = BacklogService(store=store)

    phase = svc.create_item(
        repo_alias="demo", repo_path=repo_path, title="Fase RT", kind=BacklogItemKind.PHASE
    )
    child = svc.create_item(
        repo_alias="demo",
        repo_path=repo_path,
        title="Child RT",
        parent_id=phase.item_id,
        summary="Resumen breve.",
        details_md="Cuerpo completo.",
        source_key="child-rt",
    )
    svc.export_to_markdown("demo", repo_path)
    report = svc.import_from_markdown("demo", repo_path)
    assert report.updated == 0
    assert report.conflicted == 0
    refreshed = svc.get_item(child.item_id)
    assert refreshed.parent_id == phase.item_id
    assert refreshed.summary == "Resumen breve."
    assert refreshed.details_md == "Cuerpo completo."
