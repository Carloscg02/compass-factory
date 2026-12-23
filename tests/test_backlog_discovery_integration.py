"""TDD tests for Task 2: Backlog <-> Discovery integration & ---BACKLOG_SPLIT--- (CA-4, CA-5)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.adapters.workflow_loader import FileWorkflowLoader
from compass_factory.core.backlog import BacklogService
from compass_factory.core.discovery import (
    DiscoveryService,
    build_discovery_prompt,
    parse_discovery_response,
    parse_discovery_response_full,
)
from compass_factory.core.fsm import DEFAULT_PIPELINE_STAGES
from compass_factory.core.models import (
    BacklogItemKind,
    BacklogItemStatus,
    BacklogPriority,
    BacklogSplitProposal,
    FactoryConfig,
    RiskPolicyConfig,
    RoleRoutingConfig,
    RunRequest,
    RunResult,
    RunStatus,
    TimeoutConfig,
    VerificationCommands,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.core.registry import RunnerRegistry


class _ScriptedRunner:
    def __init__(self, responses: list[str]) -> None:
        self.name = "agy"
        self._responses = list(responses)
        self.prompts: list[str] = []

    def run(self, request: RunRequest) -> RunResult:
        self.prompts.append(request.prompt)
        out = self._responses.pop(0) if self._responses else "Default response"
        return RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output=out,
            input_tokens=10,
            output_tokens=20,
            cost_usd=0.001,
            runner="agy",
            model=request.model,
        )


class _StubWorktreeManager:
    def capture_snapshot(self, repo_path: Path):  # type: ignore[no-untyped-def]
        _ = repo_path
        return None

    def restore_snapshot(self, repo_path: Path, snapshot):  # type: ignore[no-untyped-def]
        _ = repo_path, snapshot
        return ()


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


def _setup_services(tmp_path: Path, responses: list[str]):  # type: ignore[no-untyped-def]
    repo_path = tmp_path / "repo"
    _init_git_repo(repo_path)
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
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    runner = _ScriptedRunner(responses)
    registry = RunnerRegistry()
    registry.register("agy", runner)
    orchestrator = SddPipelineOrchestrator(
        store=store,
        worktree_manager=_StubWorktreeManager(),  # type: ignore[arg-type]
        runner_registry=registry,
        checker=SubprocessChecker(),
        workflow_loader=FileWorkflowLoader(),
    )
    discovery = DiscoveryService(
        store=store,
        orchestrator=orchestrator,
        runner_registry=registry,
    )
    backlog = BacklogService(
        store=store,
        orchestrator=orchestrator,
        discovery_service=discovery,
    )
    return repo_path, cfg, store, runner, discovery, backlog


def test_parse_discovery_response_extracts_and_degrades_backlog_split() -> None:
    raw_valid = (
        "Propongo dividir la fase en dos specs ordenadas.\n\n"
        "---DISCOVERY_BRIEF---\n"
        "Title: Fase 4B Backlog\n"
        "Resumen técnico acordado.\n"
        "---END_DISCOVERY_BRIEF---\n\n"
        "---BACKLOG_SPLIT---\n"
        "- title: \"Spec 1: SQLite Store\"\n"
        "  priority: P1\n"
        "  summary: Tabla backlog_items y CRUD\n"
        "  details_md: |\n"
        "    - Crear tabla backlog_items\n"
        "    - Tests unitarios\n"
        "- title: \"Spec 2: API REST\"\n"
        "  priority: P2\n"
        "  summary: Endpoints /api/backlog\n"
        "  details_md: Exponer endpoints.\n"
        "---END_BACKLOG_SPLIT---"
    )
    visible_compat, brief_compat = parse_discovery_response(raw_valid)
    assert "---BACKLOG_SPLIT---" not in visible_compat
    assert "---DISCOVERY_BRIEF---" not in visible_compat
    assert "Propongo dividir la fase" in visible_compat
    assert brief_compat is not None and "Resumen técnico acordado." in brief_compat

    visible, brief, split = parse_discovery_response_full(raw_valid)
    assert visible == visible_compat
    assert brief == brief_compat
    assert split is not None
    assert len(split) == 2
    assert split[0].title == "Spec 1: SQLite Store"
    assert split[0].priority == BacklogPriority.P1
    assert "- Crear tabla backlog_items" in split[0].details_md
    assert split[1].title == "Spec 2: API REST"
    assert split[1].priority == BacklogPriority.P2

    # Invalid YAML inside ---BACKLOG_SPLIT--- degrades safely without breaking the turn
    raw_invalid = (
        "Aquí tienes mi análisis.\n\n"
        "---BACKLOG_SPLIT---\n"
        "- title: [unclosed bracket\n"
        "  : : broken yaml\n"
        "---END_BACKLOG_SPLIT---"
    )
    vis_bad, brief_bad, split_bad = parse_discovery_response_full(raw_invalid)
    assert "Aquí tienes mi análisis." in vis_bad
    assert "---BACKLOG_SPLIT---" not in vis_bad
    assert brief_bad is None
    assert split_bad is None

    prompt = build_discovery_prompt(
        repo_path=Path("/tmp/demo"),
        initial_idea="Divide phase",
        turns=(),
        user_message="Split it",
        extra_prompt_instructions="Phase split mode enabled.",
    )
    assert "---BACKLOG_SPLIT---" in prompt
    assert "Phase split mode enabled." in prompt


def test_start_discovery_from_item_reuses_active_session_and_saves_back(tmp_path: Path) -> None:
    repo_path, cfg, store, runner, discovery, backlog = _setup_services(
        tmp_path,
        responses=[
            (
                "Revisado el repo.\n"
                "---DISCOVERY_BRIEF---\n"
                "Title: Retry failed tasks\n"
                "Reintentar desde etapa fallida manteniendo worktree.\n"
                "---END_DISCOVERY_BRIEF---"
            ),
            (
                "Sesión libre completada.\n"
                "---DISCOVERY_BRIEF---\n"
                "Title: Export metrics CSV\n"
                "Añadir endpoint /api/metrics/csv.\n"
                "---END_DISCOVERY_BRIEF---"
            ),
        ],
    )

    phase = backlog.create_item(
        repo_alias="demo",
        repo_path=repo_path,
        title="Fase 3: Resiliencia",
        kind=BacklogItemKind.PHASE,
        summary="Mejorar recuperación",
    )
    feat = backlog.create_item(
        repo_alias="demo",
        repo_path=repo_path,
        title="Retry failed tasks",
        parent_id=phase.item_id,
        summary="Reintento desde fallo",
        details_md="Borrador inicial",
    )

    # First discuss creates Discovery session and sets IN_DISCOVERY
    updated_feat, session_1, reply_1 = backlog.start_discovery_from_item(
        feat.item_id,
        config=cfg,
    )
    assert updated_feat.status == BacklogItemStatus.IN_DISCOVERY
    assert updated_feat.discovery_session_id == session_1.session_id
    assert session_1.backlog_item_id == feat.item_id
    assert "Revisado el repo." in reply_1
    assert "Fase 3: Resiliencia" in runner.prompts[0]
    assert "Borrador inicial" in runner.prompts[0]

    # Calling discuss again while session is ACTIVE reuses it without calling runner again
    reused_feat, session_again, reply_again = backlog.start_discovery_from_item(
        feat.item_id,
        config=cfg,
    )
    assert session_again.session_id == session_1.session_id
    assert reused_feat.discovery_session_id == session_1.session_id
    assert reply_again == reply_1
    assert len(runner.prompts) == 1

    # Save linked discovery session back to backlog -> updates details_md & sets OPEN
    saved_item, saved_session = backlog.save_discovery_to_backlog(session_1.session_id)
    assert saved_item.item_id == feat.item_id
    assert saved_item.status == BacklogItemStatus.OPEN
    assert "Reintentar desde etapa fallida" in saved_item.details_md
    assert saved_session.backlog_item_id == feat.item_id

    # Free Discovery session (without backlog_item_id) saved to backlog creates a new item
    free_session, _ = discovery.start_session(
        chat_id=7,
        repo_alias="demo",
        repo_path=repo_path,
        initial_idea="Export metrics CSV",
        config=cfg,
        allow_multiple_active=True,
    )
    assert free_session.backlog_item_id is None
    new_item, linked_free_session = backlog.save_discovery_to_backlog(
        free_session.session_id,
        priority=BacklogPriority.P1,
        summary="Exportación CSV",
    )
    assert new_item.title == "Export metrics CSV"
    assert new_item.priority == BacklogPriority.P1
    assert new_item.summary == "Exportación CSV"
    assert "Añadir endpoint /api/metrics/csv." in new_item.details_md
    assert linked_free_session.backlog_item_id == new_item.item_id
    assert new_item.discovery_session_id == free_session.session_id


def test_phase_discovery_split_and_apply_discovery_split(tmp_path: Path) -> None:
    split_response = (
        "He desglosado la fase en 2 specs.\n"
        "---DISCOVERY_BRIEF---\n"
        "Title: Fase 4B — Backlog Integrado\n"
        "Dividir en store/servicio y UI PWA.\n"
        "---END_DISCOVERY_BRIEF---\n"
        "---BACKLOG_SPLIT---\n"
        "- title: \"Spec A: Backend Backlog\"\n"
        "  priority: P0\n"
        "  summary: Store + API\n"
        "  details_md: Implementar store y endpoints.\n"
        "- title: \"Spec B: Frontend PWA\"\n"
        "  priority: P1\n"
        "  summary: Vista Backlog en kband\n"
        "  details_md: Implementar BacklogView.\n"
        "---END_BACKLOG_SPLIT---"
    )
    repo_path, cfg, store, runner, discovery, backlog = _setup_services(
        tmp_path,
        responses=[split_response],
    )
    phase = backlog.create_item(
        repo_alias="demo",
        repo_path=repo_path,
        title="Fase 4B — Backlog Integrado",
        kind=BacklogItemKind.PHASE,
        summary="Gestión completa de backlog",
    )
    existing_child = backlog.create_item(
        repo_alias="demo",
        repo_path=repo_path,
        title="Existing prep spec",
        parent_id=phase.item_id,
        position=0,
    )
    assert existing_child.position == 0

    _, session, _ = backlog.start_discovery_from_item(phase.item_id, config=cfg)
    assert "---BACKLOG_SPLIT---" in runner.prompts[0]
    assert len(session.latest_split) == 2
    assert session.latest_split[0].title == "Spec A: Backend Backlog"

    # Apply split from session.latest_split
    _, created = backlog.apply_discovery_split(session.session_id)
    assert len(created) == 2
    assert created[0].parent_id == phase.item_id
    assert created[0].kind == BacklogItemKind.FEATURE
    assert created[0].position == 1
    assert created[0].priority == BacklogPriority.P0
    assert created[1].position == 2
    assert created[1].title == "Spec B: Frontend PWA"

    # Also supports edited proposals override
    edited = [
        BacklogSplitProposal(
            title="Spec C: Edited",
            summary="Edited summary",
            details_md="Edited details",
            priority=BacklogPriority.P2,
        )
    ]
    _, created_edited = backlog.apply_discovery_split(session.session_id, proposals=edited)
    assert len(created_edited) == 1
    assert created_edited[0].position == 3
    assert created_edited[0].title == "Spec C: Edited"

    with pytest.raises(ValueError):
        backlog.apply_discovery_split(session.session_id, proposals=[])


@pytest.mark.parametrize("linked", [False, True])
def test_save_rejects_session_confirmed_by_another_connection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, linked: bool
) -> None:
    repo_path, cfg, store, _, discovery, backlog = _setup_services(tmp_path, ["Brief", "Brief"])
    if linked:
        item = backlog.create_item(repo_alias="demo", repo_path=repo_path, title="Feature")
        _, session, _ = backlog.start_discovery_from_item(item.item_id, config=cfg)
    else:
        session, _ = discovery.start_session(
            chat_id=7, repo_alias="demo", repo_path=repo_path, initial_idea="Feature", config=cfg
        )

    other_store = SqliteTaskStore(cfg.db_path)
    other_discovery = DiscoveryService(
        store=other_store,
        orchestrator=discovery._orchestrator,
        runner_registry=discovery._runner_registry,
    )
    original_get = discovery.get_session

    def get_then_confirm(session_id: str):
        snapshot = original_get(session_id)
        other_discovery.confirm_session(session_id=session_id, config=cfg)
        return snapshot

    monkeypatch.setattr(discovery, "get_session", get_then_confirm)
    from compass_factory.core.fsm import InvalidStateTransitionError

    with pytest.raises(InvalidStateTransitionError):
        backlog.save_discovery_to_backlog(session.session_id)
    confirmed = other_store.get_discovery_session(session.session_id)
    assert confirmed is not None and confirmed.created_task_id
    items = store.list_backlog_items(include_archived=True)
    if linked:
        assert len(items) == 1
        assert items[0].task_id == confirmed.created_task_id
        assert items[0].status == BacklogItemStatus.QUEUED
    else:
        assert items == []


def test_free_discovery_save_rolls_back_item_when_link_fails(tmp_path: Path) -> None:
    import sqlite3

    repo_path, cfg, store, _, discovery, backlog = _setup_services(tmp_path, ["Brief"])
    session, _ = discovery.start_session(
        chat_id=7, repo_alias="demo", repo_path=repo_path, initial_idea="Feature", config=cfg
    )
    with sqlite3.connect(cfg.db_path) as connection:
        connection.execute(
            "CREATE TRIGGER reject_discovery_link BEFORE UPDATE OF backlog_item_id "
            "ON discovery_sessions BEGIN SELECT RAISE(ABORT, 'link failed'); END"
        )
    with pytest.raises(sqlite3.IntegrityError, match="link failed"):
        backlog.save_discovery_to_backlog(session.session_id)
    assert store.list_backlog_items(include_archived=True) == []
    assert store.get_discovery_session(session.session_id) == session


def test_save_rejects_item_changed_by_another_connection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from compass_factory.core.fsm import InvalidStateTransitionError

    repo_path, cfg, store, _, _, backlog = _setup_services(tmp_path, ["Brief"])
    item = backlog.create_item(repo_alias="demo", repo_path=repo_path, title="Feature")
    _, session, _ = backlog.start_discovery_from_item(item.item_id, config=cfg)
    other_store = SqliteTaskStore(cfg.db_path)
    original_get = store.get_backlog_item

    def get_then_edit(item_id: str):
        snapshot = original_get(item_id)
        other_store.update_backlog_item(item_id, title="Concurrent edit")
        return snapshot

    monkeypatch.setattr(store, "get_backlog_item", get_then_edit)
    with pytest.raises(InvalidStateTransitionError):
        backlog.save_discovery_to_backlog(session.session_id)
    assert other_store.get_backlog_item(item.item_id).title == "Concurrent edit"
    assert other_store.get_discovery_session(session.session_id) == session
