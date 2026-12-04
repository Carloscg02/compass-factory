"""Cascaded configuration loader reading YAML files and compass-harness architecture docs."""

from __future__ import annotations

import math
import re
from dataclasses import replace
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from compass_factory.adapters.docker_runner import (
    SECRET_ENV_DENYLIST,
    is_forbidden_mount_path,
    is_valid_seccomp_profile,
)
from compass_factory.core.fsm import DEFAULT_PIPELINE_STAGES, validate_pipeline_stages
from compass_factory.core.models import (
    DeliveryConfig,
    DockerMountSpec,
    DockerRunnerConfig,
    FactoryConfig,
    GitSyncConfig,
    PipelineStageConfig,
    RiskPolicyConfig,
    RoleRoutingConfig,
    StageKind,
    TelegramConfig,
    TimeoutConfig,
    VerificationCommands,
)

_VALID_MERGE_METHODS = frozenset({"squash", "merge", "rebase"})


class ConfigLoadError(ValueError):
    """Raised when configuration files are missing, malformed, or schema-invalid."""


_ARCH_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "test_cmd",
        re.compile(r"Unit\s*&\s*Integration\s+Tests[^:]*:\s*`?([^`\n]+?)`?\s*$", re.IGNORECASE),
    ),
    (
        "lint_cmd",
        re.compile(r"Static\s*/\s*Lint\s+Gate[^:]*:\s*`?([^`\n]+?)`?\s*$", re.IGNORECASE),
    ),
    (
        "e2e_cmd",
        re.compile(r"E2E\s*/\s*Browser\s+UI\s+Tests[^:]*:\s*`?([^`\n]+?)`?\s*$", re.IGNORECASE),
    ),
)

_DEFAULT_ROLES: dict[str, RoleRoutingConfig] = {
    "spec_writer": RoleRoutingConfig(runner="agy", model="default"),
    "builder": RoleRoutingConfig(runner="agy", model="default"),
    "auditor": RoleRoutingConfig(runner="opencode", model="default"),
}


def parse_architecture_commands(arch_path: Path) -> dict[str, str]:
    """Extract verification commands from a compass-harness architecture.md file."""
    if not arch_path.is_file():
        return {}

    content = arch_path.read_text(encoding="utf-8")
    extracted: dict[str, str] = {}
    for line in content.splitlines():
        stripped = line.strip()
        for key, pattern in _ARCH_PATTERNS:
            match = pattern.search(stripped)
            if match:
                value = match.group(1).strip().strip("`").strip()
                if value:
                    extracted[key] = value
    return extracted


def _load_yaml_mapping(yaml_path: Path) -> dict[str, Any]:
    """Read a YAML file and ensure its root is a mapping."""
    try:
        raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigLoadError(f"Invalid YAML in {yaml_path}: {exc}") from exc

    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ConfigLoadError(f"Expected YAML mapping at root of {yaml_path}.")
    return raw


def _parse_stage(item: Any) -> PipelineStageConfig:
    """Parse a single stage mapping into PipelineStageConfig."""
    if not isinstance(item, dict):
        raise ConfigLoadError("Each stage entry must be a mapping.")
    stage_id = item.get("id")
    raw_kind = item.get("kind")
    if not isinstance(stage_id, str) or not stage_id.strip():
        raise ConfigLoadError("Stage entry must define a string 'id'.")
    try:
        kind = StageKind(str(raw_kind))
    except ValueError as exc:
        raise ConfigLoadError(f"Invalid stage kind '{raw_kind}' for stage '{stage_id}'.") from exc

    skills = tuple(str(s) for s in item.get("skills", ()) or ())
    commands = tuple(str(c) for c in item.get("commands", ()) or ())
    return PipelineStageConfig(
        id=stage_id,
        kind=kind,
        enabled=bool(item.get("enabled", True)),
        role=str(item["role"]) if item.get("role") is not None else None,
        skills=skills,
        commands=commands,
        read_only=bool(item.get("read_only", False)),
        on_failure_goto=(
            str(item["on_failure_goto"]) if item.get("on_failure_goto") is not None else None
        ),
        on_escalate_goto=(
            str(item["on_escalate_goto"]) if item.get("on_escalate_goto") is not None else None
        ),
        max_retries=int(item.get("max_retries", 3)),
        require_approval=bool(item.get("require_approval", False)),
    )


