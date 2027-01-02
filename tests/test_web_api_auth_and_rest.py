"""TDD tests for T3: web_api fail-closed auth, REST API, Range 206, Discovery, and SPA."""

from __future__ import annotations

import json
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from compass_factory.adapters.config_loader import CascadeConfigLoader
from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.local_artifact_store import LocalArtifactStore
from compass_factory.adapters.local_live_log import JsonlLiveLogSink
from compass_factory.adapters.notifiers import JsonlFileNotifier
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.adapters.web_api import WebAppContext, WebAuthConfigError, create_web_app
from compass_factory.adapters.workflow_loader import FileWorkflowLoader
from compass_factory.core.discovery import DiscoveryService
from compass_factory.core.fsm import DEFAULT_PIPELINE_STAGES
from compass_factory.core.models import (
    AcceptanceReceipt,
    AcceptanceResult,
    ArtifactsConfig,
    CheckEvidenceItem,
    FactoryConfig,
    ModelPresetConfig,
    RiskLevel,
    RiskPolicyConfig,
    RoleRoutingConfig,
    RunRequest,
    RunResult,
    RunStatus,
    TaskStatus,
    TimeoutConfig,
    VerificationCommands,
    VerificationEvidence,
    WebConfig,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.core.registry import RunnerRegistry

TEST_TOKEN = "test-secret-token-0123456789abcdef"


class _FakeRunner:
    def __init__(self, name: str, handler) -> None:
        self.name = name
        self._handler = handler

    def run(self, request: RunRequest) -> RunResult:
        return self._handler(request)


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
    (repo_path / "app.py").write_text("print('hello')\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "Initial commit"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )


def _build_test_context(
    tmp_path: Path,
    *,
    auth_token: str | None = TEST_TOKEN,
    insecure_dev: bool = False,
    host: str = "127.0.0.1",
    cookie_secure: bool = False,
    static_dir: Path | None = None,
    runner_delay_sec: float = 0.0,
) -> tuple[WebAppContext, SqliteTaskStore, SddPipelineOrchestrator, LocalArtifactStore, Path]:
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
            "auditor": RoleRoutingConfig(runner="opencode", model="fast"),
            "discovery": RoleRoutingConfig(runner="agy", model="fast"),
        },
        stages=DEFAULT_PIPELINE_STAGES,
        timeouts=TimeoutConfig(agent_timeout_sec=30, command_timeout_sec=30),
        risk_policy=RiskPolicyConfig(auto_merge_low_risk=True, max_diff_lines=400),
        artifacts=ArtifactsConfig(root_dir=artifacts_root),
        web=WebConfig(
            host=host,
            port=8787,
            cookie_secure=cookie_secure,
            static_dir=static_dir,
            events_path=events_path,
            live_logs_dir=live_logs_dir,
            repos={"alpha": repo_path},
        ),
        presets={
            "balanced": ModelPresetConfig(
                name="balanced",
                description="Balanced",
                roles={"builder": RoleRoutingConfig(runner="opencode", model="sonnet")},
            )
        },
        model_catalog={"agy": ("fast", "pro"), "opencode": ("fast", "sonnet")},
    )

    store = SqliteTaskStore(db_path)
    store.initialize()
    worktree_mgr = GitWorktreeManager(cfg.worktree_base_dir)
    artifact_store = LocalArtifactStore(cfg.artifacts)
    live_sink = JsonlLiveLogSink(live_logs_dir)
    notifier = JsonlFileNotifier(events_path)

    def _agent_handler(req: RunRequest) -> RunResult:
        if runner_delay_sec > 0:
            time.sleep(runner_delay_sec)
        return RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output=(
                "Explored codebase cleanly.\n"
                "---DISCOVERY_BRIEF---\n"
                "Title: Implement demo endpoint\n"
                "Summary of changes.\n"
                "---END_DISCOVERY_BRIEF---"
            ),
            input_tokens=12,
            output_tokens=8,
            cost_usd=0.002,
            runner="agy",
            model=req.model,
        )

    registry = RunnerRegistry()
    registry.register("agy", _FakeRunner("agy", _agent_handler))
    registry.register("opencode", _FakeRunner("opencode", _agent_handler))
    registry.register("codex", _FakeRunner("codex", _agent_handler))

    orchestrator = SddPipelineOrchestrator(
        store=store,
        worktree_manager=worktree_mgr,
        runner_registry=registry,
        checker=SubprocessChecker(),
        notifier=notifier,
        workflow_loader=FileWorkflowLoader(),
        artifact_store=artifact_store,
        live_log_sink=live_sink,
    )
    discovery_service = DiscoveryService(
        store=store,
        orchestrator=orchestrator,
        runner_registry=registry,
        worktree_manager=worktree_mgr,
        notifier=notifier,
    )
    ctx = WebAppContext(
        config=cfg,
        config_loader=CascadeConfigLoader(),
        store=store,
        orchestrator=orchestrator,
        discovery_service=discovery_service,
        artifact_store=artifact_store,
        live_log_sink=live_sink,
        workflow_loader=FileWorkflowLoader(),
        worktree_manager=worktree_mgr,
        events_path=events_path,
        auth_token=auth_token,
        insecure_dev=insecure_dev,
    )
    return ctx, store, orchestrator, artifact_store, repo_path


