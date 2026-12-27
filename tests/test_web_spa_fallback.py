"""Tests for T2 Part A: serve_spa 404/405 preservation, static files, and anti-traversal."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from compass_factory.adapters.config_loader import CascadeConfigLoader
from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.local_artifact_store import LocalArtifactStore
from compass_factory.adapters.local_live_log import JsonlLiveLogSink
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.adapters.web_api import WebAppContext, create_web_app
from compass_factory.adapters.workflow_loader import FileWorkflowLoader
from compass_factory.core.discovery import DiscoveryService
from compass_factory.core.fsm import DEFAULT_PIPELINE_STAGES
from compass_factory.core.models import (
    ArtifactsConfig,
    FactoryConfig,
    RiskPolicyConfig,
    RoleRoutingConfig,
    TimeoutConfig,
    VerificationCommands,
    WebConfig,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.core.registry import RunnerRegistry

TEST_TOKEN = "spa-test-secret-token-0123456789"


def _build_spa_client(tmp_path: Path, *, with_assets: bool = True) -> tuple[TestClient, Path]:
    repo_path = tmp_path / "repo-alpha"
    repo_path.mkdir(parents=True, exist_ok=True)
    state_dir = tmp_path / "state"
    static_dir = tmp_path / "dist"
    static_dir.mkdir(parents=True, exist_ok=True)
    (static_dir / "index.html").write_text(
        "<!doctype html><html><body><div id='root'>kband-spa</div></body></html>",
        encoding="utf-8",
    )
    (static_dir / "favicon.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"></svg>',
        encoding="utf-8",
    )
    if with_assets:
        (static_dir / "assets").mkdir()
        (static_dir / "assets" / "app.js").write_text(
            "console.log('kband-asset');",
            encoding="utf-8",
        )

    cfg = FactoryConfig(
        db_path=state_dir / "factory.db",
        worktree_base_dir=tmp_path / "worktrees",
        brain_path=None,
        commands=VerificationCommands(test_cmd="true", lint_cmd="true", e2e_cmd="N/A"),
        roles={
            "spec_writer": RoleRoutingConfig(runner="agy", model="fast"),
            "builder": RoleRoutingConfig(runner="agy", model="fast"),
            "auditor": RoleRoutingConfig(runner="agy", model="fast"),
        },
        stages=DEFAULT_PIPELINE_STAGES,
        timeouts=TimeoutConfig(agent_timeout_sec=30, command_timeout_sec=30),
        risk_policy=RiskPolicyConfig(auto_merge_low_risk=True, max_diff_lines=400),
        artifacts=ArtifactsConfig(root_dir=state_dir / "artifacts"),
        web=WebConfig(
            host="127.0.0.1",
            port=8787,
            cookie_secure=False,
            static_dir=static_dir,
            events_path=state_dir / "events.jsonl",
            live_logs_dir=state_dir / "live_logs",
            repos={"alpha": repo_path},
        ),
    )

    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    worktree_mgr = GitWorktreeManager(cfg.worktree_base_dir)
    artifact_store = LocalArtifactStore(cfg.artifacts)
    live_sink = JsonlLiveLogSink(cfg.web.live_logs_dir)
    registry = RunnerRegistry()
    orchestrator = SddPipelineOrchestrator(
        store=store,
        worktree_manager=worktree_mgr,
        runner_registry=registry,
        checker=SubprocessChecker(),
        artifact_store=artifact_store,
        live_log_sink=live_sink,
    )
    discovery = DiscoveryService(
        store=store,
        orchestrator=orchestrator,
        runner_registry=registry,
        worktree_manager=worktree_mgr,
    )
    ctx = WebAppContext(
        config=cfg,
        config_loader=CascadeConfigLoader(),
        store=store,
        orchestrator=orchestrator,
        discovery_service=discovery,
        artifact_store=artifact_store,
        live_log_sink=live_sink,
        workflow_loader=FileWorkflowLoader(),
        worktree_manager=worktree_mgr,
        events_path=cfg.web.events_path,
        auth_token=TEST_TOKEN,
    )
    app = create_web_app(ctx)
    return TestClient(app), static_dir


def test_api_method_not_allowed_and_not_found_preserve_json_and_headers(tmp_path: Path) -> None:
    client, _ = _build_spa_client(tmp_path)
    headers = {"Authorization": f"Bearer {TEST_TOKEN}"}

    method_not_allowed = client.get("/api/tasks/abc/approve", headers=headers)
    assert method_not_allowed.status_code == 405
    assert method_not_allowed.headers["content-type"].startswith("application/json")
    assert "detail" in method_not_allowed.json()
    assert "POST" in method_not_allowed.headers.get("allow", "")

    get_missing = client.get("/api/does-not-exist", headers=headers)
    assert get_missing.status_code == 404
    assert get_missing.headers["content-type"].startswith("application/json")
    assert isinstance(get_missing.json().get("detail"), str)

    post_missing = client.post("/api/does-not-exist", headers=headers)
    assert post_missing.status_code in {404, 405}
    assert post_missing.headers["content-type"].startswith("application/json")
    assert "detail" in post_missing.json()

    task_missing = client.get("/api/tasks/unknown-id", headers=headers)
    assert task_missing.status_code == 404
    assert task_missing.headers["content-type"].startswith("application/json")
    assert task_missing.json() == {"detail": "Task 'unknown-id' not found."}


def test_spa_fallback_static_files_and_traversal_protection(tmp_path: Path) -> None:
    secret_file = tmp_path / "secret"
    secret_file.write_text("TOP-SECRET", encoding="utf-8")
    client, static_dir = _build_spa_client(tmp_path)
    (static_dir / "leak.txt").symlink_to(secret_file)

    root_res = client.get("/")
    assert root_res.status_code == 200
    assert root_res.headers["content-type"].startswith("text/html")
    assert "kband-spa" in root_res.text

    spa_res = client.get("/discovery/abc")
    assert spa_res.status_code == 200
    assert spa_res.headers["content-type"].startswith("text/html")
    assert "kband-spa" in spa_res.text

    head_spa = client.head("/discovery/abc")
    assert head_spa.status_code == 200

    post_spa = client.post("/discovery/abc")
    assert post_spa.status_code == 404
    assert post_spa.headers["content-type"].startswith("application/json")

    favicon_res = client.get("/favicon.svg")
    assert favicon_res.status_code == 200
    assert "svg" in favicon_res.headers["content-type"]
    assert "<svg" in favicon_res.text

    asset_res = client.get("/assets/app.js")
    assert asset_res.status_code == 200
    assert "kband-asset" in asset_res.text

    for traversal_path in (
        "/..%2f..%2fetc/passwd",
        "/%2e%2e/secret",
        "/bad%00path",
        "/..\\secret",
        "/leak.txt",
    ):
        resp = client.get(traversal_path)
        assert resp.status_code in {400, 403, 404}
        assert "TOP-SECRET" not in resp.text


def test_spa_works_without_assets_subdirectory(tmp_path: Path) -> None:
    client, _ = _build_spa_client(tmp_path, with_assets=False)

    res = client.get("/factory")
    assert res.status_code == 200
    assert "kband-spa" in res.text

    favicon_res = client.get("/favicon.svg")
    assert favicon_res.status_code == 200


def test_api_meta_returns_real_workflows_with_stages(tmp_path: Path) -> None:
    client, _ = _build_spa_client(tmp_path)
    headers = {"Authorization": f"Bearer {TEST_TOKEN}"}

    res = client.get("/api/meta", headers=headers)
    assert res.status_code == 200
    payload = res.json()
    workflows = {wf["name"]: wf for wf in payload["workflows"]}
    assert "sdd" in workflows
    assert "odd" in workflows
    sdd_stages = workflows["sdd"].get("stages") or []
    assert len(sdd_stages) >= 3
    assert all(
        isinstance(s.get("id"), str) and isinstance(s.get("kind"), str) and "enabled" in s
        for s in sdd_stages
    )


def test_what_changes_with_each_version_is_always_asked_for_again(tmp_path: Path) -> None:
    """A phone kept the old `sw.js` and took the same version for a new one."""
    client, static_dir = _build_spa_client(tmp_path)
    (static_dir / "sw.js").write_text("// uno", encoding="utf-8")
    for path in ("/", "/sw.js", "/index.html", "/chat/abc"):
        assert client.get(path).headers["cache-control"] == "no-cache", path
    assert "cache-control" not in client.get("/assets/app.js").headers
