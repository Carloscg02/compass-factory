from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from typer.testing import CliRunner

from compass_factory.adapters.docker_checker import DockerChecker
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.cli import _build_orchestrator, app
from compass_factory.core.models import (
    CommandCheckResult,
    FactoryConfig,
    PipelineStageConfig,
    RoleRoutingConfig,
    StageCheckReport,
    StageKind,
    VerificationCommands,
    VerifyDockerConfig,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.core.registry import RunnerRegistry
from compass_factory.ports.worktree_manager import WorktreeSnapshot

cli_runner = CliRunner()


class _LegacyChecker:
    """Fake checker accepting only the base 4 parameters."""

    def __init__(self) -> None:
        self.calls: list[tuple[Path, tuple[str, ...]]] = []

    def run_commands(
        self,
        workspace_dir: Path,
        commands: Sequence[str],
        command_config: VerificationCommands,
        timeout_sec: int,
    ) -> StageCheckReport:
        self.calls.append((workspace_dir, tuple(commands)))
        return StageCheckReport(
            passed=True,
            results=(
                CommandCheckResult(
                    command="pytest",
                    exit_code=0,
                    stdout="ok",
                    stderr="",
                    duration_sec=0.01,
                    passed=True,
                ),
            ),
            failure_summary=None,
        )


class _VerifyDockerAwareChecker:
    """Fake checker supporting extra_env and verify_docker."""

    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    def run_commands(
        self,
        workspace_dir: Path,
        commands: Sequence[str],
        command_config: VerificationCommands,
        timeout_sec: int,
        extra_env: dict[str, str] | None = None,
        verify_docker: VerifyDockerConfig | None = None,
    ) -> StageCheckReport:
        self.calls.append(
            {
                "workspace_dir": workspace_dir,
                "commands": tuple(commands),
                "extra_env": extra_env,
                "verify_docker": verify_docker,
            }
        )
        return StageCheckReport(
            passed=True,
            results=(
                CommandCheckResult(
                    command="pytest",
                    exit_code=0,
                    stdout="ok",
                    stderr="",
                    duration_sec=0.01,
                    passed=True,
                ),
            ),
            failure_summary=None,
        )


class _StubWorktreeManager:
    def candidate_digest(self, worktree_path: Path) -> str:
        return "a" * 64

    def create_worktree(
        self, repo_path: Path, task_id: str, base_ref: str = "HEAD"
    ) -> WorktreeSnapshot:
        raise NotImplementedError

    def remove_worktree(
        self, repo_path: Path, worktree_path: Path, *, delete_branch: bool = False
    ) -> None:
        return None

    def inspect_diff(
        self, worktree_path: Path, base_ref: str = "HEAD"
    ) -> tuple[tuple[str, ...], int, int]:
        return ((), 0, 0)

    def commit_changes(self, worktree_path: Path, message: str) -> str:
        return "deadbeef"


def _make_orchestrator(
    tmp_path: Path, checker: object
) -> tuple[SqliteTaskStore, SddPipelineOrchestrator]:
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()
    orch = SddPipelineOrchestrator(
        store=store,
        worktree_manager=_StubWorktreeManager(),  # type: ignore[arg-type]
        runner_registry=RunnerRegistry(),
        checker=checker,  # type: ignore[arg-type]
    )
    return store, orch


def test_orchestrator_propagates_verify_docker_and_preserves_legacy_checker(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    ws = tmp_path / "ws"
    ws.mkdir()

    verify_cfg = VerifyDockerConfig(enabled=True, image="compass-verify:1.0")
    cfg = FactoryConfig(
        db_path=tmp_path / "factory.db",
        worktree_base_dir=tmp_path / "worktrees",
        brain_path=None,
        commands=VerificationCommands(test_cmd="pytest"),
        roles={"builder": RoleRoutingConfig(runner="agy", model="default")},
        stages=(
            PipelineStageConfig(
                id="check",
                kind=StageKind.COMMAND,
                commands=("test_cmd",),
            ),
        ),
        verify_docker=verify_cfg,
    )

    legacy = _LegacyChecker()
    _store_1, orch_legacy = _make_orchestrator(tmp_path / "legacy", legacy)
    report_legacy = orch_legacy._run_checker_commands(
        worktree_path=ws,
        commands=("test_cmd",),
        config=cfg,
        extra_env={"COMPASS_ARTIFACTS_DIR": "/tmp/staging"},
    )
    assert report_legacy.passed is True
    assert legacy.calls == [(ws, ("test_cmd",))]

    aware = _VerifyDockerAwareChecker()
    store_2, orch_aware = _make_orchestrator(tmp_path / "aware", aware)
    report_aware = orch_aware._run_checker_commands(
        worktree_path=ws,
        commands=("test_cmd",),
        config=cfg,
        extra_env={"COMPASS_ARTIFACTS_DIR": "/tmp/staging"},
    )
    assert report_aware.passed is True
    assert aware.calls[0]["verify_docker"] == verify_cfg
    assert aware.calls[0]["extra_env"] == {"COMPASS_ARTIFACTS_DIR": "/tmp/staging"}

    # _run_enabled_command_checks (git_sync conflict re-checks) also propagates verify_docker
    ok, err = orch_aware._run_enabled_command_checks(ws, cfg)
    assert ok is True
    assert err is None
    assert len(aware.calls) == 2
    assert aware.calls[1]["verify_docker"] == verify_cfg

    # _run_command_stage records runner="docker_checker" when enabled, else "subprocess_checker"
    task_docker = store_2.create_task("task-docker", str(repo), "t1", "check")
    orch_aware._run_command_stage(
        task=task_docker,
        stage=cfg.stages[0],
        attempt=1,
        worktree_path=ws,
        config=cfg,
    )
    steps_docker = store_2.list_step_runs("task-docker")
    assert steps_docker[-1].runner == "docker_checker"

    cfg_native = FactoryConfig(
        db_path=tmp_path / "factory.db",
        worktree_base_dir=tmp_path / "worktrees",
        brain_path=None,
        commands=VerificationCommands(test_cmd="pytest"),
        stages=cfg.stages,
        verify_docker=VerifyDockerConfig(enabled=False),
    )
    task_native = store_2.create_task("task-native", str(repo), "t2", "check")
    orch_aware._run_command_stage(
        task=task_native,
        stage=cfg_native.stages[0],
        attempt=1,
        worktree_path=ws,
        config=cfg_native,
    )
    steps_native = store_2.list_step_runs("task-native")
    assert steps_native[-1].runner == "subprocess_checker"


def test_cli_build_orchestrator_uses_docker_checker_and_renders_verify_docker(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    verify_cfg = VerifyDockerConfig(
        enabled=True,
        image="compass-verify:ci",
        binary="podman",
        network="none",
        memory_limit="3g",
        cpus=2.0,
        pids_limit=512,
        shm_size="1g",
        docker_host="unix:///run/user/1234/podman.sock",
    )
    cfg = FactoryConfig(
        db_path=tmp_path / "factory.db",
        worktree_base_dir=tmp_path / "worktrees",
        brain_path=None,
        commands=VerificationCommands(),
        verify_docker=verify_cfg,
    )
    _store, orchestrator = _build_orchestrator(cfg)
    assert isinstance(orchestrator._checker, DockerChecker)
    assert orchestrator._checker._default_config == verify_cfg

    (repo / "factory.yaml").write_text(
        """
verify_docker:
  enabled: true
  image: "compass-verify:display"
  binary: "podman"
  network: "none"
  memory_limit: "4g"
  cpus: 2.5
  pids_limit: 512
  shm_size: "1g"
""",
        encoding="utf-8",
    )
    result = cli_runner.invoke(app, ["config", "--repo", str(repo)])
    assert result.exit_code == 0, result.output
    for expected in (
        "verify_docker.enabled",
        "verify_docker.image",
        "compass-verify:display",
        "verify_docker.binary",
        "podman",
        "verify_docker.network",
        "verify_docker.memory_limit",
        "4g",
        "verify_docker.cpus",
        "2.5",
        "verify_docker.pids_limit",
        "512",
        "verify_docker.shm_size",
        "1g",
    ):
        assert expected in result.stdout


def test_docker_checker_expands_extra_checks_into_isolated_docker_runs(
    tmp_path: Path, monkeypatch
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    commands_invoked: list[list[str]] = []

    class _Outcome:
        exit_code = 0
        stdout = "ok"
        stderr = ""
        duration_sec = 0.01
        timed_out = False
        not_found = False
        error = None

    def fake_execute(cmd, cwd, timeout_sec, env_overrides=None):  # type: ignore[no-untyped-def]
        del cwd, timeout_sec, env_overrides
        commands_invoked.append(list(cmd))
        return _Outcome()

    monkeypatch.setattr(
        "compass_factory.adapters.docker_checker.execute_subprocess",
        fake_execute,
    )

    checker = DockerChecker(default_config=VerifyDockerConfig(enabled=True, image="verify:img"))
    report = checker.run_commands(
        workspace_dir=ws,
        commands=("test_cmd", "extra_checks"),
        command_config=VerificationCommands(
            test_cmd="pytest -q",
            extra_checks=("npm --prefix web run test", "npm --prefix web run lint"),
        ),
        timeout_sec=30,
    )

    assert report.passed is True
    assert [r.command for r in report.results] == [
        "pytest -q",
        "npm --prefix web run test",
        "npm --prefix web run lint",
    ]
    assert len(commands_invoked) == 3
    assert commands_invoked[1][-3:] == ["sh", "-c", "npm --prefix web run test"]
    assert commands_invoked[2][-3:] == ["sh", "-c", "npm --prefix web run lint"]


def test_docker_checker_skips_e2e_cmd_when_prior_command_fails(
    tmp_path: Path, monkeypatch
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    commands_invoked: list[str] = []

    class _Outcome:
        def __init__(self, exit_code: int) -> None:
            self.exit_code = exit_code
            self.stdout = ""
            self.stderr = "boom" if exit_code else "ok"
            self.duration_sec = 0.01
            self.timed_out = False
            self.not_found = False
            self.error = None

    def fake_execute(cmd, cwd, timeout_sec, env_overrides=None):  # type: ignore[no-untyped-def]
        del cwd, timeout_sec, env_overrides
        shell_cmd = cmd[-1]
        commands_invoked.append(shell_cmd)
        return _Outcome(1 if "pytest" in shell_cmd else 0)

    monkeypatch.setattr(
        "compass_factory.adapters.docker_checker.execute_subprocess",
        fake_execute,
    )

    checker = DockerChecker(default_config=VerifyDockerConfig(enabled=True, image="verify:img"))
    report = checker.run_commands(
        workspace_dir=ws,
        commands=("test_cmd", "lint_cmd", "e2e_cmd"),
        command_config=VerificationCommands(
            test_cmd="pytest -q",
            lint_cmd="ruff check src",
            e2e_cmd="npm --prefix web run test:e2e",
        ),
        timeout_sec=30,
    )

    assert report.passed is False
    assert commands_invoked == ["pytest -q", "ruff check src"]
