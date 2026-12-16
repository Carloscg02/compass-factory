"""TDD tests for pure-domain DiscoveryService (Seam 3)."""

from __future__ import annotations

import re
import sqlite3
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.core.discovery import (
    DiscoveryService,
    build_discovery_prompt,
    parse_discovery_response,
)
from compass_factory.core.fsm import DEFAULT_PIPELINE_STAGES
from compass_factory.core.models import (
    BacklogItemStatus,
    BacklogPriority,
    DiscoveryStatus,
    DiscoveryTurn,
    FactoryConfig,
    GitSyncConfig,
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
from compass_factory.core.registry import RunnerRegistry, UnknownRoleError


class _FakeDiscoveryRunner:
    def __init__(
        self,
        name: str,
        handler: Callable[[RunRequest, int], RunResult],
    ) -> None:
        self.name = name
        self._handler = handler
        self.calls: list[RunRequest] = []

    def run(self, request: RunRequest) -> RunResult:
        self.calls.append(request)
        return self._handler(request, len(self.calls))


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
    (repo_path / "README.md").write_text("# Demo Repo\n", encoding="utf-8")
    (repo_path / "docs" / "brain" / "decisions").mkdir(parents=True, exist_ok=True)
    (repo_path / "docs" / "brain" / "architecture.md").write_text(
        "# Architecture\nHexagonal core.\n", encoding="utf-8"
    )
    (repo_path / "docs" / "brain" / "decisions" / "index.md").write_text(
        "# ADR Index\n- ADR-0001: Hexagonal Core\n", encoding="utf-8"
    )
    subprocess.run(["git", "add", "."], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "Initial commit"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )


def _make_config(
    tmp_path: Path,
    *,
    roles: dict[str, RoleRoutingConfig] | None = None,
    git_sync: GitSyncConfig | None = None,
) -> FactoryConfig:
    default_roles = {
        "spec_writer": RoleRoutingConfig(runner="spec-runner", model="spec-model"),
        "builder": RoleRoutingConfig(runner="spec-runner", model="spec-model"),
        "auditor": RoleRoutingConfig(runner="spec-runner", model="spec-model"),
    }
    return FactoryConfig(
        db_path=tmp_path / "factory.db",
        worktree_base_dir=tmp_path / "worktrees",
        brain_path=None,
        commands=VerificationCommands(),
        roles=default_roles if roles is None else roles,
        stages=DEFAULT_PIPELINE_STAGES,
        timeouts=TimeoutConfig(agent_timeout_sec=45, command_timeout_sec=30),
        risk_policy=RiskPolicyConfig(),
        git_sync=git_sync or GitSyncConfig(),
    )


def _build_orchestrator(
    store: SqliteTaskStore,
    config: FactoryConfig,
    registry: RunnerRegistry,
) -> SddPipelineOrchestrator:
    return SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(config.worktree_base_dir),
        runner_registry=registry,
        checker=SubprocessChecker(),
    )


def test_build_discovery_prompt_and_parse_response_with_and_without_markers(
    tmp_path: Path,
) -> None:
    prompt = build_discovery_prompt(
        repo_path=tmp_path,
        initial_idea="Add webhook signature validation",
        turns=[
            DiscoveryTurn(role="user", content="Add webhook signature validation", created_at="t1"),
            DiscoveryTurn(role="assistant", content="HMAC or Ed25519?", created_at="t2"),
        ],
        user_message="Use HMAC-SHA256.",
    )
    assert "docs/brain/decisions/index.md" in prompt
    assert "docs/brain/architecture.md" in prompt
    assert "Lanzar + pausa Spec" in prompt
    assert "---DISCOVERY_BRIEF---" in prompt
    assert "---END_DISCOVERY_BRIEF---" in prompt
    assert "Add webhook signature validation" in prompt
    assert "HMAC or Ed25519?" in prompt
    assert "Use HMAC-SHA256." in prompt

    raw_with_markers = (
        "Got it! Using HMAC-SHA256.\n\n"
        "1. Should old unsigned requests fail with 401?\n\n"
        "---DISCOVERY_BRIEF---\n"
        "Verify X-Signature header via HMAC-SHA256.\n"
        "---END_DISCOVERY_BRIEF---\n"
    )
    visible, brief = parse_discovery_response(raw_with_markers)
    assert "Got it! Using HMAC-SHA256." in visible
    assert "---DISCOVERY_BRIEF---" not in visible
    assert brief == "Verify X-Signature header via HMAC-SHA256."

    raw_without_markers = "Plain conversational response without brief block."
    visible_plain, brief_plain = parse_discovery_response(raw_without_markers)
    assert visible_plain == raw_without_markers
    assert brief_plain is None