def test_web_app_auth_fail_closed_cookie_and_bearer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Missing token without --insecure-dev must fail-closed
    ctx_missing, *_ = _build_test_context(tmp_path / "m1", auth_token=None, insecure_dev=False)
    with pytest.raises(WebAuthConfigError):
        create_web_app(ctx_missing)

    # Short token must fail-closed
    ctx_short, *_ = _build_test_context(tmp_path / "m2", auth_token="short", insecure_dev=False)
    with pytest.raises(WebAuthConfigError):
        create_web_app(ctx_short)

    # --insecure-dev on non-loopback host must fail-closed
    ctx_nonloop, *_ = _build_test_context(
        tmp_path / "m3", auth_token=None, insecure_dev=True, host="0.0.0.0"
    )
    with pytest.raises(WebAuthConfigError):
        create_web_app(ctx_nonloop)

    ctx, *_ = _build_test_context(tmp_path / "ok", cookie_secure=False)
    app = create_web_app(ctx)
    client = TestClient(app)

    # /api/health is public and minimal
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json() == {"status": "ok"}

    # Protected endpoints fail with 401 without auth
    assert client.get("/api/tasks").status_code == 401
    assert client.get("/api/auth/me").status_code == 401

    # Bearer token works and invalid bearer fails
    assert (
        client.get("/api/auth/me", headers={"Authorization": f"Bearer {TEST_TOKEN}"}).status_code
        == 200
    )
    assert (
        client.get("/api/auth/me", headers={"Authorization": "Bearer wrong-token"}).status_code
        == 401
    )

    # Wrong login rejected
    bad_login = client.post("/api/auth/login", json={"token": "wrong"})
    assert bad_login.status_code == 401

    # Valid login issues HttpOnly SameSite=Strict signed cookie (never raw token)
    good_login = client.post("/api/auth/login", json={"token": TEST_TOKEN})
    assert good_login.status_code == 200
    set_cookie = good_login.headers.get("set-cookie", "")
    assert "HttpOnly" in set_cookie
    assert "samesite=strict" in set_cookie.lower()
    assert TEST_TOKEN not in set_cookie

    assert client.get("/api/auth/me").status_code == 200
    assert client.get("/api/tasks").status_code == 200

    # Tampered cookie fails
    tampered_client = TestClient(app)
    tampered_client.cookies.set("compass_session", "v1.9999999999.abc.deadbeef")
    assert tampered_client.get("/api/auth/me").status_code == 401

    # Logout clears and invalidates cookie
    saved_cookie = client.cookies.get("compass_session")
    assert saved_cookie
    logout_res = client.post("/api/auth/logout")
    assert logout_res.status_code == 200
    assert client.get("/api/auth/me").status_code == 401

    # Replaying old cookie after logout must also be rejected
    replay_client = TestClient(app)
    replay_client.cookies.set("compass_session", saved_cookie)
    assert replay_client.get("/api/auth/me").status_code == 401

    # Expired cookie must be rejected
    fake_now = [time.time()]
    monkeypatch.setattr(time, "time", lambda: fake_now[0])
    ctx_exp, *_ = _build_test_context(tmp_path / "exp", cookie_secure=False)
    ctx_exp.session_ttl_sec = 60
    app_exp = create_web_app(ctx_exp)
    exp_client = TestClient(app_exp)
    assert exp_client.post("/api/auth/login", json={"token": TEST_TOKEN}).status_code == 200
    exp_cookie = exp_client.cookies.get("compass_session")
    assert exp_cookie
    assert exp_client.get("/api/auth/me").status_code == 200
    fake_now[0] += 61.0
    expired_replay = TestClient(app_exp)
    expired_replay.cookies.set("compass_session", exp_cookie)
    assert expired_replay.get("/api/auth/me").status_code == 401
    monkeypatch.undo()

    # MAJOR-2: Forged/unsigned cookies sent to /api/auth/logout must NOT bloat revocation store
    for i in range(5):
        forged_client = TestClient(app)
        forged_client.cookies.set("compass_session", f"v1.9999999999.forged{i}.deadbeef")
        assert forged_client.post("/api/auth/logout").status_code == 200
    assert client.post("/api/auth/logout").status_code == 200  # also ok without cookie

    # MAJOR-3: Unauthenticated unknown /api/* returns 401 (not 404); authenticated returns 404/405
    assert client.get("/api/does-not-exist").status_code == 401
    assert client.get("/api").status_code == 401
    auth_headers = {"Authorization": f"Bearer {TEST_TOKEN}"}
    assert client.get("/api/does-not-exist", headers=auth_headers).status_code == 404
    assert client.delete("/api/tasks", headers=auth_headers).status_code == 405


