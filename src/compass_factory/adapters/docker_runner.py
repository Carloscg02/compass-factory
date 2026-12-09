"""Decorator AgentRunnerPort running CLI agent runners in hardened ephemeral Docker containers."""

from __future__ import annotations

import os
import uuid
from dataclasses import replace
from pathlib import Path, PurePosixPath

from compass_factory.adapters.runner_common import (
    CliAgentRunnerProtocol,
    execute_subprocess,
    normalize_subprocess_outcome,
)
from compass_factory.core.models import (
    DockerRunnerConfig,
    RunRequest,
    RunResult,
)

SECRET_ENV_DENYLIST: frozenset[str] = frozenset(
    {
        "COMPASS_TELEGRAM_BOT_TOKEN",
        "TELEGRAM_BOT_TOKEN",
        "GH_TOKEN",
        "GITHUB_TOKEN",
    }
)


def is_forbidden_mount_path(path_value: str) -> bool:
    """Return True if a mount path references docker.sock or any .env file."""
    for part in PurePosixPath(path_value).parts:
        lowered = part.lower()
        if lowered == "docker.sock" or lowered == ".env" or lowered.startswith(".env."):
            return True
    return False


def is_valid_seccomp_profile(profile: str) -> bool:
    """Return True when a configured seccomp profile is 'unconfined' or a safe absolute path."""
    stripped = profile.strip()
    if not stripped:
        return False
    if stripped == "unconfined":
        return True
    return PurePosixPath(stripped).is_absolute() and not is_forbidden_mount_path(stripped)


def resolve_git_common_dir(workspace_dir: Path) -> Path | None:
    """Resolve the shared parent .git directory for a git worktree outside workspace_dir."""
    resolved_workspace = workspace_dir.resolve()
    dot_git = workspace_dir / ".git"
    if not dot_git.exists() or dot_git.is_dir() or not dot_git.is_file():
        return None

    try:
        content = dot_git.read_text(encoding="utf-8")
    except OSError:
        return None

    raw_gitdir = ""
    for line in content.splitlines():
        stripped = line.strip()
        if stripped.lower().startswith("gitdir:"):
            raw_gitdir = stripped[len("gitdir:") :].strip()
            break

    if not raw_gitdir:
        return None

    gitdir_candidate = Path(raw_gitdir)
    gitdir_path = (
        gitdir_candidate.resolve()
        if gitdir_candidate.is_absolute()
        else (workspace_dir / gitdir_candidate).resolve()
    )
    if not gitdir_path.exists():
        return None

    commondir_file = gitdir_path / "commondir"
    if commondir_file.is_file():
        try:
            raw_common = commondir_file.read_text(encoding="utf-8").strip()
        except OSError:
            return None
        if not raw_common:
            return None
        common_candidate = Path(raw_common)
        common_dir = (
            common_candidate.resolve()
            if common_candidate.is_absolute()
            else (gitdir_path / common_candidate).resolve()
        )
    elif gitdir_path.parent.name == "worktrees":
        common_dir = gitdir_path.parent.parent.resolve()
    else:
        return None

    if not common_dir.exists() or common_dir.is_relative_to(resolved_workspace):
        return None

    return common_dir


def _resolve_effective_user(configured_user: str | None) -> str:
    """Return configured container user or fallback to current process UID:GID."""
    if configured_user is not None and configured_user.strip():
        return configured_user.strip()
    uid = os.getuid() if hasattr(os, "getuid") else 1000
    gid = os.getgid() if hasattr(os, "getgid") else 1000
    return f"{uid}:{gid}"