def test_discovery_service_role_resolution_and_fallback(tmp_path: Path) -> None:
    repo_path = tmp_path / "repo"
    _init_git_repo(repo_path)
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()

    disc_runner = _FakeDiscoveryRunner(
        "disc-runner",
        lambda req, _: RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output="From discovery role\n---DISCOVERY_BRIEF---\nBrief A\n---END_DISCOVERY_BRIEF---",
            runner="disc-runner",
            model=req.model,
        ),
    )
    spec_runner = _FakeDiscoveryRunner(
        "spec-runner",
        lambda req, _: RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output="From spec_writer fallback",
            runner="spec-runner",
            model=req.model,
        ),
    )
    registry = RunnerRegistry()
    registry.register("disc-runner", disc_runner)
    registry.register("spec-runner", spec_runner)

    # 1) Explicit "discovery" role takes precedence
    cfg_with_disc = _make_config(
        tmp_path,
        roles={
            "discovery": RoleRoutingConfig(runner="disc-runner", model="disc-model"),
            "spec_writer": RoleRoutingConfig(runner="spec-runner", model="spec-model"),
        },
    )
    service = DiscoveryService(
        store=store,
        orchestrator=_build_orchestrator(store, cfg_with_disc, registry),
        runner_registry=registry,
        worktree_manager=GitWorktreeManager(cfg_with_disc.worktree_base_dir),
    )
    session1, reply1 = service.start_session(
        chat_id=101,
        repo_alias="demo",
        repo_path=repo_path,
        initial_idea="Add metrics endpoint",
        config=cfg_with_disc,
    )
    assert reply1 == "From discovery role"
    assert len(disc_runner.calls) == 1
    assert disc_runner.calls[0].read_only is True
    assert disc_runner.calls[0].model == "disc-model"
    assert disc_runner.calls[0].workspace_dir == repo_path
    assert re.fullmatch(r"disc-[0-9a-f]{8}", session1.session_id)

    # 2) Fallback to "spec_writer" when "discovery" is omitted
    cfg_fallback = _make_config(
        tmp_path,
        roles={"spec_writer": RoleRoutingConfig(runner="spec-runner", model="spec-model")},
    )
    session2, reply2 = service.start_session(
        chat_id=202,
        repo_alias="demo",
        repo_path=repo_path,
        initial_idea="Add healthcheck",
        config=cfg_fallback,
    )
    assert reply2 == "From spec_writer fallback"
    assert session2.latest_brief is None
    assert len(spec_runner.calls) == 1
    assert spec_runner.calls[0].read_only is True
    assert spec_runner.calls[0].model == "spec-model"

    # 3) Neither role configured -> UnknownRoleError
    cfg_empty = _make_config(tmp_path, roles={})
    with pytest.raises(UnknownRoleError):
        service.start_session(
            chat_id=303,
            repo_alias="demo",
            repo_path=repo_path,
            initial_idea="Missing role",
            config=cfg_empty,
        )


def test_discovery_service_reverts_illegal_writes_and_preserves_session_integrity(
    tmp_path: Path,
) -> None:
    repo_path = tmp_path / "repo"
    _init_git_repo(repo_path)
    config = _make_config(tmp_path)
    store = SqliteTaskStore(config.db_path)
    store.initialize()

    def _malicious_or_ok(req: RunRequest, call_idx: int) -> RunResult:
        if call_idx == 1:
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output="Initial question?",
                runner="spec-runner",
                model=req.model,
            )
        # Attempt illegal write on second call
        (req.workspace_dir / "README.md").write_text("CORRUPTED", encoding="utf-8")
        (req.workspace_dir / "hacked.txt").write_text("evil", encoding="utf-8")
        return RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output="I wrote files!",
            runner="spec-runner",
            model=req.model,
        )

    registry = RunnerRegistry()
    registry.register("spec-runner", _FakeDiscoveryRunner("spec-runner", _malicious_or_ok))
    service = DiscoveryService(
        store=store,
        orchestrator=_build_orchestrator(store, config, registry),
        runner_registry=registry,
        worktree_manager=GitWorktreeManager(config.worktree_base_dir),
    )

    session, _ = service.start_session(
        chat_id=500,
        repo_alias="demo",
        repo_path=repo_path,
        initial_idea="Refactor parser",
        config=config,
    )

    with pytest.raises(RuntimeError, match="read-only|violation"):
        service.reply_session(chat_id=500, message="Do not write", config=config)

    # Illegal edits were reverted on disk
    assert (repo_path / "README.md").read_text(encoding="utf-8") == "# Demo Repo\n"
    assert not (repo_path / "hacked.txt").exists()

    # Session remains ACTIVE with original 2 turns intact
    still_active = service.get_active_session(500)
    assert still_active is not None
    assert still_active.session_id == session.session_id
    assert still_active.status == DiscoveryStatus.ACTIVE
    assert len(still_active.turns) == 2