def _apply_stage_overrides(
    stages: tuple[PipelineStageConfig, ...],
    overrides: dict[str, Any],
) -> tuple[PipelineStageConfig, ...]:
    """Apply partial per-stage overrides by stage id."""
    known_ids = {stage.id for stage in stages}
    for stage_id in overrides:
        if stage_id not in known_ids:
            raise ConfigLoadError(f"stage_overrides references unknown stage '{stage_id}'.")

    updated: list[PipelineStageConfig] = []
    for stage in stages:
        patch = overrides.get(stage.id)
        if patch is None:
            updated.append(stage)
            continue
        if not isinstance(patch, dict):
            raise ConfigLoadError(f"stage_overrides['{stage.id}'] must be a mapping.")
        kwargs: dict[str, Any] = {}
        for field_name in (
            "enabled",
            "role",
            "read_only",
            "on_failure_goto",
            "on_escalate_goto",
            "max_retries",
            "require_approval",
        ):
            if field_name in patch:
                kwargs[field_name] = patch[field_name]
        if "kind" in patch:
            try:
                kwargs["kind"] = StageKind(str(patch["kind"]))
            except ValueError as exc:
                raise ConfigLoadError(
                    f"Invalid kind '{patch['kind']}' in stage_overrides['{stage.id}']."
                ) from exc
        if "skills" in patch:
            kwargs["skills"] = tuple(str(s) for s in (patch["skills"] or ()))
        if "commands" in patch:
            kwargs["commands"] = tuple(str(c) for c in (patch["commands"] or ()))
        updated.append(replace(stage, **kwargs))
    return tuple(updated)


def _parse_delivery(prev: DeliveryConfig, raw: Any) -> DeliveryConfig:
    """Merge a delivery YAML mapping onto an existing DeliveryConfig."""
    if not isinstance(raw, dict):
        raise ConfigLoadError("'delivery' must be a mapping.")
    merge_method = str(raw.get("merge_method", prev.merge_method)).strip()
    if merge_method not in _VALID_MERGE_METHODS:
        raise ConfigLoadError(
            f"Invalid delivery.merge_method '{merge_method}'. "
            "Must be one of: merge, rebase, squash."
        )
    if "base_branch" in raw:
        base_branch = str(raw["base_branch"]) if raw["base_branch"] is not None else None
    else:
        base_branch = prev.base_branch
    return DeliveryConfig(
        enabled=bool(raw.get("enabled", prev.enabled)),
        remote=str(raw.get("remote", prev.remote)),
        base_branch=base_branch,
        draft_on_high_risk=bool(raw.get("draft_on_high_risk", prev.draft_on_high_risk)),
        merge_method=merge_method,
        delete_branch_on_merge=bool(
            raw.get("delete_branch_on_merge", prev.delete_branch_on_merge)
        ),
    )


