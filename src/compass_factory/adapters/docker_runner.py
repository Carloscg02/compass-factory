"""Decorator AgentRunnerPort running CLI agent runners in hardened ephemeral Docker containers."""

from __future__ import annotations

import json
import os
import stat
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path, PurePosixPath

from compass_factory.adapters.runner_common import (
    SECRET_ENV_DENYLIST,
    CliAgentRunnerProtocol,
    execute_subprocess,
    is_denied_env_key,
    normalize_subprocess_outcome,
)
from compass_factory.core.models import (
    DockerMountSpec,
    DockerRunnerConfig,
    RunRequest,
    RunResult,
    RunStatus,
    VerifyDockerConfig,
)

__all__ = ["SECRET_ENV_DENYLIST", "is_denied_env_key", "is_forbidden_mount_path"]

_FORBIDDEN_MOUNT_BASENAMES: frozenset[str] = frozenset(
    {
        "docker.sock",
        ".env",
        "hosts.yml",
        ".git-credentials",
        ".netrc",
        ".ssh",
    }
)


_FORBIDDEN_RELATIVE_STORES: tuple[tuple[str, ...], ...] = (
    (".ssh",),
    (".netrc",),
    (".git-credentials",),
    (".config", "gh"),
    (".config", "gh", "hosts.yml"),
    ("gh", "hosts.yml"),
    ("hosts.yml",),
    ("docker.sock",),
)
_MAX_MOUNT_SCAN_DEPTH = 4
_MAX_MOUNT_SCAN_ENTRIES = 1024


def _has_forbidden_mount_components(path_value: str) -> bool:
    parts = [part.lower() for part in PurePosixPath(path_value.replace("\\", "/")).parts]
    for idx, lowered in enumerate(parts):
        if lowered in _FORBIDDEN_MOUNT_BASENAMES or lowered.startswith(".env."):
            return True
        if lowered == ".config" and idx + 1 < len(parts) and parts[idx + 1] == "gh":
            return True
    return False


def _is_forbidden_entry_name(name: str) -> bool:
    lowered = name.lower()
    return lowered in _FORBIDDEN_MOUNT_BASENAMES


def _resolve_mount_path(path: str | Path) -> str:
    """Surface permission errors and loops, but still check names in dangling paths."""
    try:
        return os.path.realpath(path, strict=True)
    except FileNotFoundError:
        # Host paths declared for other environments may not be present here.
        return os.path.realpath(path)


def _contains_credential_store(root_dir: Path, *, full_scan: bool = False) -> bool:
    """Return True if a host directory contains credential stores or symlinks to them."""
    for rel_parts in _FORBIDDEN_RELATIVE_STORES:
        candidate = root_dir.joinpath(*rel_parts)
        if candidate.exists() or candidate.is_symlink():
            return True
    if root_dir.name.lower() == ".config":
        gh_child = root_dir / "gh"
        if gh_child.exists() or gh_child.is_symlink():
            return True

    def _on_walk_error(exc: OSError) -> None:
        raise exc

    entries_seen = 0
    root_depth = len(root_dir.parts)
    try:
        for current_root, dirnames, filenames in os.walk(
            root_dir, followlinks=False, onerror=_on_walk_error
        ):
            current_path = Path(current_root)
            depth = len(current_path.parts) - root_depth
            if not full_scan and depth >= _MAX_MOUNT_SCAN_DEPTH and dirnames:
                return True

            lower_dirs = {d.lower() for d in dirnames}
            if current_path.name.lower() == ".config" and "gh" in lower_dirs:
                return True

            for name in (*dirnames, *filenames):
                entries_seen += 1
                if _is_forbidden_entry_name(name):
                    return True
                entry_path = current_path / name
                if stat.S_ISLNK(entry_path.lstat().st_mode):
                    resolved_target = _resolve_mount_path(entry_path)
                    if _has_forbidden_mount_components(resolved_target):
                        return True
                if not full_scan and entries_seen >= _MAX_MOUNT_SCAN_ENTRIES:
                    return True
    except (OSError, RecursionError):
        return True
    return False


def is_forbidden_mount_path(
    path_value: str, *, check_host_fs: bool = True, full_scan: bool = False
) -> bool:
    """Return True if a mount path references or resolves to docker.sock, .env, or credentials."""
    if _has_forbidden_mount_components(path_value):
        return True
    if not check_host_fs:
        return False

    try:
        resolved = _resolve_mount_path(path_value)
    except OSError:
        return True
    if _has_forbidden_mount_components(resolved):
        return True

    resolved_path = Path(resolved)
    try:
        mode = resolved_path.stat().st_mode
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return stat.S_ISDIR(mode) and _contains_credential_store(resolved_path, full_scan=full_scan)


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