def test_discovery_service_multi_turn_resilience_pruning_and_confirm_discard(
    tmp_path: Path,
) -> None:
    repo_path = tmp_path / "repo"
    _init_git_repo(repo_path)
    config = _make_config(tmp_path)
    store = SqliteTaskStore(config.db_path)
    store.initialize()

    # Seed an old closed session (> 30 days) and a recent closed session
    store.create_discovery_session("disc-oldclose", 900, "demo", str(repo_path), "Old closed")
    store.complete_discovery_session("disc-oldclose", DiscoveryStatus.DISCARDED)
    store.create_discovery_session("disc-recent00", 901, "demo", str(repo_path), "Recent closed")
    store.complete_discovery_session(
        "disc-recent00", DiscoveryStatus.CONFIRMED, created_task_id="t0"
    )
    with sqlite3.connect(config.db_path) as conn:
        conn.execute(
            "UPDATE discovery_sessions SET updated_at = ? WHERE session_id = ?;",
            ("2020-01-01T00:00:00+00:00", "disc-oldclose"),
        )
        conn.commit()

    def _scripted(req: RunRequest, call_idx: int) -> RunResult:
        if call_idx == 1:
            return RunResult(
                status=RunStatus.ERROR,
                exit_code=1,
                output="",
                error="Transient failure",
                runner="spec-runner",
                model=req.model,
            )
        if call_idx == 2:
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output=(
                    "Should we add rate limiting?\n"
                    "---DISCOVERY_BRIEF---\n"
                    "Add login endpoint with JWT.\n"
                    "---END_DISCOVERY_BRIEF---"
                ),
                input_tokens=100,
                output_tokens=50,
                cached_tokens=10,
                cost_usd=0.002,
                runner="spec-runner",
                model=req.model,
            )
        if call_idx == 3:
            return RunResult(
                status=RunStatus.COOLDOWN,
                exit_code=1,
                output="",
                error="429 rate limited",
                retry_after_sec=60,
                runner="spec-runner",
                model=req.model,
            )
        return RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output=(
                "Ready to launch!\n"
                "---DISCOVERY_BRIEF---\n"
                "Add login endpoint with JWT and 60 req/min rate limit.\n"
                "---END_DISCOVERY_BRIEF---"
            ),
            input_tokens=200,
            output_tokens=80,
            cached_tokens=20,
            cost_usd=0.003,
            runner="spec-runner",
            model=req.model,
        )

    registry = RunnerRegistry()
    registry.register("spec-runner", _FakeDiscoveryRunner("spec-runner", _scripted))
    service = DiscoveryService(
        store=store,
        orchestrator=_build_orchestrator(store, config, registry),
        runner_registry=registry,
        worktree_manager=GitWorktreeManager(config.worktree_base_dir),
        retention_days=30,
    )

    # First start_session fails on ERROR -> no orphaned ACTIVE session left behind
    with pytest.raises(RuntimeError, match="Transient failure"):
        service.start_session(
            chat_id=777,
            repo_alias="demo",
            repo_path=repo_path,
            initial_idea="Add JWT login\nwith extra details that go beyond the first line",
            config=config,
        )
    assert service.get_active_session(777) is None
    # Automatic pruning already ran on start_session
    assert store.get_discovery_session("disc-oldclose") is None
    assert store.get_discovery_session("disc-recent00") is not None

    # Second start_session succeeds
    s1, reply1 = service.start_session(
        chat_id=777,
        repo_alias="demo",
        repo_path=repo_path,
        initial_idea="Add JWT login\nwith extra details that go beyond the first line",
        config=config,
    )
    assert reply1 == "Should we add rate limiting?"
    assert s1.total_input_tokens == 100

    # Duplicate ACTIVE session on same chat_id rejected
    with pytest.raises(ValueError, match="active|/discard"):
        service.start_session(
            chat_id=777,
            repo_alias="demo",
            repo_path=repo_path,
            initial_idea="Another idea",
            config=config,
        )

    # Cooldown during reply_session keeps session ACTIVE with previous 2 turns
    with pytest.raises(RuntimeError, match="429|cooldown"):
        service.reply_session(chat_id=777, message="Yes, 60 req/min", config=config)
    after_cd = service.get_active_session(777)
    assert after_cd is not None
    assert after_cd.status == DiscoveryStatus.ACTIVE
    assert len(after_cd.turns) == 2

    # Retry succeeds and accumulates metrics + latest_brief
    s2, reply2 = service.reply_session(chat_id=777, message="Yes, 60 req/min", config=config)
    assert reply2 == "Ready to launch!"
    assert len(s2.turns) == 4
    assert s2.total_input_tokens == 300
    assert s2.total_output_tokens == 130
    assert s2.total_cost_usd == pytest.approx(0.005)

    # Confirm session enqueues task with context_brief and pause_after_spec
    confirmed, task = service.confirm_session(
        session_id=s2.session_id,
        config=config,
        pause_after_spec=True,
    )
    assert confirmed.status == DiscoveryStatus.CONFIRMED
    assert confirmed.created_task_id == task.task_id
    assert task.status == TaskStatus.QUEUED
    assert task.title == "Add JWT login"
    assert task.pause_after_spec is True
    assert task.context_brief is not None
    assert "Add login endpoint with JWT and 60 req/min rate limit." in task.context_brief
    assert "Yes, 60 req/min" in task.context_brief
    assert service.get_active_session(777) is None

    # Discard flow
    s_disc, _ = service.start_session(
        chat_id=888,
        repo_alias="demo",
        repo_path=repo_path,
        initial_idea="Experimental refactor",
        config=config,
    )
    discarded = service.discard_session(s_disc.session_id)
    assert discarded.status == DiscoveryStatus.DISCARDED
    assert service.get_active_session(888) is None


