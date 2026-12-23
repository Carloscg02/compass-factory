"""TDD tests for Task 4: Web API /api/backlog/*, Discovery save/split, and SSE (CA-8)."""

from __future__ import annotations

import json
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi.testclient import TestClient

from compass_factory.adapters.config_loader import CascadeConfigLoader
from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.local_artifact_store import LocalArtifactStore
from compass_factory.adapters.local_live_log import JsonlLiveLogSink
from compass_factory.adapters.notifiers import JsonlFileNotifier, TelegramNotifier
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.adapters.web_api import WebAppContext, create_web_app
from compass_factory.adapters.workflow_loader import FileWorkflowLoader
from compass_factory.core.backlog import BacklogService
from compass_factory.core.discovery import DiscoveryService
from compass_factory.core.fsm import DEFAULT_PIPELINE_STAGES
from compass_factory.core.models import (
    ArtifactsConfig,
    BacklogItemKind,
    BacklogItemStatus,
    DiscoveryStatus,
    FactoryConfig,
    ModelPresetConfig,
    NotificationEvent,
    RiskPolicyConfig,
    RoleRoutingConfig,
    RunRequest,
    RunResult,
    RunStatus,
    TaskStatus,
    TimeoutConfig,
    VerificationCommands,
    WebConfig,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.core.registry import RunnerRegistry

TEST_TOKEN = "test-secret-token-0123456789abcdef"


class _FakeRunner:
    def __init__(self, handler) -> None:
        self.name = "agy"
        self._handler = handler

    def run(self, request: RunRequest) -> RunResult:
        return self._handler(request)


class _RecordingTelegramClient:
    def __init__(self) -> None:
        self.messages: list[tuple[int, str]] = []

    def send_message(self, chat_id: int, text: str, reply_markup=None) -> int:
        _ = reply_markup
        self.messages.append((chat_id, text))
        return len(self.messages)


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
    (repo_path / "app.py").write_text("print('ok')\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "Initial commit"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )


def _build_app(
    tmp_path: Path,
    *,
    runner_handler=None,
) -> tuple[TestClient, Path, Path]:
    repo_path = tmp_path / "repo-alpha"
    _init_git_repo(repo_path)

    state_dir = tmp_path / "state"
    db_path = state_dir / "factory.db"
    events_path = state_dir / "events.jsonl"
    live_logs_dir = state_dir / "live_logs"
    artifacts_root = state_dir / "artifacts"

    cfg = FactoryConfig(
        db_path=db_path,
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
        artifacts=ArtifactsConfig(root_dir=artifacts_root),
        web=WebConfig(
            host="127.0.0.1",
            port=8787,
            cookie_secure=False,
            events_path=events_path,
            live_logs_dir=live_logs_dir,
            repos={"alpha": repo_path},
        ),
        active_preset="balanced",
        presets={
            "balanced": ModelPresetConfig(
                name="balanced",
                description="Balanced",
                roles={"builder": RoleRoutingConfig(runner="agy", model="pro")},
            )
        },
    )

    store = SqliteTaskStore(db_path)
    store.initialize()
    notifier = JsonlFileNotifier(events_path)
    registry = RunnerRegistry()
    default_handler = runner_handler or (
        lambda req: RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output=(
                "Propongo este enfoque.\n"
                "---DISCOVERY_BRIEF---\n"
                "Title: Feature Brief\n"
                "Detalle acordado en Discovery.\n"
                "---END_DISCOVERY_BRIEF---"
            ),
            runner="agy",
            model=req.model,
        )
    )
    registry.register("agy", _FakeRunner(default_handler))
    worktree_mgr = GitWorktreeManager(cfg.worktree_base_dir)
    orchestrator = SddPipelineOrchestrator(
        store=store,
        worktree_manager=worktree_mgr,
        runner_registry=registry,
        checker=SubprocessChecker(),
        notifier=notifier,
        workflow_loader=FileWorkflowLoader(),
    )
    discovery = DiscoveryService(
        store=store,
        orchestrator=orchestrator,
        runner_registry=registry,
        notifier=notifier,
    )
    backlog = BacklogService(
        store=store,
        orchestrator=orchestrator,
        discovery_service=discovery,
        notifier=notifier,
    )
    ctx = WebAppContext(
        config=cfg,
        config_loader=CascadeConfigLoader(),
        store=store,
        orchestrator=orchestrator,
        discovery_service=discovery,
        backlog_service=backlog,
        artifact_store=LocalArtifactStore(cfg.artifacts),
        live_log_sink=JsonlLiveLogSink(live_logs_dir),
        workflow_loader=FileWorkflowLoader(),
        worktree_manager=worktree_mgr,
        events_path=events_path,
        auth_token=TEST_TOKEN,
    )
    app = create_web_app(ctx, sse_poll_interval_sec=0.05, sse_max_events=5)
    return TestClient(app), repo_path, events_path


def test_backlog_endpoints_require_auth_fail_closed(tmp_path: Path) -> None:
    client, _, _ = _build_app(tmp_path)
    for method, path in [
        ("GET", "/api/backlog"),
        ("POST", "/api/backlog"),
        ("GET", "/api/backlog/bl-123"),
        ("PATCH", "/api/backlog/bl-123"),
        ("DELETE", "/api/backlog/bl-123"),
        ("POST", "/api/backlog/bl-123/discuss"),
        ("POST", "/api/backlog/bl-123/launch"),
        ("POST", "/api/backlog/import"),
        ("POST", "/api/discovery/sessions/disc-1/save-backlog"),
        ("POST", "/api/discovery/sessions/disc-1/apply-split"),
    ]:
        resp = client.request(method, path)
        assert resp.status_code == 401, f"{method} {path} returned {resp.status_code}"


def test_backlog_crud_discuss_launch_import_and_sse_event(tmp_path: Path) -> None:
    client, repo_path, events_path = _build_app(tmp_path)
    headers = {"Authorization": f"Bearer {TEST_TOKEN}"}

    # 1. Create phase & child feature
    r_phase = client.post(
        "/api/backlog",
        headers=headers,
        json={
            "repo_alias": "alpha",
            "title": "Fase X",
            "kind": "phase",
            "priority": "P1",
            "summary": "Fase padre",
        },
    )
    assert r_phase.status_code == 201, r_phase.text
    phase_id = r_phase.json()["item"]["item_id"]

    r_feat = client.post(
        "/api/backlog",
        headers=headers,
        json={
            "repo_alias": "alpha",
            "title": "Spec X1",
            "kind": "feature",
            "parent_id": phase_id,
            "priority": "P0",
            "summary": "Primera spec",
            "details_md": "- Criterio A",
        },
    )
    assert r_feat.status_code == 201, r_feat.text
    feat_id = r_feat.json()["item"]["item_id"]

    # 2. List & detail
    r_list = client.get("/api/backlog?repo=alpha", headers=headers)
    assert r_list.status_code == 200
    items = r_list.json()["items"]
    assert len(items) == 2
    assert "task_status" in items[0]
    assert "discovery_status" in items[0]

    r_phase_detail = client.get(f"/api/backlog/{phase_id}", headers=headers)
    assert r_phase_detail.status_code == 200
    assert len(r_phase_detail.json()["children"]) == 1
    assert r_phase_detail.json()["children"][0]["item_id"] == feat_id

    # 3. Patch feature
    r_patch = client.patch(
        f"/api/backlog/{feat_id}",
        headers=headers,
        json={"summary": "Primera spec actualizada", "priority": "P1"},
    )
    assert r_patch.status_code == 200
    assert r_patch.json()["item"]["summary"] == "Primera spec actualizada"
    assert r_patch.json()["item"]["priority"] == "P1"

    # 4. Discuss in Discovery
    r_discuss = client.post(f"/api/backlog/{feat_id}/discuss", headers=headers)
    assert r_discuss.status_code == 200, r_discuss.text
    discuss_data = r_discuss.json()
    assert discuss_data["item"]["status"] == "IN_DISCOVERY"
    assert discuss_data["item"]["discovery_status"] == "ACTIVE"
    assert discuss_data["session"]["backlog_item_id"] == feat_id

    # 5. Launch feature to factory with workflow/preset/overrides/pause
    r_launch = client.post(
        f"/api/backlog/{feat_id}/launch",
        headers=headers,
        json={
            "workflow_name": "sdd",
            "model_preset": "balanced",
            "role_overrides": {"spec_writer": {"runner": "agy", "model": "pro"}},
            "pause_after_spec": True,
        },
    )
    assert r_launch.status_code == 200, r_launch.text
    launch_data = r_launch.json()
    assert launch_data["item"]["status"] == "QUEUED"
    assert launch_data["item"]["task_status"] == "QUEUED"
    assert launch_data["task"]["pause_after_spec"] is True
    assert launch_data["task"]["model_preset"] == "balanced"

    # 6. Import docs/brain/backlog.md
    (repo_path / "docs" / "brain").mkdir(parents=True, exist_ok=True)
    (repo_path / "docs" / "brain" / "backlog.md").write_text(
        "## Standalone Features\n\n### [P2] Imported via API [OPEN]\nDetalle importado.\n",
        encoding="utf-8",
    )
    r_import = client.post(
        "/api/backlog/import",
        headers=headers,
        json={"repo_alias": "alpha"},
    )
    assert r_import.status_code == 200, r_import.text
    assert r_import.json()["created"] == 1

    # 7. Delete standalone imported item
    imported_id = r_import.json()["items"][0]["item_id"]
    r_del = client.delete(f"/api/backlog/{imported_id}", headers=headers)
    assert r_del.status_code == 200
    assert r_del.json()["deleted_count"] == 1

    # 8. Verify backlog_updated emitted to events.jsonl and ignored by TelegramNotifier
    lines = [json.loads(line) for line in events_path.read_text(encoding="utf-8").splitlines()]
    backlog_events = [e for e in lines if e["event_type"] == "backlog_updated"]
    assert len(backlog_events) >= 4

    tg_client = _RecordingTelegramClient()
    tg_notifier = TelegramNotifier(tg_client, [12345])  # type: ignore[arg-type]
    tg_notifier.notify(
        NotificationEvent(
            event_type="backlog_updated",
            task_id=feat_id,
            repo_path=str(repo_path),
            title="Spec X1",
            status=TaskStatus.QUEUED,
            stage_id="backlog:updated",
            total_cost_usd=0.0,
            message="updated",
            created_at="2026-12-12T00:00:00+00:00",
        )
    )
    assert tg_client.messages == []


def test_confirmed_backlog_task_remains_available_after_failure(tmp_path: Path) -> None:
    client, _, events_path = _build_app(tmp_path)
    headers = {"Authorization": f"Bearer {TEST_TOKEN}"}
    created = client.post(
        "/api/backlog", headers=headers, json={"repo_alias": "alpha", "title": "Spec vinculada"}
    )
    assert created.status_code == 201
    item_id = created.json()["item"]["item_id"]
    discussed = client.post(f"/api/backlog/{item_id}/discuss", headers=headers)
    assert discussed.status_code == 200
    session_id = discussed.json()["session"]["session_id"]
    confirm_url = f"/api/discovery/sessions/{session_id}/confirm"
    first = client.post(confirm_url, headers=headers, json={"pause_after_spec": True})
    assert first.status_code == 200, first.text
    task_id = first.json()["task"]["task_id"]
    repeated = client.post(confirm_url, headers=headers, json={"pause_after_spec": True})
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["task"]["task_id"] == task_id

    store = SqliteTaskStore(events_path.parent / "factory.db")
    assert [task.task_id for task in store.list_tasks()] == [task_id]
    store.transition_task(
        task_id, TaskStatus.FAILED, current_stage="spec", error="Fallo recuperable"
    )
    detail = client.get(f"/api/backlog/{item_id}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["item"]["task_id"] == task_id
    assert detail.json()["item"]["task_status"] == "FAILED"
    task = client.get(f"/api/tasks/{task_id}", headers=headers)
    assert task.status_code == 200
    assert task.json()["task"]["status"] == "FAILED"
    assert task.json()["backlog_item_id"] == item_id


def test_discovery_save_backlog_apply_split_and_discuss_conflict_guard(tmp_path: Path) -> None:
    started = threading.Event()
    release = threading.Event()

    def _slow_split_handler(req: RunRequest) -> RunResult:
        _ = req
        started.set()
        release.wait(timeout=2.0)
        return RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output=(
                "Propongo 2 specs.\n"
                "---DISCOVERY_BRIEF---\n"
                "Title: Split Phase\n"
                "Brief de fase.\n"
                "---END_DISCOVERY_BRIEF---\n"
                "---BACKLOG_SPLIT---\n"
                "- title: \"Child Spec 1\"\n"
                "  priority: P1\n"
                "  summary: First\n"
                "  details_md: Details 1\n"
                "- title: \"Child Spec 2\"\n"
                "  priority: P2\n"
                "  summary: Second\n"
                "  details_md: Details 2\n"
                "---END_BACKLOG_SPLIT---"
            ),
            runner="agy",
            model="fast",
        )

    client, _, _ = _build_app(tmp_path, runner_handler=_slow_split_handler)
    headers = {"Authorization": f"Bearer {TEST_TOKEN}"}

    # Free discovery -> save-backlog
    with ThreadPoolExecutor(max_workers=1) as pool:
        fut = pool.submit(
            lambda: client.post(
                "/api/discovery/sessions",
                headers=headers,
                json={"repo_alias": "alpha", "initial_idea": "Build split phase"},
            )
        )
        assert started.wait(timeout=2.0)
        release.set()
        r_disc = fut.result(timeout=5.0)

    assert r_disc.status_code == 201, r_disc.text
    session_data = r_disc.json()["session"]
    session_id = session_data["session_id"]
    assert len(session_data["latest_split"]) == 2
    assert session_data["latest_split"][0]["title"] == "Child Spec 1"

    r_save = client.post(
        f"/api/discovery/sessions/{session_id}/save-backlog",
        headers=headers,
        json={"kind": "phase", "priority": "P1"},
    )
    assert r_save.status_code == 200, r_save.text
    phase_id = r_save.json()["item"]["item_id"]
    assert r_save.json()["item"]["kind"] == "phase"
    assert r_save.json()["session"]["backlog_item_id"] == phase_id

    # Apply split on saved phase
    r_apply = client.post(
        f"/api/discovery/sessions/{session_id}/apply-split",
        headers=headers,
        json={"phase_item_id": phase_id},
    )
    assert r_apply.status_code == 200, r_apply.text
    assert len(r_apply.json()["items"]) == 2
    assert r_apply.json()["items"][0]["parent_id"] == phase_id

    # Concurrent guard 409 on /discuss
    started.clear()
    release.clear()
    r_new_feat = client.post(
        "/api/backlog",
        headers=headers,
        json={"repo_alias": "alpha", "title": "Concurrent feature"},
    )
    cfeat_id = r_new_feat.json()["item"]["item_id"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(
            lambda: client.post(f"/api/backlog/{cfeat_id}/discuss", headers=headers)
        )
        assert started.wait(timeout=2.0)
        second = client.post(f"/api/backlog/{cfeat_id}/discuss", headers=headers)
        assert second.status_code == 409
        time.sleep(0.05)
        release.set()
        first_resp = first.result(timeout=5.0)
        assert first_resp.status_code == 200


def test_web_api_backlog_import_refreshes_existing_items_and_guards_active_status(
    tmp_path: Path,
) -> None:
    client, repo_path, _ = _build_app(tmp_path)
    headers = {"Authorization": f"Bearer {TEST_TOKEN}"}

    (repo_path / "docs" / "brain").mkdir(parents=True, exist_ok=True)
    backlog_md = repo_path / "docs" / "brain" / "backlog.md"
    backlog_md.write_text(
        (
            "# Backlog — alpha\n\n"
            "## Phase: Fase API [P1] [OPEN]\n"
            "<!-- key: phase-api -->\n"
            "Resumen.\n\n"
            "## Standalone Features\n\n"
            "### [P2] Item Editable [OPEN]\n"
            "<!-- key: item-editable -->\n"
            "Detalle v1.\n\n"
            "### [P1] Item Activo [OPEN]\n"
            "<!-- key: item-activo -->\n"
            "En cola.\n"
        ),
        encoding="utf-8",
    )

    r_first = client.post("/api/backlog/import", headers=headers, json={"repo_alias": "alpha"})
    assert r_first.status_code == 200, r_first.text
    assert r_first.json()["created"] == 3
    assert r_first.json()["updated"] == 0

    listed = client.get("/api/backlog?repo=alpha", headers=headers).json()["items"]
    by_key = {item["source_key"]: item for item in listed}
    editable_id = by_key["item-editable"]["item_id"]
    active_id = by_key["item-activo"]["item_id"]
    phase_id = by_key["phase-api"]["item_id"]

    # Launch active_id so it is QUEUED with an active task
    r_launch = client.post(f"/api/backlog/{active_id}/launch", headers=headers, json={})
    assert r_launch.status_code == 200, r_launch.text
    active_task_id = r_launch.json()["item"]["task_id"]

    # Update markdown: move item-editable under phase-api, update fields & mark both [DONE]
    backlog_md.write_text(
        (
            "# Backlog — alpha\n\n"
            "## Phase: Fase API [P1] [OPEN]\n"
            "<!-- key: phase-api -->\n"
            "Resumen.\n\n"
            "### [P0] Item Editable v2 [DONE]\n"
            "<!-- key: item-editable -->\n"
            "Detalle v2.\n\n"
            "## Standalone Features\n\n"
            "### [P1] Item Activo Renombrado [DONE]\n"
            "<!-- key: item-activo -->\n"
            "En cola.\n"
        ),
        encoding="utf-8",
    )

    r_second = client.post("/api/backlog/import", headers=headers, json={"repo_alias": "alpha"})
    assert r_second.status_code == 200, r_second.text
    payload = r_second.json()
    assert payload["created"] == 0
    assert payload["updated"] == 2
    assert payload["skipped_existing"] == 1

    listed_after = client.get("/api/backlog?repo=alpha", headers=headers).json()["items"]
    assert len(listed_after) == 3
    after_by_key = {item["source_key"]: item for item in listed_after}

    assert after_by_key["item-editable"]["item_id"] == editable_id
    assert after_by_key["item-editable"]["title"] == "Item Editable v2"
    assert after_by_key["item-editable"]["details_md"] == "Detalle v2."
    assert after_by_key["item-editable"]["priority"] == "P0"
    assert after_by_key["item-editable"]["parent_id"] == phase_id
    assert after_by_key["item-editable"]["status"] == "DONE"

    assert after_by_key["item-activo"]["item_id"] == active_id
    assert after_by_key["item-activo"]["task_id"] == active_task_id
    assert after_by_key["item-activo"]["title"] == "Item Activo Renombrado"
    assert after_by_key["item-activo"]["status"] == "QUEUED"


def test_phase_discovery_exposes_kind_and_rejects_confirm(tmp_path: Path) -> None:
    client, _, events_path = _build_app(tmp_path)
    headers = {"Authorization": f"Bearer {TEST_TOKEN}"}

    created = client.post(
        "/api/backlog",
        headers=headers,
        json={"repo_alias": "alpha", "title": "Fase 3 · Autonomía", "kind": "phase"},
    )
    assert created.status_code == 201, created.text
    phase_id = created.json()["item"]["item_id"]

    discussed = client.post(f"/api/backlog/{phase_id}/discuss", headers=headers)
    assert discussed.status_code == 200, discussed.text
    session = discussed.json()["session"]
    assert session["backlog_item_kind"] == "phase"
    session_id = session["session_id"]

    fetched = client.get(f"/api/discovery/sessions/{session_id}", headers=headers)
    assert fetched.status_code == 200
    assert fetched.json()["session"]["backlog_item_kind"] == "phase"

    listed = client.get("/api/discovery/sessions", headers=headers)
    assert listed.status_code == 200
    listed_match = next(s for s in listed.json()["sessions"] if s["session_id"] == session_id)
    assert listed_match["backlog_item_kind"] == "phase"

    confirm = client.post(
        f"/api/discovery/sessions/{session_id}/confirm", headers=headers, json={}
    )
    assert confirm.status_code == 400, confirm.text
    store = SqliteTaskStore(events_path.parent / "factory.db")
    assert store.list_tasks() == []


def test_historical_confirmed_sessions_remain_readable_and_block_confirm(tmp_path: Path) -> None:
    client, repo_path, events_path = _build_app(tmp_path)
    headers = {"Authorization": f"Bearer {TEST_TOKEN}"}
    store = SqliteTaskStore(events_path.parent / "factory.db")

    # Historical unlinked feature confirmation
    item = store.create_backlog_item(
        "bl-hist-feat",
        "alpha",
        str(repo_path),
        "Hist Feature",
        status=BacklogItemStatus.IN_DISCOVERY,
    )
    t1 = store.create_task("task-hist-1", str(repo_path), "Hist Feature")
    store.create_discovery_session(
        "disc-hist-1", 1, "alpha", str(repo_path), "Idea", backlog_item_id=item.item_id
    )
    store.update_backlog_item(item.item_id, discovery_session_id="disc-hist-1")
    store.complete_discovery_session(
        "disc-hist-1", DiscoveryStatus.CONFIRMED, created_task_id=t1.task_id
    )

    # Historical phase confirmation
    phase = store.create_backlog_item(
        "bl-hist-phase", "alpha", str(repo_path), "Hist Phase", kind=BacklogItemKind.PHASE
    )
    t2 = store.create_task("task-hist-2", str(repo_path), "Hist Phase")
    store.create_discovery_session(
        "disc-hist-2", 2, "alpha", str(repo_path), "Phase Idea", backlog_item_id=phase.item_id
    )
    store.complete_discovery_session(
        "disc-hist-2", DiscoveryStatus.CONFIRMED, created_task_id=t2.task_id
    )

    # Historical confirmation with deleted backlog item
    t3 = store.create_task("task-hist-3", str(repo_path), "Deleted Item")
    store.create_discovery_session(
        "disc-hist-3", 3, "alpha", str(repo_path), "Gone Idea", backlog_item_id="bl-deleted"
    )
    store.complete_discovery_session(
        "disc-hist-3", DiscoveryStatus.CONFIRMED, created_task_id=t3.task_id
    )

    listed = client.get("/api/discovery/sessions?status=CONFIRMED", headers=headers)
    assert listed.status_code == 200
    by_id = {s["session_id"]: s for s in listed.json()["sessions"]}
    assert by_id["disc-hist-1"]["created_task_id"] == "task-hist-1"
    assert by_id["disc-hist-1"]["backlog_item_kind"] == "feature"
    assert by_id["disc-hist-2"]["created_task_id"] == "task-hist-2"
    assert by_id["disc-hist-2"]["backlog_item_kind"] == "phase"
    assert by_id["disc-hist-3"]["created_task_id"] == "task-hist-3"
    assert by_id["disc-hist-3"]["backlog_item_kind"] is None

    for sid in ("disc-hist-1", "disc-hist-2", "disc-hist-3"):
        detail = client.get(f"/api/discovery/sessions/{sid}", headers=headers)
        assert detail.status_code == 200
        confirm = client.post(
            f"/api/discovery/sessions/{sid}/confirm", headers=headers, json={}
        )
        assert confirm.status_code == 409, f"{sid}: {confirm.text}"
    assert len(store.list_tasks()) == 3


def test_api_backlog_import_reports_conflicts_and_hides_internal_base_fields(
    tmp_path: Path,
) -> None:
    client, repo_path, _ = _build_app(tmp_path)
    headers = {"Authorization": f"Bearer {TEST_TOKEN}"}
    backlog_md = repo_path / "docs" / "brain" / "backlog.md"
    backlog_md.parent.mkdir(parents=True, exist_ok=True)
    backlog_md.write_text(
        "# Backlog — alpha\n\n## Standalone Features\n\n"
        "### [P2] API Conflict Base [OPEN]\n<!-- key: api-conflict -->\nBase text.\n",
        encoding="utf-8",
    )

    first = client.post("/api/backlog/import", headers=headers, json={"repo_alias": "alpha"})
    assert first.status_code == 200, first.text
    item = first.json()["items"][0]
    assert "import_base_title" not in item
    assert "import_base_details_md" not in item
    assert "import_base_priority" not in item
    item_id = item["item_id"]

    patched = client.patch(
        f"/api/backlog/{item_id}",
        headers=headers,
        json={"details_md": "Local kband text."},
    )
    assert patched.status_code == 200, patched.text
    backlog_md.write_text(
        "# Backlog — alpha\n\n## Standalone Features\n\n"
        "### [P2] API Conflict Base [OPEN]\n<!-- key: api-conflict -->\nMarkdown changed text.\n",
        encoding="utf-8",
    )

    second = client.post("/api/backlog/import", headers=headers, json={"repo_alias": "alpha"})
    assert second.status_code == 200, second.text
    payload = second.json()
    assert payload["updated"] == 0
    assert payload["conflicted"] == 1
    assert payload["conflicts"] == [
        {
            "item_id": item_id,
            "source_key": "api-conflict",
            "title": "API Conflict Base",
            "fields": ["details_md"],
        }
    ]
    detail = client.get(f"/api/backlog/{item_id}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["item"]["details_md"] == "Local kband text."
    assert "import_base_details_md" not in detail.json()["item"]