class DockerAgentRunner:
    """Decorator wrapping any CliAgentRunnerProtocol inside an ephemeral hardened container."""

    def __init__(
        self,
        inner: CliAgentRunnerProtocol,
        config: DockerRunnerConfig,
        docker_binary: str = "docker",
    ) -> None:
        self._inner = inner
        self._config = config
        self._docker_binary = docker_binary

    @property
    def name(self) -> str:
        """Preserve the wrapped runner's registered name."""
        return self._inner.name

    @property
    def default_cooldown_sec(self) -> int:
        """Expose the wrapped runner's default cooldown duration."""
        return self._inner.default_cooldown_sec

    @property
    def inner(self) -> CliAgentRunnerProtocol:
        """Return the wrapped CLI runner."""
        return self._inner

    @property
    def config(self) -> DockerRunnerConfig:
        """Return the effective Docker runner configuration."""
        return self._config

    def _build_container_env(self, request: RunRequest) -> dict[str, str]:
        """Collect allowed passthrough and override environment variables excluding secrets."""
        env_map: dict[str, str] = {}
        for raw_name in self._config.env_passthrough:
            key = raw_name.strip()
            if not key or key.upper() in SECRET_ENV_DENYLIST:
                continue
            if key in os.environ:
                env_map[key] = os.environ[key]

        if request.env_overrides:
            for raw_key, value in request.env_overrides.items():
                key = raw_key.strip()
                if not key or key.upper() in SECRET_ENV_DENYLIST:
                    continue
                env_map[key] = value

        return env_map

    def build_docker_command(self, request: RunRequest, container_name: str) -> list[str]:
        """Build hardened `docker run` CLI vector wrapping the inner runner command."""
        mode = "ro" if request.read_only else "rw"
        host_workspace = (
            str(request.workspace_dir)
            if request.workspace_dir.is_absolute()
            else str(request.workspace_dir.resolve())
        )

        cmd = [self._docker_binary, "run"]
        if self._config.remove_container:
            cmd.append("--rm")
        cmd.extend(
            [
                "--name",
                container_name,
                "--cap-drop=ALL",
                "--security-opt",
                "no-new-privileges:true",
            ]
        )
        if self._config.seccomp_profile is not None and is_valid_seccomp_profile(
            self._config.seccomp_profile
        ):
            cmd.extend(["--security-opt", f"seccomp={self._config.seccomp_profile.strip()}"])
        cmd.extend(
            [
                "--user",
                _resolve_effective_user(self._config.user),
                "--memory",
                self._config.memory_limit,
                "--cpus",
                str(self._config.cpus),
                "--pids-limit",
                str(self._config.pids_limit),
                "--network",
                self._config.network,
                "--workdir",
                self._config.workdir_container,
                "-v",
                f"{host_workspace}:{self._config.workdir_container}:{mode}",
            ]
        )

        common_git_dir = resolve_git_common_dir(request.workspace_dir)
        if common_git_dir is not None and not is_forbidden_mount_path(str(common_git_dir)):
            cmd.extend(["-v", f"{common_git_dir}:{common_git_dir}:{mode}"])

        for mount in self._config.extra_mounts:
            source = mount.source.strip()
            target = mount.target.strip()
            if (
                not source
                or not target
                or not PurePosixPath(source).is_absolute()
                or not PurePosixPath(target).is_absolute()
                or is_forbidden_mount_path(source)
                or is_forbidden_mount_path(target)
            ):
                continue
            mount_mode = "ro" if mount.read_only else "rw"
            cmd.extend(["-v", f"{source}:{target}:{mount_mode}"])

        for key, value in self._build_container_env(request).items():
            cmd.extend(["-e", f"{key}={value}"])

        container_request = replace(
            request,
            workspace_dir=Path(self._config.workdir_container),
        )
        cmd.append(self._config.image)
        cmd.extend(self._inner.build_command(container_request))
        return cmd

    def _cleanup_container(self, container_name: str, cwd: Path) -> None:
        """Best-effort forced container removal after a subprocess timeout."""
        try:
            execute_subprocess(
                cmd=[self._docker_binary, "rm", "-f", container_name],
                cwd=cwd,
                timeout_sec=self._config.cleanup_timeout_sec,
            )
        except Exception:
            pass

    def run(self, request: RunRequest) -> RunResult:
        """Execute one isolated agent turn inside an ephemeral Docker container."""
        container_name = f"compass-turn-{uuid.uuid4().hex[:12]}"
        cmd = self.build_docker_command(request, container_name=container_name)
        if request.on_output_line is not None:
            outcome = execute_subprocess(
                cmd=cmd,
                cwd=request.workspace_dir,
                timeout_sec=request.timeout_sec,
                on_output_line=request.on_output_line,
            )
        else:
            outcome = execute_subprocess(
                cmd=cmd,
                cwd=request.workspace_dir,
                timeout_sec=request.timeout_sec,
            )
        if outcome.timed_out:
            self._cleanup_container(container_name, cwd=request.workspace_dir)

        return normalize_subprocess_outcome(
            outcome=outcome,
            runner_name=self.name,
            binary=self._docker_binary,
            request=request,
            parser=self._inner.parse_stdout,
            default_cooldown_sec=self._inner.default_cooldown_sec,
        )
