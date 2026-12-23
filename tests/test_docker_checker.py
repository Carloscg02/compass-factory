from __future__ import annotations

import re
from pathlib import Path

import pytest

from compass_factory.adapters.docker_checker import DockerChecker
from compass_factory.adapters.docker_runner import SECRET_ENV_DENYLIST
from compass_factory.adapters.runner_common import SubprocessOutcome
from compass_factory.core.models import (
    CommandCheckResult,
    DockerMountSpec,
    StageCheckReport,
    VerificationCommands,
    VerifyDockerConfig,
)
from compass_factory.ports.deterministic_checker import DeterministicCheckerPort


class _FakeFallbackChecker:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    def run_commands(
        self,
        workspace_dir: Path,
        commands: list[str] | tuple[str, ...],
        command_config: VerificationCommands,
        timeout_sec: int,
        extra_env: dict[str, str] | None = None,
    ) -> StageCheckReport:
        self.calls.append(
            {
                "workspace_dir": workspace_dir,
                "commands": tuple(commands),
                "command_config": command_config,
                "timeout_sec": timeout_sec,
                "extra_env": extra_env,
            }
        )
        return StageCheckReport(
            passed=True,
            results=(
                CommandCheckResult(
                    command="fallback",
                    exit_code=0,
                    stdout="ok",
                    stderr="",
                    duration_sec=0.1,
                    passed=True,
                ),
            ),
            failure_summary=None,
        )