def _parse_telegram(prev: TelegramConfig, raw: Any) -> TelegramConfig:
    """Merge a telegram YAML mapping onto an existing TelegramConfig."""
    if not isinstance(raw, dict):
        raise ConfigLoadError("'telegram' must be a mapping.")

    allowed_chat_ids = prev.allowed_chat_ids
    if "allowed_chat_ids" in raw:
        raw_ids = raw["allowed_chat_ids"]
        if raw_ids is None:
            allowed_chat_ids = ()
        elif not isinstance(raw_ids, (list, tuple)):
            raise ConfigLoadError("'telegram.allowed_chat_ids' must be a list of integers.")
        else:
            parsed_ids: list[int] = []
            for item in raw_ids:
                if isinstance(item, bool):
                    raise ConfigLoadError("Boolean values are not valid chat IDs.")
                try:
                    parsed_ids.append(int(item))
                except (TypeError, ValueError) as exc:
                    raise ConfigLoadError(
                        f"Invalid integer chat_id '{item}' in telegram.allowed_chat_ids."
                    ) from exc
            allowed_chat_ids = tuple(parsed_ids)

    bot_token_env = str(raw.get("bot_token_env", prev.bot_token_env)).strip()
    if not bot_token_env:
        raise ConfigLoadError("'telegram.bot_token_env' must be a non-empty string.")

    poll_timeout_sec = int(raw.get("poll_timeout_sec", prev.poll_timeout_sec))
    if poll_timeout_sec < 0:
        raise ConfigLoadError("'telegram.poll_timeout_sec' must be >= 0.")

    api_base_url = str(raw.get("api_base_url", prev.api_base_url)).strip().rstrip("/")
    if "default_repo" in raw:
        default_repo = Path(str(raw["default_repo"])) if raw["default_repo"] is not None else None
    else:
        default_repo = prev.default_repo

    repos = dict(prev.repos)
    if "repos" in raw and raw["repos"] is not None:
        raw_repos = raw["repos"]
        if not isinstance(raw_repos, dict):
            raise ConfigLoadError("'telegram.repos' must be a mapping of alias -> path.")
        for alias, repo_val in raw_repos.items():
            repos[str(alias)] = Path(str(repo_val))

    return TelegramConfig(
        enabled=bool(raw.get("enabled", prev.enabled)),
        bot_token_env=bot_token_env,
        allowed_chat_ids=allowed_chat_ids,
        poll_timeout_sec=poll_timeout_sec,
        api_base_url=api_base_url,
        default_repo=default_repo,
        repos=repos,
    )


def _parse_strict_float(value: Any, field_name: str) -> float:
    """Parse a non-boolean float field or raise ConfigLoadError."""
    if isinstance(value, bool):
        raise ConfigLoadError(f"'{field_name}' must be a number, not a boolean.")
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise ConfigLoadError(f"'{field_name}' must be a valid number.") from exc
    if math.isnan(parsed) or math.isinf(parsed):
        raise ConfigLoadError(f"'{field_name}' must be finite.")
    return parsed


def _parse_strict_int(value: Any, field_name: str) -> int:
    """Parse a non-boolean, non-float integer field or raise ConfigLoadError."""
    if isinstance(value, bool):
        raise ConfigLoadError(f"'{field_name}' must be an integer, not a boolean.")
    if isinstance(value, float):
        raise ConfigLoadError(f"'{field_name}' must be an integer, not a float.")
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ConfigLoadError(f"'{field_name}' must be a valid integer.") from exc