def test_web_api_rest_tasks_governance_diff_meta_metrics_and_settings(tmp_path: Path) -> None:
    ctx, store, orchestrator, artifact_store, repo_path = _build_test_context(tmp_path)
    app = create_web_app(ctx)
    client = TestClient(app)
    headers = {"Authorization": f"Bearer {TEST_TOKEN}"}

    meta = client.get("/api/meta", headers=headers)
    assert meta.status_code == 200
    meta_json = meta.json()
    assert [r["alias"] for r in meta_json["repos"]] == ["alpha"]
    assert "sdd" in [w["name"] for w in meta_json["workflows"]]
    assert "balanced" in meta_json["presets"]

    patch = client.patch(
        "/api/settings/models",
        headers=headers,
        json={
            "active_preset": "balanced",
            "role_overrides": {"spec_writer": {"runner": "opencode", "model": "sonnet"}},
        },
    )
    assert patch.status_code == 200
    assert patch.json()["active_preset"] == "balanced"
    assert patch.json()["roles"]["spec_writer"]["runner"] == "opencode"

    # Reject unknown repo alias / traversal
    assert (
        client.post(
            "/api/tasks",
            headers=headers,
            json={"repo_alias": "../etc", "title": "Bad"},
        ).status_code
        in {400, 403}
    )
    assert (
        client.post(
            "/api/tasks",
            headers=headers,
            json={"repo_alias": "unknown", "title": "Bad"},
        ).status_code
        == 403
    )

    created = client.post(
        "/api/tasks",
        headers=headers,
        json={
            "repo_alias": "alpha",
            "title": "Build REST feature",
            "workflow_name": "sdd",
            "model_preset": "balanced",
            "pause_after_spec": True,
        },
    )
    assert created.status_code == 201
    task_id = created.json()["task"]["task_id"]

    # Transition task to AWAITING_APPROVAL with evidence + diff.patch
    store.transition_task(task_id, TaskStatus.RUNNING, current_stage="risk_gate")
    evidence = VerificationEvidence(
        stage_id="check",
        checks=(CheckEvidenceItem(command="pytest", passed=True, exit_code=0, duration_sec=0.4),),
        all_checks_passed=True,
        risk_level=RiskLevel.HIGH_RISK,
        triggered_risk_rules=("diff_lines>400",),
        acceptance=AcceptanceReceipt(
            "shadow", "fail", "suite", (
                AcceptanceResult("revision", "Correct release", "fail", 0.1, "Mismatch"),
            ), "candidate",
        ),
    )
    artifact_store.save_diff_snapshot(task_id, "diff --git a/app.py b/app.py\n+print('hi')\n")
    from compass_factory.core.verification import serialize_verification_evidence

    store.save_verification_evidence(task_id, serialize_verification_evidence(evidence))
    store.transition_task(
        task_id,
        TaskStatus.AWAITING_APPROVAL,
        current_stage="spec",
        pending_decision_json=json.dumps(
            {
                "summary": "Pick approach",
                "affected_adrs": ["ADR-0001"],
                "options": ["Option A", "Option B"],
                "raw_block": "Pick approach",
            }
        ),
    )

    detail = client.get(f"/api/tasks/{task_id}", headers=headers)
    assert detail.status_code == 200
    detail_json = detail.json()
    assert detail_json["pending_decision"]["options"] == ["Option A", "Option B"]
    assert detail_json["verification_evidence"]["all_checks_passed"] is True
    acceptance = detail_json["verification_evidence"]["acceptance"]
    assert acceptance["mode"] == "shadow"
    assert acceptance["status"] == "fail"
    assert acceptance["results"][0]["id"] == "revision"
    assert any(a["path"] == "diff.patch" for a in detail_json["artifacts"])

    diff_res = client.get(f"/api/tasks/{task_id}/diff", headers=headers)
    assert diff_res.status_code == 200
    assert "+print('hi')" in diff_res.json()["diff"]

    # Decide option -> returns to QUEUED
    decide_res = client.post(
        f"/api/tasks/{task_id}/decide",
        headers=headers,
        json={"option": 2},
    )
    assert decide_res.status_code == 200
    assert decide_res.json()["task"]["status"] == "QUEUED"

    # Invalid transition on QUEUED task -> 409 Conflict
    assert (
        client.post(f"/api/tasks/{task_id}/approve", headers=headers, json={}).status_code == 409
    )

    # Move back to AWAITING_APPROVAL and test feedback + approve + cancel
    store.transition_task(task_id, TaskStatus.RUNNING, current_stage="risk_gate")
    store.transition_task(task_id, TaskStatus.AWAITING_APPROVAL, current_stage="risk_gate")
    fb_res = client.post(
        f"/api/tasks/{task_id}/feedback",
        headers=headers,
        json={"message": "Add one more test"},
    )
    assert fb_res.status_code == 200
    assert fb_res.json()["task"]["status"] == "QUEUED"

    cancel_res = client.post(
        f"/api/tasks/{task_id}/cancel",
        headers=headers,
        json={"reason": "No longer needed"},
    )
    assert cancel_res.status_code == 200
    assert cancel_res.json()["task"]["status"] == "CANCELLED"

    # Approve path completes a task at risk_gate
    task2 = orchestrator.enqueue_task(
        repo_path=repo_path, title="Approve target", config=ctx.config
    )
    store.transition_task(task2.task_id, TaskStatus.RUNNING, current_stage="risk_gate")
    store.transition_task(task2.task_id, TaskStatus.AWAITING_APPROVAL, current_stage="risk_gate")
    approve_res = client.post(
        f"/api/tasks/{task2.task_id}/approve",
        headers=headers,
        json={"note": "LGTM"},
    )
    assert approve_res.status_code == 200
    assert approve_res.json()["task"]["status"] == "COMPLETED"

    # Diff fallback from active worktree when diff.patch is not yet saved
    wt_mgr = GitWorktreeManager(ctx.config.worktree_base_dir)
    wt_info = wt_mgr.create_worktree(repo_path, "wt-diff-test")
    (wt_info.worktree_path / "app.py").write_text("print('modified')\n", encoding="utf-8")
    task3 = orchestrator.enqueue_task(repo_path=repo_path, title="WT diff", config=ctx.config)
    store.transition_task(
        task3.task_id,
        TaskStatus.RUNNING,
        current_stage="build",
        worktree_path=str(wt_info.worktree_path),
        branch_name=wt_info.branch_name,
    )
    wt_diff_res = client.get(f"/api/tasks/{task3.task_id}/diff", headers=headers)
    assert wt_diff_res.status_code == 200
    assert wt_diff_res.json()["source"] == "worktree"
    assert "+print('modified')" in wt_diff_res.json()["diff"]

    # Non-existent task -> 404
    assert client.get("/api/tasks/missing-id", headers=headers).status_code == 404

    metrics_res = client.get("/api/metrics", headers=headers)
    assert metrics_res.status_code == 200
    assert len(metrics_res.json()["metrics"]) == 1

    # MINOR-2: Atomic validation in PATCH /api/settings/models (no partial write on error)
    bad_patch = client.patch(
        "/api/settings/models",
        headers=headers,
        json={
            "active_preset": None,
            "role_overrides": {"builder": {"runner": "missing-runner", "model": "fast"}},
        },
    )
    assert bad_patch.status_code == 400
    assert store.get_runtime_setting("global", "active_preset") == json.dumps("balanced")

    # Whitespace-only title/model rejected
    assert (
        client.post(
            "/api/tasks",
            headers=headers,
            json={"repo_alias": "alpha", "title": "   "},
        ).status_code
        in {400, 422}
    )

    # MINOR-4: UnknownRunnerError in role_overrides mapped to 400 (not 404)
    bad_runner_task = client.post(
        "/api/tasks",
        headers=headers,
        json={
            "repo_alias": "alpha",
            "title": "Bad runner",
            "role_overrides": {"builder": {"runner": "unknown_runner", "model": "fast"}},
        },
    )
    assert bad_runner_task.status_code == 400