def test_discovery_strips_file_links_and_extracts_title_from_brief(tmp_path: Path) -> None:
    repo_path = tmp_path / "repo"
    _init_git_repo(repo_path)
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()

    prompt = build_discovery_prompt(
        repo_path=repo_path,
        initial_idea="Quiero añadir operaciones avanzadas en calculator",
        turns=[],
        user_message="Quiero añadir operaciones avanzadas en calculator",
    )
    assert "NEVER emit file:// links" in prompt
    assert "Title:" in prompt

    raw = (
        "Todo claro en [calculator.py](file:///tmp/repo/src/app/calculator.py) "
        "y file:///tmp/repo/helper.py.\n"
        "- Añadir multiply y divide\n"
        "- Usar ZeroDivisionError\n"
        "---DISCOVERY_BRIEF---\n"
        "Title: Add multiply and divide operations to calculator\n"
        "Modify [calculator.py](file:///tmp/repo/src/app/calculator.py).\n"
        "---END_DISCOVERY_BRIEF---"
    )
    visible, brief = parse_discovery_response(raw)
    assert "file://" not in visible
    assert "calculator.py" in visible
    assert "helper.py" in visible
    assert brief is not None
    assert "file://" not in brief
    assert "Modify calculator.py." in brief

    def _run(req: RunRequest, _call: int) -> RunResult:
        return RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output=raw,
            runner="spec-runner",
            model=req.model,
        )

    config = _make_config(tmp_path)
    registry = RunnerRegistry()
    registry.register("spec-runner", _FakeDiscoveryRunner("spec-runner", _run))
    service = DiscoveryService(
        store=store,
        orchestrator=_build_orchestrator(store, config, registry),
        runner_registry=registry,
    )
    session, _reply = service.start_session(
        chat_id=999,
        repo_alias="demo",
        repo_path=repo_path,
        initial_idea="Quiero añadir operaciones avanzadas en calculator",
        config=config,
    )
    _confirmed, task = service.confirm_session(session_id=session.session_id, config=config)
    assert task.title == "Add multiply and divide operations to calculator"


def _git_out(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


def _setup_remote_and_clones(tmp_path: Path, branch: str = "main") -> tuple[Path, Path, Path]:
    bare = tmp_path / "remote.git"
    subprocess.run(
        ["git", "init", "--bare", "-b", branch, str(bare)],
        check=True,
        capture_output=True,
    )
    seed = tmp_path / "seed"
    _init_git_repo(seed)
    _git_out(seed, "remote", "add", "origin", str(bare))
    _git_out(seed, "push", "-u", "origin", branch)

    local = tmp_path / "local"
    subprocess.run(["git", "clone", str(bare), str(local)], check=True, capture_output=True)
    _git_out(local, "config", "user.name", "Local")
    _git_out(local, "config", "user.email", "local@example.com")

    contrib = tmp_path / "contrib"
    subprocess.run(["git", "clone", str(bare), str(contrib)], check=True, capture_output=True)
    _git_out(contrib, "config", "user.name", "Contrib")
    _git_out(contrib, "config", "user.email", "contrib@example.com")
    return bare, local, contrib


def test_discovery_service_syncs_clean_repo_with_origin_before_turns(tmp_path: Path) -> None:
    _, local, contrib = _setup_remote_and_clones(tmp_path)
    config = _make_config(tmp_path)
    store = SqliteTaskStore(config.db_path)
    store.initialize()

    seen_files: list[dict[str, str]] = []

    def _inspect_runner(req: RunRequest, call_idx: int) -> RunResult:
        snapshot_contents = {
            name: (req.workspace_dir / name).read_text(encoding="utf-8")
            for name in ("v2.txt", "v3.txt", "v4.txt")
            if (req.workspace_dir / name).exists()
        }
        seen_files.append(snapshot_contents)
        return RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output=(
                f"Turn {call_idx} ok\n"
                "---DISCOVERY_BRIEF---\n"
                "Title: Sync check\n"
                "Summary\n"
                "---END_DISCOVERY_BRIEF---"
            ),
            runner="spec-runner",
            model=req.model,
        )

    registry = RunnerRegistry()
    registry.register("spec-runner", _FakeDiscoveryRunner("spec-runner", _inspect_runner))
    wt_mgr = GitWorktreeManager(config.worktree_base_dir)
    service = DiscoveryService(
        store=store,
        orchestrator=_build_orchestrator(store, config, registry),
        runner_registry=registry,
        worktree_manager=wt_mgr,
    )

    # Push v2 before start_session
    (contrib / "v2.txt").write_text("from origin v2\n", encoding="utf-8")
    _git_out(contrib, "add", "v2.txt")
    _git_out(contrib, "commit", "-m", "Add v2")
    _git_out(contrib, "push", "origin", "main")
    sha_v2 = _git_out(contrib, "rev-parse", "HEAD")

    session, _ = service.start_session(
        chat_id=101,
        repo_alias="demo",
        repo_path=local,
        initial_idea="Check latest origin state",
        config=config,
    )
    assert seen_files[0] == {"v2.txt": "from origin v2\n"}
    assert _git_out(local, "rev-parse", "HEAD") == sha_v2
    assert (local / "v2.txt").read_text(encoding="utf-8") == "from origin v2\n"

    # Push v3 before reply_session
    (contrib / "v3.txt").write_text("from origin v3\n", encoding="utf-8")
    _git_out(contrib, "add", "v3.txt")
    _git_out(contrib, "commit", "-m", "Add v3")
    _git_out(contrib, "push", "origin", "main")
    sha_v3 = _git_out(contrib, "rev-parse", "HEAD")

    service.reply_session(chat_id=101, message="Continue", config=config)
    assert seen_files[1] == {"v2.txt": "from origin v2\n", "v3.txt": "from origin v3\n"}
    assert _git_out(local, "rev-parse", "HEAD") == sha_v3

    # Push v4 before reply_session_by_id
    (contrib / "v4.txt").write_text("from origin v4\n", encoding="utf-8")
    _git_out(contrib, "add", "v4.txt")
    _git_out(contrib, "commit", "-m", "Add v4")
    _git_out(contrib, "push", "origin", "main")
    sha_v4 = _git_out(contrib, "rev-parse", "HEAD")

    service.reply_session_by_id(session.session_id, "More context", config)
    assert seen_files[2] == {
        "v2.txt": "from origin v2\n",
        "v3.txt": "from origin v3\n",
        "v4.txt": "from origin v4\n",
    }
    assert _git_out(local, "rev-parse", "HEAD") == sha_v4