def test_docker_checker_implements_port_and_delegates_when_disabled(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    fallback = _FakeFallbackChecker()
    checker = DockerChecker(
        default_config=VerifyDockerConfig(enabled=False),
        fallback=fallback,
    )
    port_ref: DeterministicCheckerPort = checker
    assert callable(port_ref.run_commands)

    cmds_cfg = VerificationCommands(test_cmd="pytest", lint_cmd="ruff check src tests")
    report = checker.run_commands(
        workspace_dir=workspace,
        commands=("test_cmd", "lint_cmd"),
        command_config=cmds_cfg,
        timeout_sec=120,
        extra_env={"COMPASS_ARTIFACTS_DIR": str(tmp_path / "staging")},
    )
    assert report.passed is True
    assert len(fallback.calls) == 1
    assert fallback.calls[0]["commands"] == ("test_cmd", "lint_cmd")
    assert fallback.calls[0]["timeout_sec"] == 120


def test_docker_checker_call_override_preempts_default_config(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    fallback = _FakeFallbackChecker()
    captured_cmds: list[list[str]] = []

    def fake_execute_subprocess(
        cmd: list[str],
        cwd: Path,
        timeout_sec: int,
        env_overrides: dict[str, str] | None = None,
    ) -> SubprocessOutcome:
        captured_cmds.append(cmd)
        return SubprocessOutcome(0, "passed", "", 0.2, False, False, None)

    monkeypatch.setattr(
        "compass_factory.adapters.docker_checker.execute_subprocess",
        fake_execute_subprocess,
    )

    checker = DockerChecker(
        default_config=VerifyDockerConfig(enabled=False, image="default-img:1"),
        fallback=fallback,
    )
    report = checker.run_commands(
        workspace_dir=workspace,
        commands=("test_cmd", "e2e_cmd"),
        command_config=VerificationCommands(test_cmd="pytest -q", e2e_cmd="N/A"),
        timeout_sec=60,
        verify_docker=VerifyDockerConfig(enabled=True, image="repo-verify:2"),
    )
    assert report.passed is True
    assert len(fallback.calls) == 0
    assert len(captured_cmds) == 1
    assert "repo-verify:2" in captured_cmds[0]
    assert captured_cmds[0][-3:] == ["sh", "-c", "pytest -q"]

    # Calling with enabled=False override falls back even if default_config.enabled is True
    checker_enabled_default = DockerChecker(
        default_config=VerifyDockerConfig(enabled=True, image="default-img:1"),
        fallback=fallback,
    )
    checker_enabled_default.run_commands(
        workspace_dir=workspace,
        commands=("test_cmd",),
        command_config=VerificationCommands(),
        timeout_sec=60,
        verify_docker=VerifyDockerConfig(enabled=False),
    )
    assert len(fallback.calls) == 1


def test_docker_checker_hardened_flags_worktree_artifacts_and_filtering(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    main_git = tmp_path / "origin-repo" / ".git"
    wt_meta = main_git / "worktrees" / "wt-verify"
    wt_meta.mkdir(parents=True)
    (wt_meta / "commondir").write_text("../..\n", encoding="utf-8")

    workspace = tmp_path / "wt-verify"
    workspace.mkdir()
    (workspace / ".git").write_text(f"gitdir: {wt_meta}\n", encoding="utf-8")

    staging_dir = tmp_path / "artifacts-staging"
    staging_dir.mkdir()
    node_modules_cache = tmp_path / "web-node-modules"
    node_modules_cache.mkdir()

    for secret_key in SECRET_ENV_DENYLIST:
        monkeypatch.setenv(secret_key, f"secret-{secret_key}")
    monkeypatch.setenv("DOCKER_HOST", "unix:///var/run/docker.sock")
    monkeypatch.setenv("CI", "true")

    calls: list[dict[str, object]] = []

    def fake_execute_subprocess(
        cmd: list[str],
        cwd: Path,
        timeout_sec: int,
        env_overrides: dict[str, str] | None = None,
    ) -> SubprocessOutcome:
        calls.append(
            {
                "cmd": cmd,
                "cwd": cwd,
                "timeout_sec": timeout_sec,
                "env_overrides": env_overrides,
            }
        )
        return SubprocessOutcome(0, "ok", "", 0.3, False, False, None)

    monkeypatch.setattr(
        "compass_factory.adapters.docker_checker.execute_subprocess",
        fake_execute_subprocess,
    )

    cfg = VerifyDockerConfig(
        enabled=True,
        image="compass-verify:latest",
        binary="podman",
        docker_host="unix:///run/user/1002/docker.sock",
        network="none",
        memory_limit="2g",
        cpus=1.5,
        pids_limit=256,
        shm_size="512m",
        user="1002:1002",
        workdir_container="/workspace",
        artifacts_container_dir="/compass-artifacts",
        remove_container=True,
        seccomp_profile="/etc/seccomp/verify.json",
        extra_mounts=(
            DockerMountSpec(source="/opt/session", target="/root/.codex", runner="codex"),
            DockerMountSpec(source="/var/run/docker.sock", target="/var/run/docker.sock"),
            DockerMountSpec(source="/opt/app/.env", target="/mnt/.env"),
            DockerMountSpec(source="/opt/app/.env.prod", target="/mnt/env"),
            DockerMountSpec(source="relative/src", target="/mnt/rel"),
            DockerMountSpec(
                source=str(node_modules_cache),
                target="/opt/web-node-modules",
                read_only=True,
            ),
        ),
        env_passthrough=("CI", "GH_TOKEN", "DOCKER_HOST"),
    )
    checker = DockerChecker(default_config=cfg)
    report = checker.run_commands(
        workspace_dir=workspace,
        commands=("test_cmd", "  ", "N/A"),
        command_config=VerificationCommands(test_cmd="pytest tests/"),
        timeout_sec=180,
        extra_env={
            "COMPASS_ARTIFACTS_DIR": str(staging_dir),
            "GITHUB_TOKEN": "leaked-token",
            "DOCKER_HOST": "unix:///leaked.sock",
            "CUSTOM_VAR": "abc",
        },
    )
    assert report.passed is True
    assert len(calls) == 1

    cmd = calls[0]["cmd"]
    assert isinstance(cmd, list)
    assert cmd[:3] == ["podman", "run", "--rm"]
    name_idx = cmd.index("--name")
    assert re.fullmatch(r"compass-verify-[0-9a-f]{12}", cmd[name_idx + 1])
    assert "--cap-drop=ALL" in cmd
    assert "no-new-privileges:true" in cmd
    assert "seccomp=/etc/seccomp/verify.json" in cmd
    assert cmd[cmd.index("--user") + 1] == "1002:1002"
    assert cmd[cmd.index("--memory") + 1] == "2g"
    assert cmd[cmd.index("--cpus") + 1] == "1.5"
    assert cmd[cmd.index("--pids-limit") + 1] == "256"
    assert cmd[cmd.index("--shm-size") + 1] == "512m"
    assert cmd[cmd.index("--network") + 1] == "none"
    assert cmd[cmd.index("--workdir") + 1] == "/workspace"
    assert cmd[-4:] == ["compass-verify:latest", "sh", "-c", "pytest tests/"]

    mount_args = [cmd[idx + 1] for idx, tok in enumerate(cmd[:-1]) if tok == "-v"]
    assert f"{workspace}:/workspace:rw" in mount_args
    assert f"{main_git.resolve()}:{main_git.resolve()}:ro" in mount_args
    assert f"{staging_dir}:/compass-artifacts:rw" in mount_args
    assert f"{node_modules_cache}:/opt/web-node-modules:ro" in mount_args
    assert all("/opt/session" not in m for m in mount_args)
    assert all("docker.sock" not in m and ".env" not in m for m in mount_args)
    assert all("relative/src" not in m for m in mount_args)

    env_args = [cmd[idx + 1] for idx, tok in enumerate(cmd[:-1]) if tok == "-e"]
    assert "COMPASS_ARTIFACTS_DIR=/compass-artifacts" in env_args
    assert str(staging_dir) not in " ".join(env_args)
    assert "CI=true" in env_args
    assert "CUSTOM_VAR=abc" in env_args
    env_keys = {entry.split("=", 1)[0] for entry in env_args}
    assert "DOCKER_HOST" not in env_keys
    for secret_key in SECRET_ENV_DENYLIST:
        assert secret_key not in env_keys

    assert calls[0]["env_overrides"] == {"DOCKER_HOST": "unix:///run/user/1002/docker.sock"}


def test_docker_checker_timeout_cleanup_and_failure_summary(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()

    calls: list[dict[str, object]] = []

    def fake_execute_subprocess(
        cmd: list[str],
        cwd: Path,
        timeout_sec: int,
        env_overrides: dict[str, str] | None = None,
    ) -> SubprocessOutcome:
        calls.append({"cmd": cmd, "timeout_sec": timeout_sec, "env_overrides": env_overrides})
        if len(calls) == 1:
            return SubprocessOutcome(
                exit_code=-1,
                stdout="",
                stderr="",
                duration_sec=10.0,
                timed_out=True,
                not_found=False,
                error="Command timed out after 10s",
            )
        if len(calls) == 2:
            return SubprocessOutcome(0, "", "", 0.05, False, False, None)
        return SubprocessOutcome(
            exit_code=1,
            stdout="",
            stderr="ruff lint failed",
            duration_sec=0.4,
            timed_out=False,
            not_found=False,
            error=None,
        )

    monkeypatch.setattr(
        "compass_factory.adapters.docker_checker.execute_subprocess",
        fake_execute_subprocess,
    )

    cfg = VerifyDockerConfig(
        enabled=True,
        image="compass-verify:latest",
        binary="docker",
        docker_host="unix:///run/user/1002/docker.sock",
        shm_size=None,
        cleanup_timeout_sec=9,
    )
    checker = DockerChecker(default_config=cfg)
    report = checker.run_commands(
        workspace_dir=workspace,
        commands=("test_cmd", "lint_cmd"),
        command_config=VerificationCommands(test_cmd="pytest", lint_cmd="ruff check src"),
        timeout_sec=10,
    )

    assert report.passed is False
    assert len(report.results) == 2
    assert report.results[0].passed is False
    assert "Command timed out after 10s" in report.results[0].stderr
    assert report.results[1].passed is False
    assert report.failure_summary is not None
    assert "pytest" in report.failure_summary
    assert "ruff lint failed" in report.failure_summary

    assert len(calls) == 3
    run_cmd = calls[0]["cmd"]
    rm_cmd = calls[1]["cmd"]
    assert isinstance(run_cmd, list)
    assert "--shm-size" not in run_cmd
    container_name = run_cmd[run_cmd.index("--name") + 1]
    assert rm_cmd == ["docker", "rm", "-f", container_name]
    assert calls[1]["timeout_sec"] == 9
    assert calls[1]["env_overrides"] == {"DOCKER_HOST": "unix:///run/user/1002/docker.sock"}


def test_docker_checker_artifacts_container_dir_does_not_scan_host_fs(tmp_path: Path) -> None:
    """Container target artifacts_container_dir must not be rejected due to host fs contents."""
    workspace = tmp_path / "ws"
    workspace.mkdir()
    staging = tmp_path / "staging"
    staging.mkdir()
    large_host_dir = tmp_path / "host-artifacts-dir"
    large_host_dir.mkdir()
    for idx in range(1030):
        (large_host_dir / f"entry_{idx}").write_text("ok", encoding="utf-8")

    checker = DockerChecker()
    cfg = VerifyDockerConfig(
        enabled=True,
        image="verify:test",
        artifacts_container_dir=str(large_host_dir),
    )
    cmd = checker.build_docker_command(
        workspace_dir=workspace,
        resolved_cmd="pytest",
        container_name="test-artifacts",
        config=cfg,
        extra_env={"COMPASS_ARTIFACTS_DIR": str(staging)},
    )
    assert f"{staging}:{large_host_dir}:rw" in cmd
    assert f"COMPASS_ARTIFACTS_DIR={large_host_dir}" in cmd


def test_real_git_worktree_mount_survives_large_object_store(tmp_path: Path) -> None:
    import subprocess

    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.com",
            "commit",
            "-q",
            "--allow-empty",
            "-m",
            "initial",
        ],
        check=True,
    )
    workspace = tmp_path / "worktree"
    subprocess.run(
        ["git", "-C", str(repo), "worktree", "add", "-q", "--detach", str(workspace)], check=True
    )
    objects = repo / ".git" / "objects" / "ab"
    objects.mkdir(exist_ok=True)
    for index in range(1100):
        (objects / f"{index:038x}").write_bytes(b"synthetic object")

    checker = DockerChecker()
    config = VerifyDockerConfig(enabled=True)
    cmd = checker.build_docker_command(workspace, "git status", "test", config)
    common = (repo / ".git").resolve()
    assert f"{common}:{common}:ro" in cmd

    (common / ".git-credentials").write_text("synthetic", encoding="utf-8")
    cmd = checker.build_docker_command(workspace, "git status", "test", config)
    assert f"{common}:{common}:ro" not in cmd


@pytest.mark.parametrize(
    "secret", [".git-credentials", ".netrc", ".ssh/key", ".config/gh/hosts.yml"]
)
def test_workspace_mount_rejects_credential_stores(tmp_path: Path, secret: str) -> None:
    path = tmp_path / "nested" / secret
    path.parent.mkdir(parents=True)
    path.write_text("synthetic", encoding="utf-8")
    with pytest.raises(ValueError, match="workspace"):
        DockerChecker().build_docker_command(tmp_path, "git status", "test", VerifyDockerConfig())
