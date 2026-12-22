from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest

from compass_factory.adapters.agy_runner import AgyCliRunner
from compass_factory.adapters.codex_runner import CodexCliRunner
from compass_factory.adapters.config_loader import load_factory_config
from compass_factory.adapters.docker_runner import (
    SECRET_ENV_DENYLIST,
    DockerAgentRunner,
    resolve_git_common_dir,
)
from compass_factory.adapters.opencode_runner import OpenCodeCliRunner
from compass_factory.adapters.runner_common import (
    CliAgentRunnerProtocol,
    ParsedCliPayload,
    SubprocessOutcome,
)
from compass_factory.core.models import (
    DockerMountSpec,
    DockerRunnerConfig,
    RunRequest,
    RunResult,
    RunStatus,
)


class _FutureGenericCliRunner:
    """Stub representing a future CLI provider implementing CliAgentRunnerProtocol."""

    name = "future-cli"

    def __init__(self, cooldown_sec: int = 300) -> None:
        self._cooldown_sec = cooldown_sec
        self.seen_requests: list[RunRequest] = []

    @property
    def default_cooldown_sec(self) -> int:
        return self._cooldown_sec

    def build_command(self, request: RunRequest) -> list[str]:
        self.seen_requests.append(request)
        mode = "ro" if request.read_only else "rw"
        return [
            "future-cli",
            "--cwd",
            str(request.workspace_dir),
            "--mode",
            mode,
            "--prompt",
            request.prompt,
        ]

    def parse_stdout(self, stdout: str) -> ParsedCliPayload:
        data = json.loads(stdout)
        return ParsedCliPayload(
            output=str(data.get("answer", "")),
            input_tokens=int(data.get("in", 0)),
            output_tokens=int(data.get("out", 0)),
            cached_tokens=0,
            cost_usd=float(data.get("cost", 0.0)),
            is_error=bool(data.get("failed", False)),
            error_message=data.get("err"),
        )

    def run(self, request: RunRequest) -> RunResult:
        raise NotImplementedError("DockerAgentRunner delegates via protocol methods")


def test_runners_implement_cli_agent_runner_protocol() -> None:
    agy = AgyCliRunner(default_cooldown_sec=420)
    opencode = OpenCodeCliRunner(default_cooldown_sec=240)
    future = _FutureGenericCliRunner(cooldown_sec=300)

    assert isinstance(agy, CliAgentRunnerProtocol)
    assert isinstance(opencode, CliAgentRunnerProtocol)
    assert isinstance(future, CliAgentRunnerProtocol)

    assert agy.default_cooldown_sec == 420
    assert opencode.default_cooldown_sec == 240
    assert agy.parse_stdout(json.dumps({"response": "ok"})).output == "ok"
    assert (
        opencode.parse_stdout(
            json.dumps({"type": "text", "part": {"text": "hello"}})
        ).output
        == "hello"
    )


def test_resolve_git_common_dir_handles_standard_and_worktree_repos(tmp_path: Path) -> None:
    no_git = tmp_path / "no-git"
    no_git.mkdir()
    assert resolve_git_common_dir(no_git) is None

    standard_repo = tmp_path / "standard"
    (standard_repo / ".git").mkdir(parents=True)
    assert resolve_git_common_dir(standard_repo) is None

    # Worktree with relative gitdir + commondir
    main_git = tmp_path / "main-repo" / ".git"
    wt_git_dir = main_git / "worktrees" / "task-1"
    wt_git_dir.mkdir(parents=True)
    (wt_git_dir / "commondir").write_text("../..\n", encoding="utf-8")

    wt_rel = tmp_path / "worktree-rel"
    wt_rel.mkdir()
    (wt_rel / ".git").write_text(
        "gitdir: ../main-repo/.git/worktrees/task-1\n",
        encoding="utf-8",
    )
    assert resolve_git_common_dir(wt_rel) == main_git.resolve()

    # Worktree with absolute gitdir and fallback worktrees/<name> without commondir
    main_git_2 = tmp_path / "main-repo-2" / ".git"
    wt_git_dir_2 = main_git_2 / "worktrees" / "task-2"
    wt_git_dir_2.mkdir(parents=True)

    wt_abs = tmp_path / "worktree-abs"
    wt_abs.mkdir()
    (wt_abs / ".git").write_text(f"gitdir: {wt_git_dir_2}\n", encoding="utf-8")
    assert resolve_git_common_dir(wt_abs) == main_git_2.resolve()

    # Missing target -> None
    wt_missing = tmp_path / "worktree-missing"
    wt_missing.mkdir()
    (wt_missing / ".git").write_text(
        f"gitdir: {tmp_path / 'does-not-exist'}\n",
        encoding="utf-8",
    )
    assert resolve_git_common_dir(wt_missing) is None

    # Gitdir resolving inside workspace_dir -> None
    wt_inside = tmp_path / "worktree-inside"
    internal_git = wt_inside / ".git-internal"
    internal_git.mkdir(parents=True)
    (wt_inside / ".git").write_text("gitdir: .git-internal\n", encoding="utf-8")
    assert resolve_git_common_dir(wt_inside) is None