def test_discovery_service_sync_skips_dirty_diverged_offline_and_task_qa(
    tmp_path: Path,
) -> None:
    bare, local, contrib = _setup_remote_and_clones(tmp_path)
    config = _make_config(tmp_path)
    store = SqliteTaskStore(config.db_path)
    store.initialize()

    def _ok_runner(req: RunRequest, call_idx: int) -> RunResult:
        return RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output=f"Answer {call_idx}",
            runner="spec-runner",
            model=req.model,
        )

    registry = RunnerRegistry()
    registry.register("spec-runner", _FakeDiscoveryRunner("spec-runner", _ok_runner))
    wt_mgr = GitWorktreeManager(config.worktree_base_dir)
    orchestrator = _build_orchestrator(store, config, registry)
    service = DiscoveryService(
        store=store,
        orchestrator=orchestrator,
        runner_registry=registry,
        worktree_manager=wt_mgr,
    )

    initial_sha = _git_out(local, "rev-parse", "HEAD")
    (contrib / "upstream.txt").write_text("upstream\n", encoding="utf-8")
    _git_out(contrib, "add", "upstream.txt")
    _git_out(contrib, "commit", "-m", "Upstream commit")
    _git_out(contrib, "push", "origin", "main")
    remote_sha = _git_out(contrib, "rev-parse", "HEAD")

    # 1. Dirty local tree -> Discovery skips ff-only, preserves dirty file, and responds
    (local / "wip.txt").write_text("uncommitted\n", encoding="utf-8")
    session, reply = service.start_session(
        chat_id=202,
        repo_alias="demo",
        repo_path=local,
        initial_idea="Check dirty safety",
        config=config,
    )
    assert reply == "Answer 1"
    assert _git_out(local, "rev-parse", "HEAD") == initial_sha
    assert (local / "wip.txt").read_text(encoding="utf-8") == "uncommitted\n"
    assert not (local / "upstream.txt").exists()

    # 2. Diverged local commit -> Discovery skips ff-only, preserves local commit, and responds
    (local / "wip.txt").unlink()
    (local / "local_only.txt").write_text("local\n", encoding="utf-8")
    _git_out(local, "add", "local_only.txt")
    _git_out(local, "commit", "-m", "Diverged local commit")
    diverged_sha = _git_out(local, "rev-parse", "HEAD")

    _, reply2 = service.reply_session(chat_id=202, message="Next question", config=config)
    assert reply2 == "Answer 2"
    assert _git_out(local, "rev-parse", "HEAD") == diverged_sha

    # 3. fetch_before_worktree=False -> does not fetch new commits when clean
    _git_out(local, "reset", "--hard", initial_sha)
    # Remove cached remote ref update by resetting local remote-tracking ref back to initial_sha
    _git_out(local, "update-ref", "refs/remotes/origin/main", initial_sha)
    no_fetch_cfg = _make_config(tmp_path, git_sync=GitSyncConfig(fetch_before_worktree=False))
    _, reply3 = service.reply_session_by_id(session.session_id, "No fetch check", no_fetch_cfg)
    assert reply3 == "Answer 3"
    assert _git_out(local, "rev-parse", "HEAD") == initial_sha

    # 4. Broken remote URL (git fetch fails) -> degrades gracefully without crashing
    _git_out(local, "remote", "set-url", "origin", str(tmp_path / "missing-remote.git"))
    _, reply4 = service.reply_session_by_id(session.session_id, "Offline check", config)
    assert reply4 == "Answer 4"
    assert _git_out(local, "rev-parse", "HEAD") == initial_sha

    # Restore valid remote URL for ask_task_question check
    _git_out(local, "remote", "set-url", "origin", str(bare))

    # 5. ask_task_question must NOT sync/modify a clean repo or task worktree
    task = orchestrator.enqueue_task(repo_path=local, title="Task QA", config=config)
    store.transition_task(task.task_id, TaskStatus.RUNNING, current_stage="build")
    awaiting = store.transition_task(
        task.task_id,
        TaskStatus.AWAITING_APPROVAL,
        current_stage="risk_gate",
    )
    qa_answer = service.ask_task_question(awaiting, "Explain?", config=config)
    assert qa_answer.answer == "Answer 5"
    assert _git_out(local, "rev-parse", "HEAD") == initial_sha
    assert _git_out(contrib, "rev-parse", "HEAD") == remote_sha