def test_web_api_artifacts_range_206_416_and_anti_traversal(tmp_path: Path) -> None:
    ctx, store, orchestrator, artifact_store, repo_path = _build_test_context(tmp_path)
    task = orchestrator.enqueue_task(repo_path=repo_path, title="Video task", config=ctx.config)

    staging = artifact_store.prepare_staging_dir(task.task_id)
    video_bytes = b"0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"  # 36 bytes
    (staging / "demo.mp4").write_bytes(video_bytes)
    (staging / "shot.png").write_bytes(b"\x89PNG\r\n\x1a\nTESTPNG")
    artifact_store.collect_media_artifacts(task.task_id, [staging])
    artifact_store.cleanup_staging_dir(task.task_id)
    # A legacy receipt can still stream its own media without hashes.
    from compass_factory.core.verification import serialize_verification_evidence

    receipt = VerificationEvidence(
        stage_id="check", artifacts=artifact_store.list_artifacts(task.task_id)
    )
    store.save_verification_evidence(task.task_id, serialize_verification_evidence(receipt))

    app = create_web_app(ctx)
    client = TestClient(app)
    headers = {"Authorization": f"Bearer {TEST_TOKEN}"}

    listing = client.get(f"/api/tasks/{task.task_id}/artifacts", headers=headers)
    assert listing.status_code == 200
    paths = [item["path"] for item in listing.json()["artifacts"]]
    assert "demo.mp4" in paths
    assert "shot.png" in paths

    full = client.get(f"/api/tasks/{task.task_id}/artifacts/demo.mp4", headers=headers)
    assert full.status_code == 200
    assert full.headers["accept-ranges"] == "bytes"
    assert full.headers["content-type"] == "video/mp4"
    assert full.content == video_bytes

    r1 = client.get(
        f"/api/tasks/{task.task_id}/artifacts/demo.mp4",
        headers={**headers, "Range": "bytes=0-15"},
    )
    assert r1.status_code == 206
    assert r1.headers["content-range"] == "bytes 0-15/36"
    assert r1.headers["content-length"] == "16"
    assert r1.content == video_bytes[:16]

    r2 = client.get(
        f"/api/tasks/{task.task_id}/artifacts/demo.mp4",
        headers={**headers, "Range": "bytes=10-"},
    )
    assert r2.status_code == 206
    assert r2.headers["content-range"] == "bytes 10-35/36"
    assert r2.content == video_bytes[10:]

    r3 = client.get(
        f"/api/tasks/{task.task_id}/artifacts/demo.mp4",
        headers={**headers, "Range": "bytes=-8"},
    )
    assert r3.status_code == 206
    assert r3.headers["content-range"] == "bytes 28-35/36"
    assert r3.content == video_bytes[-8:]

    r_bad = client.get(
        f"/api/tasks/{task.task_id}/artifacts/demo.mp4",
        headers={**headers, "Range": "bytes=100-200"},
    )
    assert r_bad.status_code == 416
    assert r_bad.headers["content-range"] == "bytes */36"

    # Encoded traversal must be blocked with 400 or 403
    trav = client.get(
        f"/api/tasks/{task.task_id}/artifacts/%2e%2e/secret.txt",
        headers=headers,
    )
    assert trav.status_code in {400, 403}

    # MINOR-1: Unicode non-ASCII digits in Range must return 416 (never 500)
    unicode_range = client.get(
        f"/api/tasks/{task.task_id}/artifacts/demo.mp4",
        headers=[
            (b"authorization", f"Bearer {TEST_TOKEN}".encode("ascii")),
            (b"range", b"bytes=0-\xb2"),
        ],
    )
    assert unicode_range.status_code == 416


