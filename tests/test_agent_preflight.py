"""TDD tests for agent availability preflight before task execution."""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Callable
from pathlib import Path

from compass_factory.adapters.agy_runner import AgyCliRunner
from compass_factory.adapters.docker_runner import DockerAgentRunner
from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.runner_factory import build_default_runner_registry
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.core.models import (
    DockerRunnerConfig,
    FactoryConfig,
    PipelineStageConfig,
    RoleRoutingConfig,
    RunRequest,
    RunResult,
    RunStatus,
    StageKind,
    TaskStatus,
    VerificationCommands,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.core.registry import RunnerRegistry
from compass_factory.ports.agent_runner import (
    AgentAvailability,
    AgentPreflightPort,
)


class _PreflightRunner:
    def __init__(
        self,
        name: str,
        handler: Callable[[RunRequest], RunResult],
        availability: AgentAvailability | None = None,
    ) -> None:
        self.name = name
        self._handler = handler
        self._availability = availability or AgentAvailability(available=True)
        self.checked_workspaces: list[Path] = []
        self.calls: list[RunRequest] = []

    def check_available(self, workspace_dir: Path) -> AgentAvailability:
        self.checked_workspaces.append(workspace_dir)
        return self._availability

    def run(self, request: RunRequest) -> RunResult:
        self.calls.append(request)
        return self._handler(request)


def _init_git_repo(repo_path: Path) -> None:
    repo_path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo_path, check=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"], cwd=repo_path, check=True
    )
    (repo_path / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo_path, check=True)
    subprocess.run(
        ["git", "commit", "-m", "init"], cwd=repo_path, check=True, capture_output=True
    )


def _make_config(tmp_path: Path) -> FactoryConfig:
    return FactoryConfig(
        db_path=tmp_path / "factory.db",
        worktree_base_dir=tmp_path / "worktrees",
        brain_path=None,
        commands=VerificationCommands(
            worktree_setup_cmd="N/A",
            test_cmd="N/A",
            lint_cmd="N/A",
            e2e_cmd="N/A",
        ),
        roles={"builder": RoleRoutingConfig(runner="fake-builder", model="model-a")},
        stages=(
            PipelineStageConfig(
                id="build",
                kind=StageKind.AGENT,
                role="builder",
                max_retries=1,
            ),
        ),
    )


def _make_orchestrator(
    tmp_path: Path, builder: _PreflightRunner
) -> tuple[SddPipelineOrchestrator, SqliteTaskStore]:
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()
    registry = RunnerRegistry()
    registry.register("fake-builder", builder)
    return (
        SddPipelineOrchestrator(
            store=store,
            worktree_manager=GitWorktreeManager(tmp_path / "worktrees"),
            runner_registry=registry,
            checker=SubprocessChecker(),
        ),
        store,
    )