def test_docker_runner_builds_hardened_command_ro_rw_and_worktree_mount(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    main_git = tmp_path / "origin-repo" / ".git"
    wt_meta = main_git / "worktrees" / "wt-1"
    wt_meta.mkdir(parents=True)
    (wt_meta / "commondir").write_text("../..\n", encoding="utf-8")

    workspace = tmp_path / "wt-1"
    workspace.mkdir()
    (workspace / ".git").write_text(f"gitdir: {wt_meta}\n", encoding="utf-8")

    captured_calls: list[dict[str, object]] = []

    def fake_execute_subprocess(
        cmd: list[str],
        cwd: Path,
        timeout_sec: int,
        env_overrides: dict[str, str] | None = None,
        **_kwargs: object,
    ) -> SubprocessOutcome:
        captured_calls.append(
            {
                "cmd": cmd,
                "cwd": cwd,
                "timeout_sec": timeout_sec,
                "env_overrides": env_overrides,
            }
        )
        return SubprocessOutcome(
            exit_code=0,
            stdout=json.dumps({"answer": "done", "in": 10, "out": 5, "cost": 0.01}),
            stderr="",
            duration_sec=0.25,
            timed_out=False,
            not_found=False,
            error=None,
        )

    monkeypatch.setattr(
        "compass_factory.adapters.docker_runner.execute_subprocess",
        fake_execute_subprocess,
    )

    inner = _FutureGenericCliRunner()
    config = DockerRunnerConfig(
        enabled=True,
        image="compass-runner:test",
        network="bridge",
        memory_limit="2g",
        cpus=1.5,
        pids_limit=128,
        user="1001:1001",
        workdir_container="/workspace",
        remove_container=True,
        cleanup_timeout_sec=5,
        extra_mounts=(
            DockerMountSpec(source="/opt/cache", target="/cache", read_only=True),
        ),
    )
    runner = DockerAgentRunner(inner=inner, config=config)

    res_ro = runner.run(
        RunRequest(workspace_dir=workspace, prompt="inspect", timeout_sec=90, read_only=True)
    )
    assert res_ro.status == RunStatus.SUCCESS
    assert res_ro.output == "done"
    assert res_ro.input_tokens == 10
    assert res_ro.output_tokens == 5
    assert res_ro.cost_usd == 0.01
    assert res_ro.runner == "future-cli"

    cmd_ro = captured_calls[0]["cmd"]
    assert isinstance(cmd_ro, list)
    assert cmd_ro[:3] == ["docker", "run", "--rm"]
    name_idx = cmd_ro.index("--name")
    assert re.fullmatch(r"compass-turn-[0-9a-f]{12}", cmd_ro[name_idx + 1])
    assert "--cap-drop=ALL" in cmd_ro
    assert "--security-opt" in cmd_ro
    assert "no-new-privileges:true" in cmd_ro
    assert not any(tok.startswith("seccomp=") for tok in cmd_ro)
    assert cmd_ro[cmd_ro.index("--memory") + 1] == "2g"
    assert cmd_ro[cmd_ro.index("--cpus") + 1] == "1.5"
    assert cmd_ro[cmd_ro.index("--pids-limit") + 1] == "128"
    assert cmd_ro[cmd_ro.index("--network") + 1] == "bridge"
    assert cmd_ro[cmd_ro.index("--user") + 1] == "1001:1001"
    assert cmd_ro[cmd_ro.index("--workdir") + 1] == "/workspace"
    assert f"{workspace}:/workspace:ro" in cmd_ro
    assert f"{main_git.resolve()}:{main_git.resolve()}:ro" in cmd_ro
    assert "/opt/cache:/cache:ro" in cmd_ro

    assert inner.seen_requests[0].workspace_dir == Path("/workspace")
    img_idx = cmd_ro.index("compass-runner:test")
    assert cmd_ro[img_idx + 1 :] == [
        "future-cli",
        "--cwd",
        "/workspace",
        "--mode",
        "ro",
        "--prompt",
        "inspect",
    ]

    # Verify read_only=False mounts :rw and omits --rm when remove_container=False
    runner_rw = DockerAgentRunner(
        inner=OpenCodeCliRunner(),
        config=DockerRunnerConfig(enabled=True, remove_container=False, user=None),
    )
    runner_rw.run(
        RunRequest(workspace_dir=workspace, prompt="edit", timeout_sec=90, read_only=False)
    )
    cmd_rw = captured_calls[1]["cmd"]
    assert isinstance(cmd_rw, list)
    assert "--rm" not in cmd_rw
    expected_user = f"{os.getuid()}:{os.getgid()}"
    assert cmd_rw[cmd_rw.index("--user") + 1] == expected_user
    assert f"{workspace}:/workspace:rw" in cmd_rw
    assert f"{main_git.resolve()}:{main_git.resolve()}:rw" in cmd_rw
    assert "--dir" in cmd_rw
    assert cmd_rw[cmd_rw.index("--dir") + 1] == "/workspace"


def test_docker_runner_filters_secret_env_and_forbidden_mounts_in_runtime(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()

    for secret_key in SECRET_ENV_DENYLIST:
        monkeypatch.setenv(secret_key, f"secret-{secret_key}")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-allowed-123")

    captured_cmds: list[list[str]] = []

    def fake_execute_subprocess(
        cmd: list[str],
        cwd: Path,
        timeout_sec: int,
        env_overrides: dict[str, str] | None = None,
        **_kwargs: object,
    ) -> SubprocessOutcome:
        captured_cmds.append(cmd)
        return SubprocessOutcome(0, json.dumps({"response": "ok"}), "", 0.1, False, False, None)

    monkeypatch.setattr(
        "compass_factory.adapters.docker_runner.execute_subprocess",
        fake_execute_subprocess,
    )

    # Construct DockerRunnerConfig directly bypassing CascadeConfigLoader
    config = DockerRunnerConfig(
        enabled=True,
        extra_mounts=(
            DockerMountSpec(source="/var/run/docker.sock", target="/var/run/docker.sock"),
            DockerMountSpec(source="/host/app/.env", target="/mnt/.env"),
            DockerMountSpec(source="/host/app/.env.local", target="/mnt/config"),
            DockerMountSpec(source="relative/host", target="/mnt/rel_src"),
            DockerMountSpec(source="/opt/rel_tgt", target="relative/container"),
            DockerMountSpec(source="/opt/safe", target="/safe", read_only=True),
        ),
        env_passthrough=(
            "OPENAI_API_KEY",
            "COMPASS_TELEGRAM_BOT_TOKEN",
            "TELEGRAM_BOT_TOKEN",
            "GH_TOKEN",
            "GITHUB_TOKEN",
        ),
    )
    runner = DockerAgentRunner(inner=AgyCliRunner(), config=config)
    runner.run(
        RunRequest(
            workspace_dir=workspace,
            prompt="hello",
            env_overrides={
                "SAFE_OVERRIDE": "yes",
                "GH_TOKEN": "leaked-override",
                "TELEGRAM_BOT_TOKEN": "leaked-override-2",
            },
        )
    )

    cmd = captured_cmds[0]
    mount_args = [cmd[idx + 1] for idx, tok in enumerate(cmd[:-1]) if tok == "-v"]
    env_args = [cmd[idx + 1] for idx, tok in enumerate(cmd[:-1]) if tok == "-e"]

    assert all("docker.sock" not in m and ".env" not in m for m in mount_args)
    assert all("relative/host" not in m and "relative/container" not in m for m in mount_args)
    assert "/opt/safe:/safe:ro" in mount_args

    env_keys = {entry.split("=", 1)[0] for entry in env_args}
    for secret_key in SECRET_ENV_DENYLIST:
        assert secret_key not in env_keys
    assert "OPENAI_API_KEY=sk-allowed-123" in env_args
    assert "SAFE_OVERRIDE=yes" in env_args


def test_docker_runner_timeout_cleanup_and_cooldown_error_handling(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()

    recorded: list[tuple[list[str], int]] = []

    def fake_timeout_then_cleanup_error(
        cmd: list[str],
        cwd: Path,
        timeout_sec: int,
        env_overrides: dict[str, str] | None = None,
        **_kwargs: object,
    ) -> SubprocessOutcome:
        recorded.append((cmd, timeout_sec))
        if len(recorded) == 1:
            return SubprocessOutcome(
                exit_code=-1,
                stdout="",
                stderr="",
                duration_sec=10.0,
                timed_out=True,
                not_found=False,
                error="Command timed out after 10s",
            )
        raise RuntimeError("docker rm failed")

    monkeypatch.setattr(
        "compass_factory.adapters.docker_runner.execute_subprocess",
        fake_timeout_then_cleanup_error,
    )

    runner = DockerAgentRunner(
        inner=AgyCliRunner(),
        config=DockerRunnerConfig(enabled=True, cleanup_timeout_sec=7),
    )
    timeout_res = runner.run(RunRequest(workspace_dir=workspace, prompt="slow", timeout_sec=10))
    assert timeout_res.status == RunStatus.TIMEOUT
    assert len(recorded) == 2
    run_cmd, run_timeout = recorded[0]
    cleanup_cmd, cleanup_timeout = recorded[1]
    container_name = run_cmd[run_cmd.index("--name") + 1]
    assert run_timeout == 10
    assert cleanup_cmd == ["docker", "rm", "-f", container_name]
    assert cleanup_timeout == 7

    # Cooldown and non-zero error
    def fake_cooldown(
        cmd: list[str],
        cwd: Path,
        timeout_sec: int,
        env_overrides: dict[str, str] | None = None,
        **_kwargs: object,
    ) -> SubprocessOutcome:
        return SubprocessOutcome(
            exit_code=1,
            stdout="",
            stderr="HTTP 429 rate limit Retry-After: 90s",
            duration_sec=0.2,
            timed_out=False,
            not_found=False,
            error=None,
        )

    monkeypatch.setattr(
        "compass_factory.adapters.docker_runner.execute_subprocess",
        fake_cooldown,
    )
    cooldown_res = runner.run(RunRequest(workspace_dir=workspace, prompt="rate"))
    assert cooldown_res.status == RunStatus.COOLDOWN
    assert cooldown_res.retry_after_sec == 90

    def fake_error(
        cmd: list[str],
        cwd: Path,
        timeout_sec: int,
        env_overrides: dict[str, str] | None = None,
        **_kwargs: object,
    ) -> SubprocessOutcome:
        return SubprocessOutcome(
            exit_code=125,
            stdout="",
            stderr="docker daemon error",
            duration_sec=0.1,
            timed_out=False,
            not_found=False,
            error=None,
        )

    monkeypatch.setattr(
        "compass_factory.adapters.docker_runner.execute_subprocess",
        fake_error,
    )
    err_res = runner.run(RunRequest(workspace_dir=workspace, prompt="fail"))
    assert err_res.status == RunStatus.ERROR
    assert err_res.exit_code == 125
    assert err_res.error == "docker daemon error"


def test_docker_runner_seccomp_profile_handling(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    req = RunRequest(workspace_dir=workspace, prompt="check")

    cfg_unconfined = DockerRunnerConfig(enabled=True, seccomp_profile="unconfined")
    cmd_unconfined = DockerAgentRunner(
        inner=AgyCliRunner(),
        config=cfg_unconfined,
    ).build_docker_command(req, "compass-turn-seccomp-1")
    assert "--cap-drop=ALL" in cmd_unconfined
    assert "no-new-privileges:true" in cmd_unconfined
    assert "seccomp=unconfined" in cmd_unconfined

    cfg_custom = DockerRunnerConfig(enabled=True, seccomp_profile="/etc/docker/seccomp.json")
    cmd_custom = DockerAgentRunner(
        inner=AgyCliRunner(),
        config=cfg_custom,
    ).build_docker_command(req, "compass-turn-seccomp-2")
    assert "seccomp=/etc/docker/seccomp.json" in cmd_custom

    for bad_profile in ("relative/seccomp.json", "/host/.env", "   "):
        cfg_bad = DockerRunnerConfig(enabled=True, seccomp_profile=bad_profile)
        cmd_bad = DockerAgentRunner(
            inner=AgyCliRunner(),
            config=cfg_bad,
        ).build_docker_command(req, "compass-turn-seccomp-bad")
        assert not any(tok.startswith("seccomp=") for tok in cmd_bad)


def test_docker_runner_binary_and_docker_host_isolation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()

    monkeypatch.setenv("DOCKER_HOST", "unix:///var/run/docker.sock")

    calls: list[dict[str, object]] = []

    def fake_execute_subprocess(
        cmd: list[str],
        cwd: Path,
        timeout_sec: int,
        env_overrides: dict[str, str] | None = None,
        **_kwargs: object,
    ) -> SubprocessOutcome:
        calls.append(
            {
                "cmd": cmd,
                "cwd": cwd,
                "timeout_sec": timeout_sec,
                "env_overrides": env_overrides,
            }
        )
        if len(calls) == 1:
            return SubprocessOutcome(
                exit_code=-1,
                stdout="",
                stderr="",
                duration_sec=5.0,
                timed_out=True,
                not_found=False,
                error="Command timed out after 5s",
            )
        return SubprocessOutcome(0, json.dumps({"response": "ok"}), "", 0.1, False, False, None)

    monkeypatch.setattr(
        "compass_factory.adapters.docker_runner.execute_subprocess",
        fake_execute_subprocess,
    )

    cfg = DockerRunnerConfig(
        enabled=True,
        binary="podman",
        docker_host="unix:///run/user/2000/podman.sock",
        env_passthrough=("DOCKER_HOST",),
    )
    runner = DockerAgentRunner(inner=AgyCliRunner(), config=cfg)
    res = runner.run(
        RunRequest(
            workspace_dir=workspace,
            prompt="hello",
            timeout_sec=5,
            env_overrides={"DOCKER_HOST": "unix:///leaked.sock", "SAFE": "1"},
        )
    )
    assert res.status == RunStatus.TIMEOUT
    assert len(calls) == 2

    run_cmd = calls[0]["cmd"]
    cleanup_cmd = calls[1]["cmd"]
    assert isinstance(run_cmd, list)
    assert isinstance(cleanup_cmd, list)
    assert run_cmd[0] == "podman"
    assert cleanup_cmd[:3] == ["podman", "rm", "-f"]
    assert calls[0]["env_overrides"] == {"DOCKER_HOST": "unix:///run/user/2000/podman.sock"}
    assert calls[1]["env_overrides"] == {"DOCKER_HOST": "unix:///run/user/2000/podman.sock"}
    env_args = [run_cmd[idx + 1] for idx, tok in enumerate(run_cmd[:-1]) if tok == "-e"]
    assert not any(entry.startswith("DOCKER_HOST=") for entry in env_args)
    assert "SAFE=1" in env_args

    # Explicit docker_binary overrides config.binary
    explicit_runner = DockerAgentRunner(
        inner=AgyCliRunner(),
        config=cfg,
        docker_binary="docker-custom",
    )
    explicit_runner.run(RunRequest(workspace_dir=workspace, prompt="hello", timeout_sec=5))
    assert calls[2]["cmd"][0] == "docker-custom"
    assert calls[2]["env_overrides"] == {"DOCKER_HOST": "unix:///run/user/2000/podman.sock"}



def test_only_selected_runner_receives_session_mount(tmp_path: Path) -> None:
    (tmp_path / "factory.yaml").write_text(
        """
docker:
  enabled: true
  extra_mounts:
    - {source: /opt/session, target: /root/.codex, runner: codex}
    - {source: /opt/tools, target: /tools, read_only: true}
""",
        encoding="utf-8",
    )
    config = load_factory_config(tmp_path).docker
    req = RunRequest(workspace_dir=tmp_path, prompt="check")
    codex = DockerAgentRunner(CodexCliRunner(), config).build_docker_command(req, "codex-test")
    agy = DockerAgentRunner(AgyCliRunner(), config).build_docker_command(req, "agy-test")
    assert "/opt/session:/root/.codex:rw" in codex
    assert all("/opt/session" not in arg for arg in agy)
    assert "/opt/tools:/tools:ro" in codex and "/opt/tools:/tools:ro" in agy


def test_rootless_cap_only_for_codex_on_verified_daemon(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = []

    def docker(cmd, cwd, timeout_sec, env_overrides, **_kwargs):
        calls.append((cmd, env_overrides))
        stdout = '["name=seccomp,profile=builtin","name=rootless"]' if cmd[1] == "info" else "ok"
        return SubprocessOutcome(0, stdout, "", 0, False, False, None)

    monkeypatch.setattr("compass_factory.adapters.docker_runner.execute_subprocess", docker)
    config = DockerRunnerConfig(
        user="0:0", codex_rootless_setfcap=True, docker_host="unix:///run/user/1002/docker.sock"
    )
    request = RunRequest(workspace_dir=tmp_path, prompt="hi")
    result = DockerAgentRunner(CodexCliRunner(), config).run(request)
    assert result.status == RunStatus.SUCCESS
    assert len(calls) == 2
    (probe, probe_env), (cmd, run_env) = calls
    assert probe == ["docker", "info", "--format", "{{json .SecurityOptions}}"]
    assert probe_env == run_env == {"DOCKER_HOST": config.docker_host}
    assert "--cap-add=SETFCAP" in cmd and "--cap-drop=ALL" in cmd
    assert "no-new-privileges:true" in cmd and "--sandbox" in cmd
    for inner, cfg in [(AgyCliRunner(), config), (CodexCliRunner(), DockerRunnerConfig())]:
        calls.clear()
        DockerAgentRunner(inner, cfg).run(request)
        assert len(calls) == 1
        assert "--cap-add=SETFCAP" not in calls[0][0]


@pytest.mark.parametrize(
    ("user", "stdout", "code"),
    [
        ("0:0", '["name=not-rootless"]', 0),
        ("0:0", '["name=rootless"]', 1),
        ("0:0", "malformed", 0),
        ("0:0", '"name=rootless"', 0),
        ("1:1", '["name=rootless"]', 0),
    ],
)
def test_codex_rootless_preflight_rejects_unconfirmed_execution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, user: str, stdout: str, code: int
) -> None:
    def docker(cmd, cwd, timeout_sec, env_overrides):
        assert cmd[1] == "info"
        return SubprocessOutcome(code, stdout, "", 0, False, False, None)

    monkeypatch.setattr("compass_factory.adapters.docker_runner.execute_subprocess", docker)
    config = DockerRunnerConfig(user=user, codex_rootless_setfcap=True)
    result = DockerAgentRunner(CodexCliRunner(), config).run(
        RunRequest(workspace_dir=tmp_path, prompt="hi")
    )
    assert result.status == RunStatus.ERROR
    assert "rootless" in (result.error or "")