def _validate_docker_config(config: DockerRunnerConfig) -> None:
    """Enforce security and resource invariants on a DockerRunnerConfig."""
    if config.enabled and not config.image.strip():
        raise ConfigLoadError("'docker.image' must be non-empty when docker.enabled is true.")
    if not config.network.strip():
        raise ConfigLoadError("'docker.network' must be non-empty.")
    if not config.memory_limit.strip():
        raise ConfigLoadError("'docker.memory_limit' must be non-empty.")
    if config.cpus <= 0 or math.isnan(config.cpus) or math.isinf(config.cpus):
        raise ConfigLoadError("'docker.cpus' must be > 0.")
    if config.pids_limit < 16:
        raise ConfigLoadError("'docker.pids_limit' must be >= 16.")
    if config.cleanup_timeout_sec <= 0:
        raise ConfigLoadError("'docker.cleanup_timeout_sec' must be > 0.")
    if not config.workdir_container.strip() or not PurePosixPath(
        config.workdir_container
    ).is_absolute():
        raise ConfigLoadError("'docker.workdir_container' must be a non-empty absolute path.")

    for mount in config.extra_mounts:
        for label, raw_path in (("source", mount.source), ("target", mount.target)):
            if not raw_path.strip() or not PurePosixPath(raw_path).is_absolute():
                raise ConfigLoadError(
                    f"'docker.extra_mounts.{label}' must be a non-empty absolute path."
                )
            if is_forbidden_mount_path(raw_path):
                raise ConfigLoadError(
                    f"Forbidden docker mount path '{raw_path}' in docker.extra_mounts.{label}."
                )

    for env_name in config.env_passthrough:
        stripped = env_name.strip()
        if not stripped:
            raise ConfigLoadError("'docker.env_passthrough' entries must be non-empty strings.")
        if stripped.upper() in SECRET_ENV_DENYLIST:
            raise ConfigLoadError(
                f"Forbidden secret variable '{stripped}' in docker.env_passthrough."
            )

    if config.seccomp_profile is not None and not is_valid_seccomp_profile(config.seccomp_profile):
        raise ConfigLoadError(
            "'docker.seccomp_profile' must be 'unconfined' or a valid non-forbidden absolute path."
        )


def _parse_docker(prev: DockerRunnerConfig, raw: Any) -> DockerRunnerConfig:
    """Merge and validate a docker YAML mapping onto an existing DockerRunnerConfig."""
    if not isinstance(raw, dict):
        raise ConfigLoadError("'docker' must be a mapping.")

    image = (
        ""
        if "image" in raw and raw["image"] is None
        else str(raw.get("image", prev.image)).strip()
    )
    network = (
        ""
        if "network" in raw and raw["network"] is None
        else str(raw.get("network", prev.network)).strip()
    )
    memory_limit = (
        ""
        if "memory_limit" in raw and raw["memory_limit"] is None
        else str(raw.get("memory_limit", prev.memory_limit)).strip()
    )
    cpus = (
        _parse_strict_float(raw["cpus"], "docker.cpus")
        if "cpus" in raw
        else prev.cpus
    )
    pids_limit = (
        _parse_strict_int(raw["pids_limit"], "docker.pids_limit")
        if "pids_limit" in raw
        else prev.pids_limit
    )
    cleanup_timeout_sec = (
        _parse_strict_int(raw["cleanup_timeout_sec"], "docker.cleanup_timeout_sec")
        if "cleanup_timeout_sec" in raw
        else prev.cleanup_timeout_sec
    )
    if "user" in raw:
        raw_user = raw["user"]
        user = str(raw_user).strip() or None if raw_user is not None else None
    else:
        user = prev.user

    if "seccomp_profile" in raw:
        raw_seccomp = raw["seccomp_profile"]
        if raw_seccomp is None:
            seccomp_profile = None
        elif isinstance(raw_seccomp, bool) or not isinstance(raw_seccomp, str):
            raise ConfigLoadError("'docker.seccomp_profile' must be a string or null.")
        else:
            seccomp_profile = raw_seccomp.strip()
            if not seccomp_profile:
                raise ConfigLoadError("'docker.seccomp_profile' must be non-empty when set.")
    else:
        seccomp_profile = prev.seccomp_profile

    workdir_container = (
        ""
        if "workdir_container" in raw and raw["workdir_container"] is None
        else str(raw.get("workdir_container", prev.workdir_container)).strip()
    )

    extra_mounts = prev.extra_mounts
    if "extra_mounts" in raw:
        raw_mounts = raw["extra_mounts"]
        if raw_mounts is None:
            extra_mounts = ()
        elif not isinstance(raw_mounts, (list, tuple)):
            raise ConfigLoadError("'docker.extra_mounts' must be a list of mappings.")
        else:
            parsed_mounts: list[DockerMountSpec] = []
            for item in raw_mounts:
                if not isinstance(item, dict):
                    raise ConfigLoadError("Each entry in 'docker.extra_mounts' must be a mapping.")
                src = "" if item.get("source") is None else str(item.get("source")).strip()
                tgt = "" if item.get("target") is None else str(item.get("target")).strip()
                parsed_mounts.append(
                    DockerMountSpec(
                        source=src,
                        target=tgt,
                        read_only=bool(item.get("read_only", False)),
                    )
                )
            extra_mounts = tuple(parsed_mounts)

    env_passthrough = prev.env_passthrough
    if "env_passthrough" in raw:
        raw_env = raw["env_passthrough"]
        if raw_env is None:
            env_passthrough = ()
        elif not isinstance(raw_env, (list, tuple)):
            raise ConfigLoadError("'docker.env_passthrough' must be a list of variable names.")
        else:
            env_passthrough = tuple("" if item is None else str(item).strip() for item in raw_env)

    docker_cfg = DockerRunnerConfig(
        enabled=bool(raw.get("enabled", prev.enabled)),
        image=image,
        network=network,
        memory_limit=memory_limit,
        cpus=cpus,
        pids_limit=pids_limit,
        user=user,
        workdir_container=workdir_container,
        remove_container=bool(raw.get("remove_container", prev.remove_container)),
        cleanup_timeout_sec=cleanup_timeout_sec,
        seccomp_profile=seccomp_profile,
        extra_mounts=extra_mounts,
        env_passthrough=env_passthrough,
    )
    _validate_docker_config(docker_cfg)
    return docker_cfg