def test_web_api_discovery_concurrency_409_task_ask_and_spa_fallback(tmp_path: Path) -> None:
    static_dir = tmp_path / "dist"
    static_dir.mkdir()
    (static_dir / "index.html").write_text("<html><body>SPA</body></html>", encoding="utf-8")
    (static_dir / "assets").mkdir()
    (static_dir / "assets" / "app.js").write_text("console.log('ok');", encoding="utf-8")

    # Test SPA fallback & 404 on /api/missing
    ctx, store, orchestrator, artifact_store, repo_path = _build_test_context(
        tmp_path,
        static_dir=static_dir,
        runner_delay_sec=0.25,
    )
    app = create_web_app(ctx)
    client = TestClient(app)
    headers = {"Authorization": f"Bearer {TEST_TOKEN}"}

    root_res = client.get("/")
    assert root_res.status_code == 200
    assert "SPA" in root_res.text

    spa_route = client.get("/tasks/123")
    assert spa_route.status_code == 200
    assert "SPA" in spa_route.text

    api_missing = client.get("/api/does-not-exist", headers=headers)
    assert api_missing.status_code == 404
    assert api_missing.headers["content-type"].startswith("application/json")

    # MINOR-1: Null byte in SPA path returns 400/403 (never 500)
    assert client.get("/bad%00path").status_code in {400, 403, 404}

    # Create two concurrent ACTIVE discovery sessions
    s1 = client.post(
        "/api/discovery/sessions",
        headers=headers,
        json={"repo_alias": "alpha", "initial_idea": "Thread one"},
    )
    assert s1.status_code == 201
    s1_id = s1.json()["session"]["session_id"]

    s2 = client.post(
        "/api/discovery/sessions",
        headers=headers,
        json={"repo_alias": "alpha", "initial_idea": "Thread two"},
    )
    assert s2.status_code == 201

    listing = client.get("/api/discovery/sessions", headers=headers)
    assert listing.status_code == 200
    assert len(listing.json()["sessions"]) == 2

    # Concurrent POST /messages on same session_id -> one 200, one 409 Conflict
    barrier = threading.Barrier(2)

    def _send_reply() -> int:
        barrier.wait()
        local_client = TestClient(app)
        resp = local_client.post(
            f"/api/discovery/sessions/{s1_id}/messages",
            headers=headers,
            json={"message": "Concurrent turn"},
        )
        return resp.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_send_reply)
        f2 = pool.submit(_send_reply)
        codes = sorted([f1.result(), f2.result()])
    assert codes == [200, 409]

    # Confirm session 1 enqueues task, discard session 2
    conf = client.post(
        f"/api/discovery/sessions/{s1_id}/confirm",
        headers=headers,
        json={"pause_after_spec": True, "model_preset": "balanced"},
    )
    assert conf.status_code == 200
    task_id = conf.json()["task"]["task_id"]

    s2_id = s2.json()["session"]["session_id"]
    disc = client.post(f"/api/discovery/sessions/{s2_id}/discard", headers=headers)
    assert disc.status_code == 200
    assert disc.json()["session"]["status"] == "DISCARDED"

    # /ask while QUEUED -> 409 Conflict (MAJOR-4)
    ask_queued = client.post(
        f"/api/tasks/{task_id}/ask",
        headers=headers,
        json={"question": "What is queued?"},
    )
    assert ask_queued.status_code == 409

    # /ask while RUNNING -> 409 Conflict
    store.transition_task(task_id, TaskStatus.RUNNING, current_stage="build")
    ask_running = client.post(
        f"/api/tasks/{task_id}/ask",
        headers=headers,
        json={"question": "What happened?"},
    )
    assert ask_running.status_code == 409

    # /ask while AWAITING_APPROVAL -> 200 read-only, and concurrent /ask + /feedback -> 409
    store.transition_task(task_id, TaskStatus.AWAITING_APPROVAL, current_stage="risk_gate")
    artifact_store.save_diff_snapshot(task_id, "diff --git a/app.py b/app.py\n+x=1\n")

    task_barrier = threading.Barrier(2)

    def _call_ask() -> int:
        task_barrier.wait()
        return (
            TestClient(app)
            .post(
                f"/api/tasks/{task_id}/ask",
                headers=headers,
                json={"question": "Explain the diff"},
            )
            .status_code
        )

    def _call_feedback() -> int:
        task_barrier.wait()
        return (
            TestClient(app)
            .post(
                f"/api/tasks/{task_id}/feedback",
                headers=headers,
                json={"message": "Concurrent governance mutation"},
            )
            .status_code
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_ask = pool.submit(_call_ask)
        f_fb = pool.submit(_call_feedback)
        task_codes = sorted([f_ask.result(), f_fb.result()])
    assert task_codes == [200, 409]


@pytest.mark.parametrize("model", ["gpt-6-luna", "gpt-6-luna@low", "default@xhigh"])
def test_example_codex_models_are_selectable_and_persisted_by_role(
    tmp_path: Path, model: str
) -> None:
    ctx, _, _, _, repo = _build_test_context(tmp_path)
    example = Path(__file__).resolve().parents[1] / "factory.example.yaml"
    config = CascadeConfigLoader().load(repo_path=repo, global_config_path=example)
    ctx.config = replace(ctx.config, model_catalog=config.model_catalog)
    headers = {"Authorization": f"Bearer {TEST_TOKEN}"}
    client = TestClient(create_web_app(ctx), headers=headers)

    meta = client.get("/api/meta").json()
    assert "codex" in meta["registered_runners"]
    assert meta["model_catalog"]["codex"] == ["default", "gpt-6-luna", "gpt-6-sol"]
    selection = {"runner": "codex", "model": model}
    response = client.patch(
        "/api/settings/models", json={"role_overrides": {"builder": selection}}
    )
    assert response.status_code == 200
    fresh_client = TestClient(create_web_app(ctx), headers=headers)
    roles = fresh_client.get("/api/meta").json()["effective_settings"]["roles"]
    assert roles["builder"]["runner"] == "codex"
    assert roles["builder"]["model"] == model
    assert roles["auditor"]["runner"] == "opencode"


@pytest.mark.parametrize(
    "model",
    [
        "gemini-helium-low",
        "gemini-helium-medium",
        "gemini-helium-high",
        "gemini-helium-xhigh",
    ],
)
def test_example_agy_helium_models_are_selectable_and_persisted_by_role(
    tmp_path: Path, model: str
) -> None:
    ctx, _, _, _, repo = _build_test_context(tmp_path)
    example = Path(__file__).resolve().parents[1] / "factory.example.yaml"
    config = CascadeConfigLoader().load(repo_path=repo, global_config_path=example)
    ctx.config = replace(ctx.config, model_catalog=config.model_catalog)
    headers = {"Authorization": f"Bearer {TEST_TOKEN}"}
    client = TestClient(create_web_app(ctx), headers=headers)

    meta = client.get("/api/meta").json()
    assert "agy" in meta["registered_runners"]
    assert meta["model_catalog"]["agy"] == [
        "default",
        "gemini-helium-low",
        "gemini-helium-medium",
        "gemini-helium-high",
        "gemini-helium-xhigh",
    ]
    selection = {"runner": "agy", "model": model}
    response = client.patch(
        "/api/settings/models", json={"role_overrides": {"builder": selection}}
    )
    assert response.status_code == 200
    fresh_client = TestClient(create_web_app(ctx), headers=headers)
    roles = fresh_client.get("/api/meta").json()["effective_settings"]["roles"]
    assert roles["builder"]["runner"] == "agy"
    assert roles["builder"]["model"] == model
    assert roles["auditor"]["runner"] == "opencode"


def test_receipt_binds_exact_bytes_version_attempt_and_live_candidate(tmp_path: Path) -> None:
    from hashlib import sha256

    from compass_factory.core.verification import serialize_verification_evidence

    ctx, store, orch, files, repo = _build_test_context(tmp_path)
    tid = orch.enqueue_task(repo, "Two attempts", ctx.config).task_id
    store.transition_task(tid, TaskStatus.RUNNING)
    store.update_task_progress(tid, worktree_path=str(repo))
    staging = files.prepare_staging_dir(tid)
    (staging / "same.png").write_bytes(b"second")
    media, = files.collect_media_artifacts(tid, [staging])
    receipt = VerificationEvidence(
        stage_id="verify", attempt=2, candidate_digest=ctx.worktree_manager.candidate_digest(repo),
        artifacts=(replace(media, stage_id="verify", attempt=2),),
    )
    store.save_verification_evidence(tid, serialize_verification_evidence(receipt))
    path = files.resolve_artifact_path(tid, "same.png")
    path.with_name("loose.png").write_bytes(b"orphan")
    api = TestClient(create_web_app(ctx), headers={"Authorization": f"Bearer {TEST_TOKEN}"})
    detail = f"/api/tasks/{tid}"
    url = f"{detail}/artifacts/same.png"
    digest = sha256(b"second").hexdigest()
    version = f"{url}?v={digest}"
    assert api.get(detail).json()["evidence_stale"] is False
    assert [a["url"] for a in api.get(f"{detail}/artifacts").json()["artifacts"]] == [version]
    assert api.get(f"{detail}/artifacts/loose.png").status_code == 404
    assert api.get(f"{url}?v={sha256(b'first!').hexdigest()}").status_code == 409
    response = api.get(version)
    assert response.content == b"second"
    assert response.headers["etag"] == f'"{digest}"'
    assert response.headers["cache-control"] == "private, no-cache"
    headers = {"If-None-Match": response.headers["etag"]}
    assert api.get(version, headers=headers).status_code == 304
    partial = api.get(version, headers={"Range": "bytes=1-3"})
    assert partial.status_code == 206 and partial.content == b"eco"
    assert partial.headers["etag"] == response.headers["etag"]

    path.write_bytes(b"first!")
    for request_headers in ({}, headers, {"Range": "bytes=0-1"}):
        assert api.get(version, headers=request_headers).status_code == 409
    assert api.get(url).status_code == 409
    assert api.get(detail).json()["evidence_stale"] is True
    path.write_bytes(b"second")
    assert api.get(detail).json()["evidence_stale"] is False
    (repo / "untracked.txt").write_text("New source")
    assert api.get(detail).json()["evidence_stale"] is True
    assert api.get(version).status_code == 409
    (repo / "untracked.txt").unlink()
    store.save_verification_evidence(tid, serialize_verification_evidence(
        replace(receipt, attempt=3)
    ))
    assert api.get(version).status_code == 409

    # A completed task keeps its checked identity after the terminal worktree is pruned.
    store.save_verification_evidence(tid, serialize_verification_evidence(receipt))
    store.update_task_progress(tid, worktree_path=str(tmp_path / "pruned"))
    assert api.get(version).status_code == 409
    store.transition_task(tid, TaskStatus.COMPLETED)
    assert api.get(version).content == b"second"
    assert api.get(detail).json()["verification_evidence"]["candidate_digest"] == (
        receipt.candidate_digest
    )


def test_meta_uses_configured_stages_and_keeps_builtin_aliases_separate(tmp_path: Path) -> None:
    ctx, _, _, _, repo = _build_test_context(tmp_path)
    (repo / "factory.yaml").write_text(
        "workflow: odd\nstage_overrides:\n  review: {refuter_role: null}\n"
    )
    client = TestClient(create_web_app(ctx))
    meta = client.get("/api/meta", headers={"Authorization": f"Bearer {TEST_TOKEN}"}).json()
    assert [w["name"] for w in meta["workflows"]] == ["sdd", "odd"]
    active = meta["workflows"][1]["stages"]
    assert next(s for s in active if s["id"] == "review")["refuter_role"] is None
    legacy = meta["legacy_workflows"]["compass-odd"]["stages"]
    assert next(s for s in legacy if s["id"] == "review")["refuter_role"] == "refuter"


def test_meta_uses_same_repo_workflow_as_launch(tmp_path: Path) -> None:
    ctx, _, _, _, repo = _build_test_context(tmp_path)
    other = tmp_path / "other"
    (other / "workflows").mkdir(parents=True)
    (other / "workflows" / "odd.yaml").write_text(
        "name: odd\nstages:\n  - {id: repo_stage, kind: agent, role: builder}\n"
    )
    (other / "factory.yaml").write_text("workflow: odd\n")
    (repo / "factory.yaml").write_text(
        "workflow: odd\nstage_overrides:\n  review: {refuter_role: null}\n"
    )
    web = replace(ctx.config.web, repos={"alpha": repo, "beta": other})
    config = replace(
        ctx.config, workflow="odd", stages=ctx.workflow_loader.load("odd").stages, web=web
    )
    client = TestClient(create_web_app(replace(ctx, config=config)))
    headers = {"Authorization": f"Bearer {TEST_TOKEN}"}
    meta = client.get("/api/meta", headers=headers).json()
    for alias, expected in (("alpha", "explore"), ("beta", "repo_stage")):
        local = meta["repo_workflows"].get(alias, meta)
        odd = next(w for w in local["workflows"] if w["name"] == "odd")
        assert not any(stage["refuter_role"] for stage in odd["stages"])
        assert local["default_workflow"] == "odd"
        assert odd["stages"][0]["id"] == expected
        task = client.post(
            "/api/tasks", headers=headers, json={"repo_alias": alias, "title": "test"}
        ).json()["task"]
        assert task["current_stage"] == expected


def test_task_detail_projects_criterion_results_without_rewriting_receipt(tmp_path):
    from compass_factory.core.models import (
        AcceptanceCriterion,
        AcceptanceReceipt,
        AcceptanceResult,
        CriteriaContract,
        CriterionTest,
        VerificationVehicleKind,
    )
    from compass_factory.core.verification import serialize_verification_evidence

    ctx, store, orch, _, repo = _build_test_context(tmp_path)
    tid = orch.enqueue_task(repo, "Criterios", ctx.config).task_id
    store.transition_task(tid, TaskStatus.RUNNING)
    store.update_task_progress(tid, worktree_path=str(repo))
    api = TestClient(create_web_app(ctx), headers={"Authorization": f"Bearer {TEST_TOKEN}"})
    url = f"/api/tasks/{tid}"
    receipt = VerificationEvidence(
        stage_id="verify", attempt=2, candidate_digest=ctx.worktree_manager.candidate_digest(repo)
    )

    def save(value):
        raw = serialize_verification_evidence(value)
        store.save_verification_evidence(tid, raw)
        data = api.get(url).json()
        assert store.get_task(tid).verification_evidence_json == raw
        assert "criterion_evidence" not in data["verification_evidence"]
        return data["criterion_evidence"]

    assert save(receipt) is None
    empty = CriteriaContract(
        pending_coverage=("Falta móvil",),
        validation_issues=("CA-3: Missing verification vehicle.",),
    )
    gap = save(replace(receipt, criteria=empty))
    assert gap["items"] == [] and gap["pending_coverage"] == ["Falta móvil"]
    assert gap["validation_issues"] == ["CA-3: Missing verification vehicle."]
    assert gap["rejected_ids"] == ["CA-3"]

    py = "tests/test_a.py::test_two"
    web = "web/tests/e2e/chat.spec.ts::Filtro > oculta un proyecto"
    first = AcceptanceCriterion(
        "CA-1", "Guardar", VerificationVehicleKind.EXISTING_TEST, "existing-test", target=py
    )
    second = replace(first, id="CA-2", criterion="Ocultar", target=web)
    checked = replace(
        receipt,
        criteria=CriteriaContract(criteria=(first, second)),
        criterion_tests=(
            CriterionTest(py, "pass"),
            CriterionTest(web, "pass", "desktop"),
            CriterionTest(web, "fail", "mobile"),
        ),
    )
    view = save(checked)
    assert view["candidate_digest"] == receipt.candidate_digest and view["attempt"] == 2
    failed, passed = view["items"]
    assert (failed["criterion_id"], failed["criterion"], failed["state"]) == (
        "CA-2",
        "Ocultar",
        "fail",
    )
    assert failed["test"] == web and failed["projects"] == [["desktop", "PASS"], ["mobile", "FAIL"]]
    assert passed["state"] == "pass"
    scenario = AcceptanceCriterion(
        "CA-3", "Prueba", VerificationVehicleKind.INVARIANT, "invariant:save", invariant_id="save"
    )
    acceptance = AcceptanceReceipt(
        "shadow",
        "pass",
        "a" * 64,
        (AcceptanceResult("save", "Prueba", "pass", 0.1, ""),),
        candidate=receipt.candidate_digest,
    )
    consolidated = replace(
        checked,
        checked_digest="b" * 64,
        acceptance=acceptance,
        criteria=CriteriaContract(criteria=(first, scenario)),
    )
    test_row, scenario_row = save(consolidated)["items"]
    assert test_row["checked_digest"] == "b" * 64
    assert scenario_row["checked_digest"] == receipt.candidate_digest
    broken, linked = save(replace(consolidated, checked_digest={"bad": "data"}))["items"]
    assert broken["checked_digest"] is None and broken["state"] != "pass"
    assert linked["checked_digest"] == receipt.candidate_digest
    save(checked)
    (repo / "changed.py").write_text("changed")
    stale = api.get(url).json()
    assert stale["evidence_stale"] is True
    assert {item["state"] for item in stale["criterion_evidence"]["items"]} == {"expired"}
    assert all(not item["projects"] for item in stale["criterion_evidence"]["items"])