def test_task_starts_when_all_agents_available(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    cfg = _make_config(tmp_path)
    builder = _PreflightRunner(
        "fake-builder",
        lambda request: RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Built."),
    )
    orchestrator, _store = _make_orchestrator(tmp_path, builder)

    task = orchestrator.enqueue_task(repo, "Tarea disponible", cfg)
    completed = orchestrator.run_task(task.task_id, repo, cfg)

    assert completed.status == TaskStatus.COMPLETED, completed.error
    assert builder.checked_workspaces == [repo.resolve()]
    assert len(builder.calls) == 1


def test_task_stops_with_clear_error_when_agent_unavailable(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    cfg = _make_config(tmp_path)
    builder = _PreflightRunner(
        "fake-builder",
        lambda request: RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Built."),
        availability=AgentAvailability(
            available=False,
            reason="no se encontró el ejecutable 'fake-builder'",
        ),
    )
    orchestrator, _store = _make_orchestrator(tmp_path, builder)

    task = orchestrator.enqueue_task(repo, "Tarea bloqueada", cfg)
    failed = orchestrator.run_task(task.task_id, repo, cfg)

    assert failed.status == TaskStatus.FAILED
    assert builder.calls == []
    assert "fake-builder" in (failed.error or "")
    assert "no se encontró el ejecutable 'fake-builder'" in (failed.error or "")
    assert not (tmp_path / "worktrees").exists()


def test_runner_without_preflight_remains_compatible(tmp_path: Path) -> None:
    class _LegacyRunner:
        name = "legacy"

        def run(self, request: RunRequest) -> RunResult:
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok")

    source = tmp_path / "stub.py"
    source.write_text("print('ok')\n", encoding="utf-8")
    runner = _LegacyRunner()
    assert not isinstance(runner, AgentPreflightPort)
    assert AgentAvailability(available=True).reason is None


def test_default_runner_factory_reports_cli_binary_availability(tmp_path: Path) -> None:
    available_binary = tmp_path / "available-agent"
    available_binary.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    available_binary.chmod(0o755)
    missing_binary = tmp_path / "missing-agent"

    registry = build_default_runner_registry(
        agy_binary=str(available_binary),
        opencode_binary=str(missing_binary),
    )

    agy = registry.get("agy")
    opencode = registry.get("opencode")
    assert isinstance(agy, AgyCliRunner)
    assert isinstance(agy, AgentPreflightPort)
    assert agy.check_available(tmp_path).available is True

    unavailable = opencode.check_available(tmp_path)
    assert unavailable.available is False
    assert str(missing_binary) in (unavailable.reason or "")


def test_default_runner_factory_reports_probe_failure_reason(tmp_path: Path) -> None:
    failing_binary = tmp_path / "failing-agent"
    failing_binary.write_text(
        "#!/bin/sh\necho 'cli roto' >&2\nexit 1\n",
        encoding="utf-8",
    )
    failing_binary.chmod(0o755)
    registry = build_default_runner_registry(codex_binary=str(failing_binary))

    availability = registry.get("codex").check_available(tmp_path)
    assert availability.available is False
    assert "cli roto" in (availability.reason or "")


def test_docker_runner_factory_reports_docker_binary_availability(tmp_path: Path) -> None:
    docker_binary = tmp_path / "docker-ok"
    docker_binary.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    docker_binary.chmod(0o755)
    registry = build_default_runner_registry(
        docker_config=DockerRunnerConfig(enabled=True, image="runner:test"),
        docker_binary=str(docker_binary),
    )

    runner = registry.get("agy")
    assert isinstance(runner, DockerAgentRunner)
    assert isinstance(runner.inner, AgyCliRunner)
    assert runner.check_available(tmp_path).available is True

    missing_registry = build_default_runner_registry(
        docker_config=DockerRunnerConfig(enabled=True, image="runner:test"),
        docker_binary=str(tmp_path / "missing-docker"),
    )
    unavailable = missing_registry.get("agy").check_available(tmp_path)
    assert unavailable.available is False
    assert "missing-docker" in (unavailable.reason or "")


def test_docker_preflight_checks_configured_daemon_and_launches_agent_in_container(
    tmp_path: Path,
) -> None:
    docker = tmp_path / "docker-probe"
    log = tmp_path / "docker-calls.jsonl"
    docker.write_text(
        f"""#!/usr/bin/env python3
import json, os, sys
from pathlib import Path

args = sys.argv[1:]
with Path({str(log)!r}).open("a", encoding="utf-8") as fh:
    fh.write(json.dumps({{"args": args, "docker_host": os.environ.get("DOCKER_HOST")}}) + "\\n")
if args == ["--version"]:
    sys.exit(0)
if args[:1] == ["info"]:
    if os.environ.get("DOCKER_HOST") != "unix:///tmp/docker-ok.sock":
        print("Cannot connect to the Docker daemon", file=sys.stderr)
        sys.exit(1)
    print('"27.0"')
    sys.exit(0)
if args[:1] == ["run"]:
    image_idx = args.index("runner:test")
    if args[image_idx + 1 : image_idx + 3] != ["agy", "--help"]:
        print("agent executable did not start", file=sys.stderr)
        sys.exit(1)
    sys.exit(0)
sys.exit(2)
""",
        encoding="utf-8",
    )
    docker.chmod(0o755)

    ok_cfg = DockerRunnerConfig(
        enabled=True,
        image="runner:test",
        docker_host="unix:///tmp/docker-ok.sock",
    )
    ok_registry = build_default_runner_registry(
        docker_config=ok_cfg,
        docker_binary=str(docker),
    )
    available = ok_registry.get("agy").check_available(tmp_path)
    assert available.available is True, available.reason

    calls = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert calls[0]["args"][:1] == ["info"]
    assert calls[0]["docker_host"] == "unix:///tmp/docker-ok.sock"
    run_call = next(call for call in calls if call["args"][:1] == ["run"])
    assert run_call["docker_host"] == "unix:///tmp/docker-ok.sock"
    assert "runner:test" in run_call["args"]
    image_idx = run_call["args"].index("runner:test")
    assert run_call["args"][image_idx + 1 : image_idx + 3] == ["agy", "--help"]
    assert "--prompt" not in run_call["args"]
    assert run_call["args"].count("--model") == 0

    bad_daemon_cfg = DockerRunnerConfig(
        enabled=True,
        image="runner:test",
        docker_host="unix:///tmp/other.sock",
    )
    bad_daemon_registry = build_default_runner_registry(
        docker_config=bad_daemon_cfg,
        docker_binary=str(docker),
    )
    refused = bad_daemon_registry.get("agy").check_available(tmp_path)
    assert refused.available is False
    assert "Cannot connect to the Docker daemon" in (refused.reason or "")


def test_default_runner_factory_probes_failing_bare_binary_on_path(
    tmp_path: Path, monkeypatch
) -> None:
    failing = tmp_path / "broken-codex-probe"
    failing.write_text(
        "#!/bin/sh\necho 'codex runtime broken' >&2\nexit 1\n",
        encoding="utf-8",
    )
    failing.chmod(0o755)
    monkeypatch.setenv(
        "PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", "")
    )

    registry = build_default_runner_registry(codex_binary="broken-codex-probe")
    availability = registry.get("codex").check_available(tmp_path)

    assert availability.available is False
    assert "codex runtime broken" in (availability.reason or "")


def test_docker_preflight_accepts_host_repo_with_gitignored_env_file(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    (repo / ".gitignore").write_text(".env\n", encoding="utf-8")
    (repo / ".env").write_text("SECRET=value\n", encoding="utf-8")
    docker = tmp_path / "docker-probe"
    docker.write_text(
        """#!/bin/sh
if [ "$1" = "info" ]; then
  echo '"27.0"'
  exit 0
fi
if [ "$1" = "run" ]; then
  exit 0
fi
exit 2
""",
        encoding="utf-8",
    )
    docker.chmod(0o755)
    registry = build_default_runner_registry(
        docker_config=DockerRunnerConfig(enabled=True, image="runner:test"),
        docker_binary=str(docker),
    )

    availability = registry.get("agy").check_available(repo)

    assert availability.available is True, availability.reason


def test_preflight_skips_stage_that_will_be_skipped_without_compass_brain(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    builder = _PreflightRunner(
        "fake-builder",
        lambda request: RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Built."),
    )
    consolidator = _PreflightRunner(
        "fake-consolidator",
        lambda request: RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Done."),
        availability=AgentAvailability(available=False, reason="consolidator caído"),
    )
    cfg = FactoryConfig(
        db_path=tmp_path / "factory.db",
        worktree_base_dir=tmp_path / "worktrees",
        brain_path=None,
        commands=VerificationCommands(
            worktree_setup_cmd="N/A",
            test_cmd="N/A",
            lint_cmd="N/A",
            e2e_cmd="N/A",
        ),
        roles={
            "builder": RoleRoutingConfig(runner="fake-builder", model="model-a"),
            "consolidator": RoleRoutingConfig(runner="fake-consolidator", model="model-b"),
        },
        stages=(
            PipelineStageConfig(
                id="build",
                kind=StageKind.AGENT,
                role="builder",
                max_retries=1,
            ),
            PipelineStageConfig(
                id="consolidate",
                kind=StageKind.AGENT,
                role="consolidator",
                require_compass_brain=True,
                max_retries=1,
            ),
        ),
    )
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()
    registry = RunnerRegistry()
    registry.register("fake-builder", builder)
    registry.register("fake-consolidator", consolidator)
    orchestrator = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(tmp_path / "worktrees"),
        runner_registry=registry,
        checker=SubprocessChecker(),
    )

    task = orchestrator.enqueue_task(repo, "Tarea sin cerebro", cfg)
    completed = orchestrator.run_task(task.task_id, repo, cfg)

    assert completed.status == TaskStatus.COMPLETED, completed.error
    assert len(builder.calls) == 1
    assert consolidator.checked_workspaces == []
    assert consolidator.calls == []
    consolidate_step = next(
        step
        for step in store.list_step_runs(task.task_id)
        if step.stage_id == "consolidate"
    )
    assert consolidate_step.runner == "brain_gate"
    assert consolidate_step.status == "skipped_no_brain"


def test_preflight_stops_when_remaining_stage_role_is_not_configured(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    builder = _PreflightRunner(
        "fake-builder",
        lambda request: RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Built."),
    )
    cfg = FactoryConfig(
        db_path=tmp_path / "factory.db",
        worktree_base_dir=tmp_path / "worktrees",
        brain_path=None,
        commands=VerificationCommands(
            worktree_setup_cmd="N/A",
            test_cmd="N/A",
            lint_cmd="N/A",
            e2e_cmd="N/A",
        ),
        roles={"builder": RoleRoutingConfig(runner="fake-builder", model="model-a")},
        stages=(
            PipelineStageConfig(
                id="build",
                kind=StageKind.AGENT,
                role="builder",
                max_retries=1,
            ),
            PipelineStageConfig(
                id="review",
                kind=StageKind.AGENT,
                role="reviewer",
                read_only=True,
                max_retries=1,
            ),
        ),
    )
    orchestrator, _store = _make_orchestrator(tmp_path, builder)

    task = orchestrator.enqueue_task(repo, "Tarea sin rol", cfg)
    failed = orchestrator.run_task(task.task_id, repo, cfg)

    assert failed.status == TaskStatus.FAILED
    assert builder.calls == []
    assert "reviewer" in (failed.error or "")
    assert "review" in (failed.error or "")
    assert not (tmp_path / "worktrees").exists()