def _validate_git_ref_field(value: str, field_name: str) -> None:
    """Reject empty, whitespace-containing, '..'-containing, or '-' prefixed Git ref tokens."""
    if not value or any(ch.isspace() for ch in value) or ".." in value or value.startswith("-"):
        raise ConfigLoadError(
            f"'{field_name}' must be a non-empty Git ref token without "
            "whitespace, '..', or leading '-'."
        )


def _validate_git_sync_config(config: GitSyncConfig) -> None:
    """Enforce invariants on a GitSyncConfig."""
    _validate_git_ref_field(config.remote, "git_sync.remote")
    if config.default_branch is not None:
        _validate_git_ref_field(config.default_branch, "git_sync.default_branch")
    if config.max_conflict_resolve_attempts < 0:
        raise ConfigLoadError("'git_sync.max_conflict_resolve_attempts' must be >= 0.")
    if not config.conflict_resolver_role.strip():
        raise ConfigLoadError("'git_sync.conflict_resolver_role' must be a non-empty string.")
    if config.prune_retention_days < 0:
        raise ConfigLoadError("'git_sync.prune_retention_days' must be >= 0.")


def _parse_git_sync(prev: GitSyncConfig, raw: Any) -> GitSyncConfig:
    """Merge and validate a git_sync YAML mapping onto an existing GitSyncConfig."""
    if not isinstance(raw, dict):
        raise ConfigLoadError("'git_sync' must be a mapping.")

    if "remote" in raw:
        raw_remote = raw["remote"]
        if isinstance(raw_remote, bool) or not isinstance(raw_remote, str):
            raise ConfigLoadError("'git_sync.remote' must be a non-empty string.")
        remote = raw_remote
    else:
        remote = prev.remote

    if "default_branch" in raw:
        raw_branch = raw["default_branch"]
        if raw_branch is None:
            default_branch = None
        elif isinstance(raw_branch, bool) or not isinstance(raw_branch, str):
            raise ConfigLoadError("'git_sync.default_branch' must be a string or null.")
        else:
            default_branch = raw_branch
    else:
        default_branch = prev.default_branch

    max_conflict_resolve_attempts = (
        _parse_strict_int(
            raw["max_conflict_resolve_attempts"],
            "git_sync.max_conflict_resolve_attempts",
        )
        if "max_conflict_resolve_attempts" in raw
        else prev.max_conflict_resolve_attempts
    )

    if "conflict_resolver_role" in raw:
        raw_role = raw["conflict_resolver_role"]
        if isinstance(raw_role, bool) or not isinstance(raw_role, str):
            raise ConfigLoadError("'git_sync.conflict_resolver_role' must be a non-empty string.")
        conflict_resolver_role = raw_role.strip()
    else:
        conflict_resolver_role = prev.conflict_resolver_role

    prune_retention_days = (
        _parse_strict_int(
            raw["prune_retention_days"],
            "git_sync.prune_retention_days",
        )
        if "prune_retention_days" in raw
        else prev.prune_retention_days
    )

    git_sync_cfg = GitSyncConfig(
        fetch_before_worktree=bool(raw.get("fetch_before_worktree", prev.fetch_before_worktree)),
        remote=remote,
        default_branch=default_branch,
        merge_before_push=bool(raw.get("merge_before_push", prev.merge_before_push)),
        max_conflict_resolve_attempts=max_conflict_resolve_attempts,
        conflict_resolver_role=conflict_resolver_role,
        auto_prune_after_complete=bool(
            raw.get("auto_prune_after_complete", prev.auto_prune_after_complete)
        ),
        prune_retention_days=prune_retention_days,
    )
    _validate_git_sync_config(git_sync_cfg)
    return git_sync_cfg