def resolve_host_docker_env(docker_host: str | None) -> dict[str, str] | None:
    """Return host CLI env overrides for DOCKER_HOST without exposing it inside containers."""
    if docker_host and docker_host.strip():
        return {"DOCKER_HOST": docker_host.strip()}
    return None


def resolve_host_workspace(workspace_dir: Path) -> str:
    """Return an absolute string path for workspace_dir."""
    return str(workspace_dir) if workspace_dir.is_absolute() else str(workspace_dir.resolve())


def collect_container_env(
    env_passthrough: Sequence[str],
    extra_env: Mapping[str, str] | None = None,
    *,
    excluded_keys: frozenset[str] = frozenset(),
) -> dict[str, str]:
    """Collect allowed passthrough and override environment variables excluding secrets."""
    denied_upper = {k.upper() for k in excluded_keys} | {"DOCKER_HOST"}
    env_map: dict[str, str] = {}
    for raw_name in env_passthrough:
        key = raw_name.strip()
        upper = key.upper()
        if not key or is_denied_env_key(key) or upper in denied_upper:
            continue
        if key in os.environ:
            env_map[key] = os.environ[key]

    if extra_env:
        for raw_key, value in extra_env.items():
            key = raw_key.strip()
            upper = key.upper()
            if not key or is_denied_env_key(key) or upper in denied_upper:
                continue
            env_map[key] = value

    return env_map


def append_valid_extra_mounts(
    cmd: list[str],
    extra_mounts: Sequence[DockerMountSpec],
    runner: str | None = None,
) -> None:
    """Append safe absolute bind mounts, dropping forbidden or relative paths in runtime."""
    for mount in extra_mounts:
        if mount.runner is not None and mount.runner != runner:
            continue
        source = mount.source.strip()
        target = mount.target.strip()
        if (
            not source
            or not target
            or not PurePosixPath(source).is_absolute()
            or not PurePosixPath(target).is_absolute()
            # Recheck the whole source at launch, including changes since config load.
            or is_forbidden_mount_path(source, full_scan=True)
            or is_forbidden_mount_path(target, check_host_fs=False)
        ):
            continue
        mount_mode = "ro" if mount.read_only else "rw"
        cmd.extend(["-v", f"{source}:{target}:{mount_mode}"])


class UnsafeWorkspaceError(ValueError):
    """The candidate workspace cannot be mounted safely."""


def build_hardened_container_prefix(
    *,
    binary: str,
    config: DockerRunnerConfig | VerifyDockerConfig,
    container_name: str,
    workspace_dir: Path,
    workspace_mode: str,
    git_common_mode: str,
    shm_size: str | None = None,
    runner: str | None = None,
) -> list[str]:
    """Build hardened `docker run` flags, workspace mount, git worktree mount, and extra_mounts."""
    host_workspace = resolve_host_workspace(workspace_dir)
    if is_forbidden_mount_path(host_workspace, full_scan=True):
        raise UnsafeWorkspaceError("Refusing Docker workspace with unsafe or unreadable paths")
    cmd = [binary, "run"]
    if config.remove_container:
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
    if config.seccomp_profile is not None and is_valid_seccomp_profile(config.seccomp_profile):
        cmd.extend(["--security-opt", f"seccomp={config.seccomp_profile.strip()}"])
    cmd.extend(
        [
            "--user",
            _resolve_effective_user(config.user),
            "--memory",
            config.memory_limit,
            "--cpus",
            str(config.cpus),
            "--pids-limit",
            str(config.pids_limit),
        ]
    )
    if shm_size is not None and shm_size.strip():
        cmd.extend(["--shm-size", shm_size.strip()])
    cmd.extend(
        [
            "--network",
            config.network,
            "--workdir",
            config.workdir_container,
            "-v",
            f"{host_workspace}:{config.workdir_container}:{workspace_mode}",
        ]
    )

    common_git_dir = resolve_git_common_dir(workspace_dir)
    if common_git_dir is not None and not is_forbidden_mount_path(
        str(common_git_dir), full_scan=True
    ):
        cmd.extend(["-v", f"{common_git_dir}:{common_git_dir}:{git_common_mode}"])

    append_valid_extra_mounts(cmd, config.extra_mounts, runner)
    return cmd