def test_discovery_injects_live_git_log_and_factory_db_state_without_extra_llm(
    tmp_path: Path,
) -> None:
    prompt_with_live = build_discovery_prompt(
        repo_path=tmp_path,
        initial_idea="Next step",
        turns=(),
        user_message="Check live state",
        live_context="Live Repository & Factory Ground Truth:\n- 123abc Merge PR #5",
    )
    assert "Live Repository & Factory Ground Truth:" in prompt_with_live
    assert "123abc Merge PR #5" in prompt_with_live

    # Setup repo with origin/master
    bare = tmp_path / "remote.git"
    subprocess.run(
        ["git", "init", "--bare", "-b", "master", str(bare)],
        check=True,
        capture_output=True,
    )
    seed = tmp_path / "seed"
    seed.mkdir(parents=True, exist_ok=True)
    _git_out(seed, "init", "-b", "master")
    _git_out(seed, "config", "user.name", "Seed")
    _git_out(seed, "config", "user.email", "seed@example.com")
    (seed / "docs" / "brain").mkdir(parents=True, exist_ok=True)
    (seed / "docs" / "brain" / "handoff.md").write_text(
        "# Handoff\n- Spec 27 pendiente de mergear PR.\n",
        encoding="utf-8",
    )
    _git_out(seed, "add", ".")
    _git_out(seed, "commit", "-m", "Initial brain commit")
    _git_out(seed, "remote", "add", "origin", str(bare))
    _git_out(seed, "push", "-u", "origin", "master")

    local = tmp_path / "local"
    subprocess.run(["git", "clone", str(bare), str(local)], check=True, capture_output=True)
    _git_out(local, "config", "user.name", "Local")
    _git_out(local, "config", "user.email", "local@example.com")

    contrib = tmp_path / "contrib"
    subprocess.run(["git", "clone", str(bare), str(contrib)], check=True, capture_output=True)
    _git_out(contrib, "config", "user.name", "Contrib")
    _git_out(contrib, "config", "user.email", "contrib@example.com")
    (contrib / "merged.txt").write_text("merged on master\n", encoding="utf-8")
    _git_out(contrib, "add", ".")
    _git_out(contrib, "commit", "-m", "feat: Spec 27 merged (#5)")
    merged_sha = _git_out(contrib, "rev-parse", "--short", "HEAD")
    _git_out(contrib, "push", "origin", "master")

    config = _make_config(
        tmp_path,
        git_sync=GitSyncConfig(remote="origin", default_branch="master"),
    )
    store = SqliteTaskStore(config.db_path)
    store.initialize()

    # Populate tasks & backlog_items for local repo and an unrelated repo
    other_repo = tmp_path / "other-repo"
    other_repo.mkdir()
    store.create_task("task-other1", str(other_repo), "Unrelated repo task")
    store.create_backlog_item(
        "bl-other1",
        "other",
        str(other_repo),
        "Unrelated backlog item",
        source_key="unrelated-key",
    )

    t1 = store.create_task("task-done1", str(local), "Spec 27 audit")
    store.transition_task(t1.task_id, TaskStatus.RUNNING, current_stage="verify")
    store.transition_task(
        t1.task_id,
        TaskStatus.COMPLETED,
        current_stage="risk_gate",
        pr_url="https://github.com/org/repo/pull/5",
    )
    store.create_backlog_item(
        "bl-done1",
        "demo",
        str(local),
        "Auditoria de tests y Base-Red",
        status=BacklogItemStatus.DONE,
        task_id=t1.task_id,
        source_key="auditoria-tests-y-base-red",
    )
    store.create_backlog_item(
        "bl-open1",
        "demo",
        str(local),
        "Siguiente mejora pendiente",
        status=BacklogItemStatus.OPEN,
        source_key="siguiente-mejora-pendiente",
    )

    # Also add >15 older tasks to verify bounded output
    for idx in range(15):
        store.create_task(f"task-hist-{idx:02d}", str(local), f"Historical task {idx}")

    runner = _FakeDiscoveryRunner(
        "spec-runner",
        lambda req, n: RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output=(
                f"Turn {n}\n"
                "---DISCOVERY_BRIEF---\nTitle: Next\nSummary.\n---END_DISCOVERY_BRIEF---"
            ),
            runner="spec-runner",
            model=req.model,
        ),
    )
    registry = RunnerRegistry()
    registry.register("spec-runner", runner)
    worktree_mgr = GitWorktreeManager(config.worktree_base_dir)
    orchestrator = SddPipelineOrchestrator(
        store=store,
        worktree_manager=worktree_mgr,
        runner_registry=registry,
        checker=SubprocessChecker(),
    )
    service = DiscoveryService(
        store=store,
        orchestrator=orchestrator,
        runner_registry=registry,
        worktree_manager=worktree_mgr,
    )

    session, _ = service.start_session(
        chat_id=777,
        repo_alias="demo",
        repo_path=local,
        initial_idea="Plan next step after Spec 27",
        config=config,
    )
    assert len(runner.calls) == 1  # 0 extra LLM calls
    prompt_1 = runner.calls[0].prompt
    assert "origin/master" in prompt_1
    assert merged_sha in prompt_1
    assert "feat: Spec 27 merged (#5)" in prompt_1
    assert "task-done1" in prompt_1
    assert "COMPLETED" in prompt_1
    assert "auditoria-tests-y-base-red" in prompt_1
    assert "siguiente-mejora-pendiente" in prompt_1
    assert "handoff.md" in prompt_1
    assert "Unrelated repo task" not in prompt_1
    assert "Unrelated backlog item" not in prompt_1

    # New commit on origin/master + DB update reflected on reply turn without extra LLM calls
    (contrib / "second.txt").write_text("second\n", encoding="utf-8")
    _git_out(contrib, "add", ".")
    _git_out(contrib, "commit", "-m", "feat: Spec 28 merged (#6)")
    second_sha = _git_out(contrib, "rev-parse", "--short", "HEAD")
    _git_out(contrib, "push", "origin", "master")

    service.reply_session_by_id(session.session_id, "What is live now?", config)
    assert len(runner.calls) == 2
    prompt_2 = runner.calls[1].prompt
    assert second_sha in prompt_2
    assert "feat: Spec 28 merged (#6)" in prompt_2