def _apply_yaml_layer(config: FactoryConfig, data: dict[str, Any]) -> FactoryConfig:
    """Overlay a parsed YAML layer onto an existing FactoryConfig."""
    db_path = Path(str(data["db_path"])) if data.get("db_path") is not None else config.db_path
    worktree_base_dir = (
        Path(str(data["worktree_base_dir"]))
        if data.get("worktree_base_dir") is not None
        else config.worktree_base_dir
    )
    brain_path = (
        Path(str(data["brain_path"])) if data.get("brain_path") is not None else config.brain_path
    )

    commands = config.commands
    if isinstance(data.get("commands"), dict):
        raw_cmds = data["commands"]
        commands = VerificationCommands(
            worktree_setup_cmd=str(
                raw_cmds.get("worktree_setup_cmd", commands.worktree_setup_cmd)
            ),
            test_cmd=str(raw_cmds.get("test_cmd", commands.test_cmd)),
            lint_cmd=str(raw_cmds.get("lint_cmd", commands.lint_cmd)),
            e2e_cmd=str(raw_cmds.get("e2e_cmd", commands.e2e_cmd)),
        )

    roles = dict(config.roles)
    if isinstance(data.get("roles"), dict):
        for role_name, role_data in data["roles"].items():
            if not isinstance(role_data, dict):
                raise ConfigLoadError(f"Role '{role_name}' must be a mapping.")
            prev = roles.get(role_name)
            runner = str(role_data.get("runner", prev.runner if prev else ""))
            model = str(role_data.get("model", prev.model if prev else "default"))
            if not runner:
                raise ConfigLoadError(f"Role '{role_name}' must define 'runner'.")
            roles[str(role_name)] = RoleRoutingConfig(runner=runner, model=model)

    timeouts = config.timeouts
    if isinstance(data.get("timeouts"), dict):
        raw_t = data["timeouts"]
        timeouts = TimeoutConfig(
            agent_timeout_sec=int(raw_t.get("agent_timeout_sec", timeouts.agent_timeout_sec)),
            command_timeout_sec=int(
                raw_t.get("command_timeout_sec", timeouts.command_timeout_sec)
            ),
        )

    risk_policy = config.risk_policy
    if isinstance(data.get("risk_policy"), dict):
        raw_r = data["risk_policy"]
        protected = (
            tuple(str(p) for p in raw_r["protected_paths"])
            if "protected_paths" in raw_r and raw_r["protected_paths"] is not None
            else risk_policy.protected_paths
        )
        risk_policy = RiskPolicyConfig(
            auto_merge_low_risk=bool(
                raw_r.get("auto_merge_low_risk", risk_policy.auto_merge_low_risk)
            ),
            protected_paths=protected,
            max_diff_lines=int(raw_r.get("max_diff_lines", risk_policy.max_diff_lines)),
        )

    stages = config.stages
    if "stages" in data and data["stages"] is not None:
        raw_stages = data["stages"]
        if not isinstance(raw_stages, list):
            raise ConfigLoadError("'stages' must be a list.")
        stages = tuple(_parse_stage(item) for item in raw_stages)

    if "stage_overrides" in data and data["stage_overrides"] is not None:
        if not isinstance(data["stage_overrides"], dict):
            raise ConfigLoadError("'stage_overrides' must be a mapping.")
        stages = _apply_stage_overrides(stages, data["stage_overrides"])

    delivery = config.delivery
    if "delivery" in data and data["delivery"] is not None:
        delivery = _parse_delivery(delivery, data["delivery"])

    telegram = config.telegram
    if "telegram" in data and data["telegram"] is not None:
        telegram = _parse_telegram(telegram, data["telegram"])

    docker = config.docker
    if "docker" in data and data["docker"] is not None:
        docker = _parse_docker(docker, data["docker"])

    git_sync = config.git_sync
    if "git_sync" in data and data["git_sync"] is not None:
        git_sync = _parse_git_sync(git_sync, data["git_sync"])

    return FactoryConfig(
        db_path=db_path,
        worktree_base_dir=worktree_base_dir,
        brain_path=brain_path,
        commands=commands,
        roles=roles,
        stages=stages,
        timeouts=timeouts,
        risk_policy=risk_policy,
        delivery=delivery,
        telegram=telegram,
        docker=docker,
        git_sync=git_sync,
    )