class RootlessDockerRequiredError(RuntimeError):
    """Codex requested SETFCAP without a verified rootless daemon."""


class DockerAgentRunner:
    """Decorator wrapping any CliAgentRunnerProtocol inside an ephemeral hardened container."""

    def __init__(
        self,
        inner: CliAgentRunnerProtocol,
        config: DockerRunnerConfig,
        docker_binary: str | None = None,
    ) -> None:
        self._inner = inner
        self._config = config
        self._docker_binary = docker_binary if docker_binary is not None else config.binary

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

    def _host_docker_env(self) -> dict[str, str] | None:
        """Return host CLI env overrides for DOCKER_HOST without exposing it inside containers."""
        return resolve_host_docker_env(self._config.docker_host)

    def _build_container_env(self, request: RunRequest) -> dict[str, str]:
        """Collect allowed passthrough and override environment variables excluding secrets."""
        return collect_container_env(
            self._config.env_passthrough,
            request.env_overrides,
        )

    def _is_rootless(self, cwd: Path) -> bool:
        """Check the target daemon at launch time, never from a cached result."""
        try:
            probe = execute_subprocess(
                cmd=[self._docker_binary, "info", "--format", "{{json .SecurityOptions}}"],
                cwd=cwd,
                timeout_sec=self._config.cleanup_timeout_sec,
                env_overrides=self._host_docker_env(),
            )
            if probe.exit_code != 0 or probe.timed_out or probe.not_found or probe.error:
                return False
            options = json.loads(probe.stdout)
        except (OSError, ValueError):
            return False
        return isinstance(options, list) and "name=rootless" in options

    def build_docker_command(self, request: RunRequest, container_name: str) -> list[str]:
        """Build hardened `docker run` CLI vector wrapping the inner runner command."""
        mode = "ro" if request.read_only else "rw"
        cmd = build_hardened_container_prefix(
            binary=self._docker_binary,
            config=self._config,
            container_name=container_name,
            workspace_dir=request.workspace_dir,
            workspace_mode=mode,
            git_common_mode=mode,
            runner=self.name,
        )

        if self.name == "codex" and self._config.codex_rootless_setfcap:
            if self._config.user != "0:0" or not self._is_rootless(request.workspace_dir):
                raise RootlessDockerRequiredError(
                    "Codex SETFCAP requires user 0:0 and confirmed rootless Docker (docker info)."
                )
            cmd.append("--cap-add=SETFCAP")

        for key, value in self._build_container_env(request).items():
            cmd.extend(["-e", f"{key}={value}"])

        container_request = replace(
            request,
            workspace_dir=Path(self._config.workdir_container),
            write_protected=request.read_only,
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
                env_overrides=self._host_docker_env(),
            )
        except Exception:
            pass

    def run(self, request: RunRequest) -> RunResult:
        """Execute one isolated agent turn inside an ephemeral Docker container."""
        container_name = f"compass-turn-{uuid.uuid4().hex[:12]}"
        try:
            cmd = self.build_docker_command(request, container_name=container_name)
        except (RootlessDockerRequiredError, UnsafeWorkspaceError) as exc:
            return RunResult(
                status=RunStatus.ERROR,
                exit_code=125,
                output="",
                error=str(exc),
                runner=self.name,
                model=request.model,
            )
        host_env = self._host_docker_env()
        collect = {"collect_checks": True} if request.post_edit_check is not None else {}
        if request.on_output_line is not None:
            outcome = execute_subprocess(
                cmd=cmd,
                cwd=request.workspace_dir,
                timeout_sec=request.timeout_sec,
                env_overrides=host_env,
                on_output_line=request.on_output_line,
                abort_on_quota_loop=True,
                **collect,
            )
        else:
            outcome = execute_subprocess(
                cmd=cmd,
                cwd=request.workspace_dir,
                timeout_sec=request.timeout_sec,
                env_overrides=host_env,
                abort_on_quota_loop=True,
                **collect,
            )
        if outcome.timed_out or outcome.aborted_early:
            self._cleanup_container(container_name, cwd=request.workspace_dir)

        return normalize_subprocess_outcome(
            outcome=outcome,
            runner_name=self.name,
            binary=self._docker_binary,
            request=request,
            parser=self._inner.parse_stdout,
            default_cooldown_sec=self._inner.default_cooldown_sec,
        )