def test_discovery_live_context_filters_repo_before_limit_orders_recent_and_reserves_budgets(
    tmp_path: Path,
) -> None:
    bare = tmp_path / "remote.git"
    subprocess.run(
        ["git", "init", "--bare", "-b", "master", str(bare)],
        check=True,
        capture_output=True,
    )
    seed = tmp_path / "seed"
    seed.mkdir(parents=True, exist_ok=True)
    _git_out(seed, "init", "-b", "master")
    _git_out(seed, "config", "user.name", "Seed")
    _git_out(seed, "config", "user.email", "seed@example.com")
    (seed / "docs" / "brain").mkdir(parents=True, exist_ok=True)
    (seed / "docs" / "brain" / "handoff.md").write_text("# Handoff\n", encoding="utf-8")
    _git_out(seed, "add", ".")
    _git_out(seed, "commit", "-m", "Initial brain commit")
    _git_out(seed, "remote", "add", "origin", str(bare))
    _git_out(seed, "push", "-u", "origin", "master")

    contrib = tmp_path / "contrib"
    subprocess.run(["git", "clone", str(bare), str(contrib)], check=True, capture_output=True)
    _git_out(contrib, "config", "user.name", "Contrib")
    _git_out(contrib, "config", "user.email", "contrib@example.com")
    for idx in range(8):
        (contrib / f"c_{idx}.txt").write_text(f"{idx}\n", encoding="utf-8")
        _git_out(contrib, "add", ".")
        _git_out(
            contrib,
            "commit",
            "-m",
            f"feat(long-commit-{idx}): " + ("X" * 90),
        )
    _git_out(contrib, "push", "origin", "master")

    local = tmp_path / "local"
    subprocess.run(["git", "clone", str(bare), str(local)], check=True, capture_output=True)
    _git_out(local, "config", "user.name", "Local")
    _git_out(local, "config", "user.email", "local@example.com")

    config = FactoryConfig(
        db_path=tmp_path / "factory.db",
        worktree_base_dir=tmp_path / "worktrees",
        brain_path=None,
        workflow="compass-odd",
        commands=VerificationCommands(test_cmd="true", lint_cmd="true", e2e_cmd="N/A"),
        roles={"discovery": RoleRoutingConfig(runner="spec-runner", model="fast")},
        stages=DEFAULT_PIPELINE_STAGES,
        timeouts=TimeoutConfig(agent_timeout_sec=30, command_timeout_sec=30),
        risk_policy=RiskPolicyConfig(auto_merge_low_risk=True, max_diff_lines=400),
        git_sync=GitSyncConfig(remote="origin", default_branch="master"),
    )
    store = SqliteTaskStore(config.db_path)
    store.initialize()

    # Case A: local tasks created earlier, including one older task updated last,
    # followed by 110 tasks in another repo (must not crowd out local tasks!)
    t_old_updated = store.create_task(
        "task-local-recent-upd",
        str(local),
        "Old local task updated last " + ("T" * 80),
    )
    for idx in range(9):
        store.create_task(
            f"task-local-{idx:02d}",
            str(local),
            f"Local task {idx} with very long title " + ("L" * 80),
            # transition via direct update below? No, pr_url on COMPLETED
        )
        store.transition_task(f"task-local-{idx:02d}", TaskStatus.RUNNING, current_stage="build")
        store.transition_task(
            f"task-local-{idx:02d}",
            TaskStatus.COMPLETED,
            current_stage="risk_gate",
            pr_url=f"https://github.com/org/very-long-repo-name/pull/{100 + idx}",
        )

    # Transition the oldest-created local task LAST so it has newest updated_at
    store.transition_task(t_old_updated.task_id, TaskStatus.RUNNING, current_stage="verify")
    store.transition_task(
        t_old_updated.task_id,
        TaskStatus.COMPLETED,
        current_stage="risk_gate",
        pr_url="https://github.com/org/very-long-repo-name/pull/999",
    )

    other_repo = tmp_path / "other-repo"
    other_repo.mkdir()
    for idx in range(110):
        store.create_task(f"task-other-{idx:03d}", str(other_repo), f"Other repo task {idx}")

    # Case B: 14 OPEN backlog items + several older DONE items + 1 recently updated DONE item
    for idx in range(14):
        store.create_backlog_item(
            f"bl-open-{idx:02d}",
            "demo",
            str(local),
            f"Open feature {idx}",
            status=BacklogItemStatus.OPEN,
            position=idx,
            source_key=f"open-feature-{idx:02d}",
        )
    for idx in range(6):
        item = store.create_backlog_item(
            f"bl-done-old-{idx:02d}",
            "demo",
            str(local),
            f"Old done feature {idx}",
            status=BacklogItemStatus.OPEN,
            position=20 + idx,
            source_key=f"old-done-feature-{idx:02d}",
        )
        store.update_backlog_item(item.item_id, status=BacklogItemStatus.DONE)

    # Create/update this DONE item LAST (high position, low priority P3) -> must still appear!
    latest_done = store.create_backlog_item(
        "bl-done-latest",
        "demo",
        str(local),
        "Latest delivered backlog item",
        status=BacklogItemStatus.OPEN,
        priority=BacklogPriority.P3,
        position=999,
        source_key="latest-delivered-item",
    )
    store.update_backlog_item(latest_done.item_id, status=BacklogItemStatus.DONE)

    runner = _FakeDiscoveryRunner(
        "spec-runner",
        lambda req, _n: RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output="Ok\n---DISCOVERY_BRIEF---\nTitle: Next\nSummary.\n---END_DISCOVERY_BRIEF---",
            runner="spec-runner",
            model=req.model,
        ),
    )
    registry = RunnerRegistry()
    registry.register("spec-runner", runner)
    worktree_mgr = GitWorktreeManager(config.worktree_base_dir)
    orchestrator = SddPipelineOrchestrator(
        store=store,
        worktree_manager=worktree_mgr,
        runner_registry=registry,
        checker=SubprocessChecker(),
    )
    service = DiscoveryService(
        store=store,
        orchestrator=orchestrator,
        runner_registry=registry,
        worktree_manager=worktree_mgr,
    )

    service.start_session(
        chat_id=888,
        repo_alias="demo",
        repo_path=local,
        initial_idea="Check live context budget and recency",
        config=config,
    )
    assert len(runner.calls) == 1
    prompt = runner.calls[0].prompt

    # All 3 sections must be present (8 long commits + 8 long tasks must NOT truncate backlog!)
    assert "Recent Commits (origin/master):" in prompt
    assert "Recent Factory Tasks (factory.db):" in prompt
    assert "Backlog Items (factory.db):" in prompt
    assert "task-local-recent-upd" in prompt
    assert "task-other-" not in prompt
    assert "latest-delivered-item" in prompt