def load_factory_config(
    repo_path: Path,
    global_config_path: Path | None = None,
) -> FactoryConfig:
    """Resolve effective FactoryConfig using cascade precedence and validate stages."""
    if not repo_path.is_dir():
        raise ConfigLoadError(f"Repository path does not exist or is not a directory: {repo_path}")

    config = FactoryConfig(
        db_path=Path("factory.db"),
        worktree_base_dir=Path(".worktrees"),
        brain_path=None,
        commands=VerificationCommands(),
        roles=dict(_DEFAULT_ROLES),
        stages=DEFAULT_PIPELINE_STAGES,
        timeouts=TimeoutConfig(),
        risk_policy=RiskPolicyConfig(),
        delivery=DeliveryConfig(),
        telegram=TelegramConfig(),
        docker=DockerRunnerConfig(),
        git_sync=GitSyncConfig(),
    )

    if global_config_path is not None and global_config_path.is_file():
        config = _apply_yaml_layer(config, _load_yaml_mapping(global_config_path))

    arch_cmds = parse_architecture_commands(repo_path / "docs" / "brain" / "architecture.md")
    if arch_cmds:
        config = replace(
            config,
            commands=VerificationCommands(
                worktree_setup_cmd=config.commands.worktree_setup_cmd,
                test_cmd=arch_cmds.get("test_cmd", config.commands.test_cmd),
                lint_cmd=arch_cmds.get("lint_cmd", config.commands.lint_cmd),
                e2e_cmd=arch_cmds.get("e2e_cmd", config.commands.e2e_cmd),
            ),
        )

    repo_yaml = repo_path / "factory.yaml"
    if repo_yaml.is_file():
        config = _apply_yaml_layer(config, _load_yaml_mapping(repo_yaml))

    validated_stages = validate_pipeline_stages(config.stages)
    return replace(config, stages=validated_stages)


class CascadeConfigLoader:
    """ConfigLoaderPort implementation backed by load_factory_config."""

    def load(
        self,
        repo_path: Path,
        global_config_path: Path | None = None,
    ) -> FactoryConfig:
        """Resolve effective FactoryConfig for a repository."""
        return load_factory_config(repo_path=repo_path, global_config_path=global_config_path)
