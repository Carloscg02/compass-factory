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
    is_denied_env_key,
    is_forbidden_mount_path,
    is_valid_seccomp_profile,
)
from compass_factory.adapters.operational_probe import is_shell_wrapper_command
from compass_factory.adapters.workflow_loader import (
    FileWorkflowLoader,
    parse_odd_stage_options,
    parse_stage_mapping,
    validate_workflow_name,
)
from compass_factory.core.acceptance import ACCEPTANCE_MODES, is_literal_command
from compass_factory.core.fsm import DEFAULT_PIPELINE_STAGES, validate_pipeline_stages
from compass_factory.core.models import (
    AcceptanceConfig,
    AcceptanceScenario,
    ArtifactsConfig,
    BudgetConfig,
    DeliveryConfig,
    DockerMountSpec,
    DockerRunnerConfig,
    FactoryConfig,
    GitSyncConfig,
    GovernanceConfig,
    InstallationOperationalFact,
    IssueTriggerConfig,
    ModelPresetConfig,
    OperationalContextConfig,
    OperationalFactLevel,
    OperationalProbeConfig,
    PipelineStageConfig,
    PostEditCheck,
    ProjectOperationalConfig,
    RiskPolicyConfig,
    RoleRoutingConfig,
    StageKind,
    TelegramConfig,
    TimeoutConfig,
    VerificationCommands,
    VerifyDockerConfig,
    WebConfig,
)
from compass_factory.core.operational_context import parse_ttl_duration
from compass_factory.core.workflows import ROLE_LEGACY_FALLBACKS
from compass_factory.ports.workflow_loader import WorkflowLoadError

_VALID_MERGE_METHODS = frozenset({"squash", "merge", "rebase"})
_ACCEPTANCE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")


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

_ARCH_EXTRA_CHECK_PATTERN = re.compile(
    r"(?:Frontend\s+(?:Unit|Static)|Extra\s+Check)[^:]*:\s*`?([^`\n]+?)`?\s*$",
    re.IGNORECASE,
)

_DEFAULT_ROLES: dict[str, RoleRoutingConfig] = {
    "spec_writer": RoleRoutingConfig(runner="agy", model="default"),
    "builder": RoleRoutingConfig(runner="agy", model="default"),
    "auditor": RoleRoutingConfig(runner="opencode", model="default"),
    "explorer": RoleRoutingConfig(runner="agy", model="default"),
    "worker": RoleRoutingConfig(runner="agy", model="default"),
    "reviewer": RoleRoutingConfig(runner="opencode", model="default"),
    "consolidator": RoleRoutingConfig(runner="agy", model="default"),
    "refuter": RoleRoutingConfig(runner="opencode", model="default"),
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


def parse_architecture_extra_checks(arch_path: Path) -> tuple[str, ...]:
    """Extract additional verification commands from architecture.md in order."""
    if not arch_path.is_file():
        return ()

    content = arch_path.read_text(encoding="utf-8")
    extracted: list[str] = []
    for line in content.splitlines():
        stripped = line.strip()
        match = _ARCH_EXTRA_CHECK_PATTERN.search(stripped)
        if not match:
            continue
        value = match.group(1).strip().strip("`").strip()
        if value and value.upper() != "N/A":
            extracted.append(value)
    return tuple(extracted)


def _parse_extra_checks(raw_value: Any) -> tuple[str, ...]:
    """Validate and normalize a YAML commands.extra_checks sequence."""
    if raw_value is None:
        return ()
    if isinstance(raw_value, (str, bytes)) or not isinstance(raw_value, (list, tuple)):
        raise ConfigLoadError("'commands.extra_checks' must be a list of command strings.")
    parsed: list[str] = []
    for item in raw_value:
        if not isinstance(item, str) or isinstance(item, bool):
            raise ConfigLoadError("Each entry in 'commands.extra_checks' must be a string.")
        cleaned = item.strip()
        if cleaned and cleaned.upper() != "N/A":
            parsed.append(cleaned)
    return tuple(parsed)


class _ConfigYamlLoader(yaml.SafeLoader):
    def get_single_data(self) -> Any:
        node = self.get_single_node()
        if isinstance(node, yaml.MappingNode):
            self.flatten_mapping(node)
            sections = [value for key, value in node.value if key.value == "acceptance"]
            if len(sections) > 1:
                raise ConfigLoadError("Duplicate 'acceptance' section.")
            if sections:
                self._validate_acceptance_nodes(sections[0], allow_sequences=True)
            early = [
                value for key, value in node.value if key.value == "early_feedback"
            ]
            if len(early) > 1:
                raise ConfigLoadError("Duplicate 'early_feedback' section.")
            if early:
                self._validate_unique_mapping_nodes(early[0], "early_feedback")
        return self.construct_document(node) if node is not None else None

    @classmethod
    def _validate_unique_mapping_nodes(cls, node: yaml.Node, path: str) -> None:
        if not isinstance(node, yaml.MappingNode):
            return
        cls._validate_mapping_keys(node, path)
        for key, value in node.value:
            if isinstance(value, yaml.MappingNode):
                cls._validate_mapping_keys(value, f"{path}.{key.value.strip()}")

    @staticmethod
    def _validate_mapping_keys(node: yaml.MappingNode, path: str) -> None:
        keys: set[str] = set()
        for key, _value in node.value:
            if (
                not isinstance(key, yaml.ScalarNode)
                or key.tag != "tag:yaml.org,2002:str"
                or key.value == "<<"
            ):
                raise ConfigLoadError(f"Invalid key in '{path}'.")
            stripped = key.value.strip()
            if stripped in keys:
                raise ConfigLoadError(f"Duplicate key in '{path}'.")
            keys.add(stripped)

    @classmethod
    def _validate_acceptance_nodes(cls, node: yaml.Node, *, allow_sequences: bool) -> None:
        if not isinstance(node, yaml.MappingNode):
            return
        keys: set[str] = set()
        for index, (key, value) in enumerate(node.value):
            if not isinstance(key, yaml.ScalarNode) or key.value in keys or key.value == "<<":
                raise ConfigLoadError("Invalid or duplicate key in 'acceptance' mapping.")
            keys.add(key.value)
            if allow_sequences and key.value == "mode" and isinstance(value, yaml.ScalarNode):
                # PyYAML resolves the bare string "off" as a YAML 1.1 boolean.
                if value.value == "off" and value.tag == "tag:yaml.org,2002:bool":
                    node.value[index] = (key, yaml.ScalarNode("tag:yaml.org,2002:str", "off"))
            if (
                allow_sequences
                and key.value == "scenarios"
                and isinstance(value, yaml.SequenceNode)
            ):
                for scenario in value.value:
                    cls._validate_acceptance_nodes(scenario, allow_sequences=False)


def _load_yaml_mapping(yaml_path: Path) -> dict[str, Any]:
    """Read a YAML file and ensure its root is a mapping."""
    try:
        raw = yaml.load(yaml_path.read_text(encoding="utf-8"), Loader=_ConfigYamlLoader)
    except yaml.YAMLError as exc:
        raise ConfigLoadError(f"Invalid YAML in {yaml_path}: {exc}") from exc

    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ConfigLoadError(f"Expected YAML mapping at root of {yaml_path}.")
    return raw


def _parse_stage(item: Any) -> PipelineStageConfig:
    """Parse a single stage mapping into PipelineStageConfig."""
    return parse_stage_mapping(item, error_cls=ConfigLoadError)


def _parse_acceptance(prev: AcceptanceConfig, raw: Any) -> AcceptanceConfig:
    if not isinstance(raw, dict) or raw.keys() - {"mode", "scenarios"}:
        raise ConfigLoadError("'acceptance' must be a mapping with only mode and scenarios.")
    mode = raw.get("mode", prev.mode)
    if mode not in ACCEPTANCE_MODES:
        raise ConfigLoadError("'acceptance.mode' must be off, shadow, or enforce.")
    if ACCEPTANCE_MODES.index(mode) < ACCEPTANCE_MODES.index(prev.mode):
        raise ConfigLoadError("'acceptance.mode' cannot lower the global acceptance mode.")

    scenarios = prev.scenarios
    if "scenarios" in raw:
        if not isinstance(raw["scenarios"], list):
            raise ConfigLoadError("'acceptance.scenarios' must be a list.")
        parsed: dict[str, AcceptanceScenario] = {}
        for index, item in enumerate(raw["scenarios"]):
            path = f"acceptance.scenarios[{index}]"
            fields = {"id", "criterion", "command", "expected_stdout"}
            if not isinstance(item, dict) or item.keys() - {"on_request"} != fields:
                raise ConfigLoadError(
                    f"'{path}' must contain id, criterion, command, expected_stdout."
                )
            if any(not isinstance(item[field], str) for field in fields):
                raise ConfigLoadError(f"'{path}' fields must be strings.")
            if type(item.get("on_request", False)) is not bool:
                raise ConfigLoadError(f"'{path}.on_request' must be boolean.")
            scenario = AcceptanceScenario(**item)
            if not _ACCEPTANCE_ID.fullmatch(scenario.id) or scenario.id in parsed:
                raise ConfigLoadError(f"'{path}.id' must be a unique, stable identifier.")
            if (
                not scenario.criterion.strip()
                or not scenario.criterion.isprintable()
                or len(scenario.criterion) > 240
            ):
                raise ConfigLoadError(f"'{path}.criterion' must be one line of 1–240 characters.")
            if not is_literal_command(scenario.command) or "\x00" in scenario.command:
                raise ConfigLoadError(f"'{path}.command' must be a non-empty literal command.")
            parsed[scenario.id] = scenario
        if prev.mode != "off":
            inherited = {scenario.id: scenario for scenario in prev.scenarios}
            for scenario_id in inherited.keys() & parsed.keys():
                if inherited[scenario_id] != parsed[scenario_id]:
                    raise ConfigLoadError("Repository acceptance cannot change global scenarios.")
            scenarios = tuple((inherited | parsed).values())
        else:
            scenarios = tuple(parsed.values())
    if mode != "off" and not scenarios:
        raise ConfigLoadError("Active acceptance requires at least one scenario.")
    if mode != "off" and all(s.on_request for s in scenarios):
        raise ConfigLoadError("Active acceptance requires a baseline scenario.")
    return AcceptanceConfig(mode, scenarios)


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
        kwargs = parse_odd_stage_options(stage.id, patch, ConfigLoadError)
        for field_name in (
            "enabled",
            "role",
            "read_only",
            "on_failure_goto",
            "on_escalate_goto",
            "max_retries",
            "require_approval",
            "decision_gate",
            "inject_context_brief",
            "risk_tiered_review",
            "handoff_output",
        ):
            if field_name in patch:
                kwargs[field_name] = patch[field_name]
        if "prompt_instructions" in patch:
            raw_prompt = patch["prompt_instructions"]
            kwargs["prompt_instructions"] = (
                str(raw_prompt) if raw_prompt is not None and str(raw_prompt).strip() else None
            )
        if "audit_verdict" in patch:
            raw_audit = patch["audit_verdict"]
            if raw_audit is not None and not isinstance(raw_audit, bool):
                raise ConfigLoadError(
                    f"stage_overrides['{stage.id}'].audit_verdict must be a boolean or null."
                )
            kwargs["audit_verdict"] = raw_audit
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


def _parse_presets(
    prev: dict[str, ModelPresetConfig],
    raw: Any,
) -> dict[str, ModelPresetConfig]:
    """Merge and validate named model presets from a YAML mapping."""
    if not isinstance(raw, dict):
        raise ConfigLoadError("'presets' must be a mapping.")
    merged = dict(prev)
    for preset_key, preset_data in raw.items():
        if not isinstance(preset_key, str) or not preset_key.strip():
            raise ConfigLoadError("Preset names in 'presets' must be non-empty strings.")
        preset_name = preset_key.strip()
        if not isinstance(preset_data, dict):
            raise ConfigLoadError(f"Preset '{preset_name}' must be a mapping.")
        description = str(preset_data.get("description", "") or "").strip()
        raw_roles = preset_data.get("roles")
        if not isinstance(raw_roles, dict) or not raw_roles:
            raise ConfigLoadError(
                f"Preset '{preset_name}' must define a non-empty 'roles' mapping."
            )
        parsed_roles: dict[str, RoleRoutingConfig] = {}
        for role_key, role_data in raw_roles.items():
            if not isinstance(role_key, str) or not role_key.strip():
                raise ConfigLoadError(
                    f"Role names in preset '{preset_name}' must be non-empty strings."
                )
            if not isinstance(role_data, dict):
                raise ConfigLoadError(
                    f"Role '{role_key}' in preset '{preset_name}' must be a mapping."
                )
            raw_runner = role_data.get("runner")
            if not isinstance(raw_runner, str) or not raw_runner.strip():
                raise ConfigLoadError(
                    f"Role '{role_key}' in preset '{preset_name}' must define a non-empty 'runner'."
                )
            raw_model = role_data.get("model", "default")
            if not isinstance(raw_model, str) or not raw_model.strip():
                raise ConfigLoadError(
                    f"Role '{role_key}' in preset '{preset_name}' must define a non-empty 'model'."
                )
            parsed_roles[role_key.strip()] = RoleRoutingConfig(
                runner=raw_runner.strip(),
                model=raw_model.strip(),
            )
        merged[preset_name] = ModelPresetConfig(
            name=preset_name,
            description=description,
            roles=parsed_roles,
        )
    return merged


def _parse_model_catalog(
    prev: dict[str, tuple[str, ...]],
    raw: Any,
) -> dict[str, tuple[str, ...]]:
    """Merge and validate runner -> available model list mappings."""
    if not isinstance(raw, dict):
        raise ConfigLoadError("'model_catalog' must be a mapping of runner -> model list.")
    merged = dict(prev)
    for runner_key, models_raw in raw.items():
        if not isinstance(runner_key, str) or not runner_key.strip():
            raise ConfigLoadError("Runner keys in 'model_catalog' must be non-empty strings.")
        runner_name = runner_key.strip()
        if not isinstance(models_raw, (list, tuple)) or not models_raw:
            raise ConfigLoadError(
                f"'model_catalog.{runner_name}' must be a non-empty list of model names."
            )
        parsed_models: list[str] = []
        for item in models_raw:
            if not isinstance(item, str) or not item.strip():
                raise ConfigLoadError(
                    f"'model_catalog.{runner_name}' entries must be non-empty strings."
                )
            parsed_models.append(item.strip())
        merged[runner_name] = tuple(parsed_models)
    return merged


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
        merge_on_human_approval=bool(
            raw.get("merge_on_human_approval", prev.merge_on_human_approval)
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


def _parse_no_whitespace_token(
    raw_value: Any,
    field_name: str,
    *,
    allow_none: bool,
) -> str | None:
    """Parse a string token without internal whitespace, optionally allowing None."""
    if allow_none and raw_value is None:
        return None
    if isinstance(raw_value, bool) or not isinstance(raw_value, str):
        expectation = "a string or null" if allow_none else "a non-empty string"
        raise ConfigLoadError(f"'{field_name}' must be {expectation}.")
    stripped = raw_value.strip()
    if not stripped or any(ch.isspace() for ch in stripped):
        raise ConfigLoadError(
            f"'{field_name}' must be a non-empty string without whitespace."
        )
    return stripped


def _parse_optional_non_empty_str(raw_value: Any, field_name: str) -> str | None:
    """Parse an optional non-empty string (allowing explicit null)."""
    if raw_value is None:
        return None
    if isinstance(raw_value, bool) or not isinstance(raw_value, str):
        raise ConfigLoadError(f"'{field_name}' must be a non-empty string or null.")
    stripped = raw_value.strip()
    if not stripped:
        raise ConfigLoadError(f"'{field_name}' must be non-empty when set.")
    return stripped


def _validate_common_container_config(
    config: DockerRunnerConfig | VerifyDockerConfig,
    section: str,
) -> None:
    """Enforce shared security and resource invariants for container configs."""
    if config.enabled and not config.image.strip():
        raise ConfigLoadError(
            f"'{section}.image' must be non-empty when {section}.enabled is true."
        )
    if not config.binary.strip() or any(ch.isspace() for ch in config.binary):
        raise ConfigLoadError(
            f"'{section}.binary' must be a non-empty executable name without whitespace."
        )
    if config.docker_host is not None and (
        not config.docker_host.strip() or any(ch.isspace() for ch in config.docker_host)
    ):
        raise ConfigLoadError(
            f"'{section}.docker_host' must be a non-empty URI without whitespace."
        )
    if not config.network.strip():
        raise ConfigLoadError(f"'{section}.network' must be non-empty.")
    if not config.memory_limit.strip():
        raise ConfigLoadError(f"'{section}.memory_limit' must be non-empty.")
    if config.cpus <= 0 or math.isnan(config.cpus) or math.isinf(config.cpus):
        raise ConfigLoadError(f"'{section}.cpus' must be > 0.")
    if config.pids_limit < 16:
        raise ConfigLoadError(f"'{section}.pids_limit' must be >= 16.")
    if config.cleanup_timeout_sec <= 0:
        raise ConfigLoadError(f"'{section}.cleanup_timeout_sec' must be > 0.")
    if not config.workdir_container.strip() or not PurePosixPath(
        config.workdir_container
    ).is_absolute():
        raise ConfigLoadError(f"'{section}.workdir_container' must be a non-empty absolute path.")

    for mount in config.extra_mounts:
        for label, raw_path in (("source", mount.source), ("target", mount.target)):
            if not raw_path.strip() or not PurePosixPath(raw_path).is_absolute():
                raise ConfigLoadError(
                    f"'{section}.extra_mounts.{label}' must be a non-empty absolute path."
                )
            if is_forbidden_mount_path(
                raw_path, check_host_fs=(label == "source"), full_scan=True
            ):
                raise ConfigLoadError(
                    f"Forbidden docker mount path '{raw_path}' in {section}.extra_mounts.{label}."
                )

    for env_name in config.env_passthrough:
        stripped = env_name.strip()
        if not stripped:
            raise ConfigLoadError(f"'{section}.env_passthrough' entries must be non-empty strings.")
        if stripped.upper() in SECRET_ENV_DENYLIST or is_denied_env_key(stripped):
            raise ConfigLoadError(
                f"Forbidden secret variable '{stripped}' in {section}.env_passthrough."
            )

    if config.seccomp_profile is not None and not is_valid_seccomp_profile(config.seccomp_profile):
        raise ConfigLoadError(
            f"'{section}.seccomp_profile' must be 'unconfined' or a valid non-forbidden "
            "absolute path."
        )


def _validate_docker_config(config: DockerRunnerConfig) -> None:
    """Enforce security and resource invariants on a DockerRunnerConfig."""
    _validate_common_container_config(config, "docker")


def _validate_verify_docker_config(config: VerifyDockerConfig) -> None:
    """Enforce security and resource invariants on a VerifyDockerConfig."""
    _validate_common_container_config(config, "verify_docker")
    if config.shm_size is not None and not config.shm_size.strip():
        raise ConfigLoadError("'verify_docker.shm_size' must be non-empty when set.")
    if (
        not config.artifacts_container_dir.strip()
        or not PurePosixPath(config.artifacts_container_dir).is_absolute()
    ):
        raise ConfigLoadError(
            "'verify_docker.artifacts_container_dir' must be a non-empty absolute path."
        )
    if is_forbidden_mount_path(config.artifacts_container_dir, check_host_fs=False):
        raise ConfigLoadError(
            f"Forbidden path '{config.artifacts_container_dir}' in "
            "'verify_docker.artifacts_container_dir'."
        )


def _parse_common_container_fields(
    prev: DockerRunnerConfig | VerifyDockerConfig,
    raw: Any,
    section: str,
) -> dict[str, Any]:
    """Parse shared container configuration fields from a YAML mapping."""
    if not isinstance(raw, dict):
        raise ConfigLoadError(f"'{section}' must be a mapping.")

    image = (
        ""
        if "image" in raw and raw["image"] is None
        else str(raw.get("image", prev.image)).strip()
    )
    binary = (
        _parse_no_whitespace_token(raw["binary"], f"{section}.binary", allow_none=False)
        if "binary" in raw
        else prev.binary
    )
    assert binary is not None
    docker_host = (
        _parse_no_whitespace_token(raw["docker_host"], f"{section}.docker_host", allow_none=True)
        if "docker_host" in raw
        else prev.docker_host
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
        _parse_strict_float(raw["cpus"], f"{section}.cpus")
        if "cpus" in raw
        else prev.cpus
    )
    pids_limit = (
        _parse_strict_int(raw["pids_limit"], f"{section}.pids_limit")
        if "pids_limit" in raw
        else prev.pids_limit
    )
    cleanup_timeout_sec = (
        _parse_strict_int(raw["cleanup_timeout_sec"], f"{section}.cleanup_timeout_sec")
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
            raise ConfigLoadError(f"'{section}.seccomp_profile' must be a string or null.")
        else:
            seccomp_profile = raw_seccomp.strip()
            if not seccomp_profile:
                raise ConfigLoadError(f"'{section}.seccomp_profile' must be non-empty when set.")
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
            raise ConfigLoadError(f"'{section}.extra_mounts' must be a list of mappings.")
        else:
            parsed_mounts: list[DockerMountSpec] = []
            for item in raw_mounts:
                if not isinstance(item, dict):
                    raise ConfigLoadError(
                        f"Each entry in '{section}.extra_mounts' must be a mapping."
                    )
                src = "" if item.get("source") is None else str(item.get("source")).strip()
                tgt = "" if item.get("target") is None else str(item.get("target")).strip()
                runner = item.get("runner")
                if "runner" in item and (not isinstance(runner, str) or not runner.strip()):
                    raise ConfigLoadError(
                        f"'{section}.extra_mounts.runner' must be a non-empty string."
                    )
                parsed_mounts.append(
                    DockerMountSpec(
                        source=src,
                        target=tgt,
                        read_only=bool(item.get("read_only", False)),
                        runner=runner.strip() if runner is not None else None,
                    )
                )
            extra_mounts = tuple(parsed_mounts)

    env_passthrough = prev.env_passthrough
    if "env_passthrough" in raw:
        raw_env = raw["env_passthrough"]
        if raw_env is None:
            env_passthrough = ()
        elif not isinstance(raw_env, (list, tuple)):
            raise ConfigLoadError(f"'{section}.env_passthrough' must be a list of variable names.")
        else:
            env_passthrough = tuple("" if item is None else str(item).strip() for item in raw_env)

    return {
        "enabled": bool(raw.get("enabled", prev.enabled)),
        "image": image,
        "binary": binary,
        "docker_host": docker_host,
        "network": network,
        "memory_limit": memory_limit,
        "cpus": cpus,
        "pids_limit": pids_limit,
        "user": user,
        "workdir_container": workdir_container,
        "remove_container": bool(raw.get("remove_container", prev.remove_container)),
        "cleanup_timeout_sec": cleanup_timeout_sec,
        "seccomp_profile": seccomp_profile,
        "extra_mounts": extra_mounts,
        "env_passthrough": env_passthrough,
    }


def _parse_docker(prev: DockerRunnerConfig, raw: Any, *, global_layer: bool) -> DockerRunnerConfig:
    """Merge and validate a docker YAML mapping onto an existing DockerRunnerConfig."""
    fields = _parse_common_container_fields(prev, raw, "docker")
    key = "codex_rootless_setfcap"
    enabled = raw.get(key, prev.codex_rootless_setfcap)
    if not isinstance(enabled, bool):
        raise ConfigLoadError(f"'docker.{key}' must be a boolean.")
    if enabled:
        if not global_layer and (
            key in raw
            or fields["binary"] != prev.binary
            or fields["docker_host"] != prev.docker_host
        ):
            raise ConfigLoadError(f"'docker.{key}' and its daemon must be configured globally.")
        if fields["user"] != "0:0":
            raise ConfigLoadError(f"'docker.{key}' requires docker.user = '0:0'.")
    docker_cfg = DockerRunnerConfig(**fields, codex_rootless_setfcap=enabled)
    _validate_docker_config(docker_cfg)
    return docker_cfg


def _parse_verify_docker(prev: VerifyDockerConfig, raw: Any) -> VerifyDockerConfig:
    """Merge and validate a verify_docker YAML mapping onto an existing VerifyDockerConfig."""
    fields = _parse_common_container_fields(prev, raw, "verify_docker")
    shm_size = (
        _parse_optional_non_empty_str(raw["shm_size"], "verify_docker.shm_size")
        if "shm_size" in raw
        else prev.shm_size
    )
    if "artifacts_container_dir" in raw:
        raw_artifacts_dir = raw["artifacts_container_dir"]
        if isinstance(raw_artifacts_dir, bool) or (
            raw_artifacts_dir is not None and not isinstance(raw_artifacts_dir, str)
        ):
            raise ConfigLoadError("'verify_docker.artifacts_container_dir' must be a string.")
        artifacts_container_dir = (
            "" if raw_artifacts_dir is None else raw_artifacts_dir.strip()
        )
    else:
        artifacts_container_dir = prev.artifacts_container_dir

    verify_cfg = VerifyDockerConfig(
        **fields,
        shm_size=shm_size,
        artifacts_container_dir=artifacts_container_dir,
    )
    _validate_verify_docker_config(verify_cfg)
    return verify_cfg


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


def _validate_issue_label_field(value: str, field_name: str) -> str:
    """Validate that an issue label string is non-empty and does not start with '-'."""
    stripped = value.strip()
    if not stripped or stripped.startswith("-"):
        raise ConfigLoadError(
            f"'{field_name}' must be a non-empty label name not starting with '-'."
        )
    return stripped


def _validate_issues_config(config: IssueTriggerConfig) -> None:
    """Enforce invariants on an IssueTriggerConfig."""
    _validate_issue_label_field(config.trigger_label, "issues.trigger_label")
    _validate_issue_label_field(config.queued_label, "issues.queued_label")
    if config.limit < 1:
        raise ConfigLoadError("'issues.limit' must be >= 1.")
    if config.workflow is not None:
        try:
            validate_workflow_name(config.workflow)
        except WorkflowLoadError as exc:
            raise ConfigLoadError(str(exc)) from exc


def _parse_issues(prev: IssueTriggerConfig, raw: Any) -> IssueTriggerConfig:
    """Merge and validate an `issues` YAML mapping onto an existing IssueTriggerConfig."""
    if not isinstance(raw, dict):
        raise ConfigLoadError("'issues' must be a mapping.")

    if "trigger_label" in raw:
        raw_trigger = raw["trigger_label"]
        if isinstance(raw_trigger, bool) or not isinstance(raw_trigger, str):
            raise ConfigLoadError("'issues.trigger_label' must be a non-empty string.")
        trigger_label = _validate_issue_label_field(raw_trigger, "issues.trigger_label")
    else:
        trigger_label = prev.trigger_label

    if "queued_label" in raw:
        raw_queued = raw["queued_label"]
        if isinstance(raw_queued, bool) or not isinstance(raw_queued, str):
            raise ConfigLoadError("'issues.queued_label' must be a non-empty string.")
        queued_label = _validate_issue_label_field(raw_queued, "issues.queued_label")
    else:
        queued_label = prev.queued_label

    limit = _parse_strict_int(raw["limit"], "issues.limit") if "limit" in raw else prev.limit

    if "workflow" in raw:
        raw_wf = raw["workflow"]
        if raw_wf is None:
            workflow = None
        elif isinstance(raw_wf, bool) or not isinstance(raw_wf, str) or not raw_wf.strip():
            raise ConfigLoadError("'issues.workflow' must be a non-empty string or null.")
        else:
            try:
                workflow = validate_workflow_name(raw_wf)
            except WorkflowLoadError as exc:
                raise ConfigLoadError(str(exc)) from exc
    else:
        workflow = prev.workflow

    issues_cfg = IssueTriggerConfig(
        enabled=bool(raw.get("enabled", prev.enabled)),
        trigger_label=trigger_label,
        queued_label=queued_label,
        remove_trigger_label=bool(
            raw.get("remove_trigger_label", prev.remove_trigger_label)
        ),
        comment_on_enqueue=bool(raw.get("comment_on_enqueue", prev.comment_on_enqueue)),
        limit=limit,
        pause_after_spec=bool(raw.get("pause_after_spec", prev.pause_after_spec)),
        workflow=workflow,
    )
    _validate_issues_config(issues_cfg)
    return issues_cfg


def _validate_scan_dir(value: Any) -> str:
    """Validate a single relative scan_dirs entry without traversal or absolute paths."""
    if isinstance(value, bool) or not isinstance(value, str):
        raise ConfigLoadError("'artifacts.scan_dirs' entries must be relative path strings.")
    stripped = value.strip()
    if not stripped or "\\" in stripped or stripped.startswith("/"):
        raise ConfigLoadError(f"Invalid relative path '{value}' in 'artifacts.scan_dirs'.")
    posix_path = PurePosixPath(stripped)
    if posix_path.is_absolute() or ".." in posix_path.parts or posix_path.parts in ((), (".",)):
        raise ConfigLoadError(
            f"'artifacts.scan_dirs' entry '{value}' must be a safe relative directory."
        )
    return posix_path.as_posix()


def _validate_artifacts_config(config: ArtifactsConfig) -> None:
    """Enforce bounds and path safety invariants on an ArtifactsConfig."""
    if config.max_file_bytes <= 0:
        raise ConfigLoadError("'artifacts.max_file_bytes' must be > 0.")
    if config.max_task_bytes <= 0:
        raise ConfigLoadError("'artifacts.max_task_bytes' must be > 0.")
    if config.max_files_per_task < 0:
        raise ConfigLoadError("'artifacts.max_files_per_task' must be >= 0.")
    if config.max_diff_bytes <= 0:
        raise ConfigLoadError("'artifacts.max_diff_bytes' must be > 0.")
    if config.retention_days < 0:
        raise ConfigLoadError("'artifacts.retention_days' must be >= 0.")
    for entry in config.scan_dirs:
        _validate_scan_dir(entry)


def _parse_artifacts(
    prev: ArtifactsConfig,
    raw: Any,
    *,
    base_dir: Path | None = None,
) -> ArtifactsConfig:
    """Merge and validate an `artifacts` YAML mapping onto an existing ArtifactsConfig."""
    if not isinstance(raw, dict):
        raise ConfigLoadError("'artifacts' must be a mapping.")

    if "root_dir" in raw:
        raw_root = raw["root_dir"]
        if raw_root is None:
            root_dir = None
        elif isinstance(raw_root, bool) or not isinstance(raw_root, str) or not raw_root.strip():
            raise ConfigLoadError("'artifacts.root_dir' must be a non-empty path string or null.")
        else:
            candidate = Path(raw_root.strip())
            if not candidate.is_absolute() and base_dir is not None:
                candidate = base_dir / candidate
            root_dir = candidate.resolve()
    else:
        root_dir = prev.root_dir

    max_file_bytes = (
        _parse_strict_int(raw["max_file_bytes"], "artifacts.max_file_bytes")
        if "max_file_bytes" in raw
        else prev.max_file_bytes
    )
    max_task_bytes = (
        _parse_strict_int(raw["max_task_bytes"], "artifacts.max_task_bytes")
        if "max_task_bytes" in raw
        else prev.max_task_bytes
    )
    max_files_per_task = (
        _parse_strict_int(raw["max_files_per_task"], "artifacts.max_files_per_task")
        if "max_files_per_task" in raw
        else prev.max_files_per_task
    )
    max_diff_bytes = (
        _parse_strict_int(raw["max_diff_bytes"], "artifacts.max_diff_bytes")
        if "max_diff_bytes" in raw
        else prev.max_diff_bytes
    )
    retention_days = (
        _parse_strict_int(raw["retention_days"], "artifacts.retention_days")
        if "retention_days" in raw
        else prev.retention_days
    )

    if "scan_dirs" in raw:
        raw_scan_dirs = raw["scan_dirs"]
        if raw_scan_dirs is None:
            scan_dirs: tuple[str, ...] = ()
        elif not isinstance(raw_scan_dirs, (list, tuple)):
            raise ConfigLoadError("'artifacts.scan_dirs' must be a list of relative paths.")
        else:
            scan_dirs = tuple(_validate_scan_dir(item) for item in raw_scan_dirs)
    else:
        scan_dirs = prev.scan_dirs

    if "auto_prune_on_complete" in raw:
        raw_auto = raw["auto_prune_on_complete"]
        if not isinstance(raw_auto, bool):
            raise ConfigLoadError("'artifacts.auto_prune_on_complete' must be a boolean.")
        auto_prune_on_complete = raw_auto
    else:
        auto_prune_on_complete = prev.auto_prune_on_complete

    artifacts_cfg = ArtifactsConfig(
        root_dir=root_dir,
        max_file_bytes=max_file_bytes,
        max_task_bytes=max_task_bytes,
        max_files_per_task=max_files_per_task,
        max_diff_bytes=max_diff_bytes,
        scan_dirs=scan_dirs,
        retention_days=retention_days,
        auto_prune_on_complete=auto_prune_on_complete,
    )
    _validate_artifacts_config(artifacts_cfg)
    return artifacts_cfg


_COOKIE_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def _parse_optional_resolved_path(
    raw_value: Any,
    field_name: str,
    *,
    base_dir: Path | None,
) -> Path | None:
    if raw_value is None:
        return None
    if isinstance(raw_value, bool) or not isinstance(raw_value, str) or not raw_value.strip():
        raise ConfigLoadError(f"'{field_name}' must be a non-empty path string or null.")
    candidate = Path(raw_value.strip())
    if not candidate.is_absolute() and base_dir is not None:
        candidate = base_dir / candidate
    return candidate.resolve()


def _validate_web_config(config: WebConfig) -> None:
    """Enforce bounds and security invariants on a WebConfig."""
    if not config.host.strip():
        raise ConfigLoadError("'web.host' must be a non-empty string.")
    if config.port < 1 or config.port > 65535:
        raise ConfigLoadError("'web.port' must be between 1 and 65535.")
    if not config.token_env.strip():
        raise ConfigLoadError("'web.token_env' must be a non-empty string.")
    if not config.cookie_name.strip() or not _COOKIE_NAME_RE.fullmatch(config.cookie_name):
        raise ConfigLoadError(
            "'web.cookie_name' must be a non-empty token containing only [A-Za-z0-9._-]."
        )


def _parse_web(
    prev: WebConfig,
    raw: Any,
    *,
    base_dir: Path | None = None,
) -> WebConfig:
    """Merge and validate a `web` YAML mapping onto an existing WebConfig."""
    if not isinstance(raw, dict):
        raise ConfigLoadError("'web' must be a mapping.")

    if "host" in raw:
        raw_host = raw["host"]
        if isinstance(raw_host, bool) or not isinstance(raw_host, str) or not raw_host.strip():
            raise ConfigLoadError("'web.host' must be a non-empty string.")
        host = raw_host.strip()
    else:
        host = prev.host

    port = _parse_strict_int(raw["port"], "web.port") if "port" in raw else prev.port

    if "token_env" in raw:
        raw_env = raw["token_env"]
        if isinstance(raw_env, bool) or not isinstance(raw_env, str) or not raw_env.strip():
            raise ConfigLoadError("'web.token_env' must be a non-empty string.")
        token_env = raw_env.strip()
    else:
        token_env = prev.token_env

    if "cookie_name" in raw:
        raw_cname = raw["cookie_name"]
        if isinstance(raw_cname, bool) or not isinstance(raw_cname, str) or not raw_cname.strip():
            raise ConfigLoadError("'web.cookie_name' must be a non-empty string.")
        cookie_name = raw_cname.strip()
    else:
        cookie_name = prev.cookie_name

    if "cookie_secure" in raw:
        raw_secure = raw["cookie_secure"]
        if not isinstance(raw_secure, bool):
            raise ConfigLoadError("'web.cookie_secure' must be a boolean.")
        cookie_secure = raw_secure
    else:
        cookie_secure = prev.cookie_secure

    static_dir = (
        _parse_optional_resolved_path(raw["static_dir"], "web.static_dir", base_dir=base_dir)
        if "static_dir" in raw
        else prev.static_dir
    )
    events_path = (
        _parse_optional_resolved_path(raw["events_path"], "web.events_path", base_dir=base_dir)
        if "events_path" in raw
        else prev.events_path
    )
    live_logs_dir = (
        _parse_optional_resolved_path(
            raw["live_logs_dir"], "web.live_logs_dir", base_dir=base_dir
        )
        if "live_logs_dir" in raw
        else prev.live_logs_dir
    )

    repos = dict(prev.repos)
    if "repos" in raw and raw["repos"] is not None:
        raw_repos = raw["repos"]
        if not isinstance(raw_repos, dict):
            raise ConfigLoadError("'web.repos' must be a mapping of alias -> path.")
        for alias, repo_val in raw_repos.items():
            if not isinstance(alias, str) or not alias.strip():
                raise ConfigLoadError("'web.repos' aliases must be non-empty strings.")
            if isinstance(repo_val, bool) or not isinstance(repo_val, str) or not repo_val.strip():
                raise ConfigLoadError(
                    f"'web.repos.{alias}' must be a non-empty path string."
                )
            candidate = Path(repo_val.strip())
            if not candidate.is_absolute() and base_dir is not None:
                candidate = (base_dir / candidate).resolve()
            repos[alias.strip()] = candidate

    cors_origins = prev.cors_origins
    if "cors_origins" in raw:
        raw_cors = raw["cors_origins"]
        if raw_cors is None:
            cors_origins = ()
        elif not isinstance(raw_cors, (list, tuple)):
            raise ConfigLoadError("'web.cors_origins' must be a list of origin strings.")
        else:
            parsed_origins: list[str] = []
            for item in raw_cors:
                if isinstance(item, bool) or not isinstance(item, str) or not item.strip():
                    raise ConfigLoadError(
                        "'web.cors_origins' entries must be non-empty origin strings."
                    )
                parsed_origins.append(item.strip().rstrip("/"))
            cors_origins = tuple(parsed_origins)

    web_cfg = WebConfig(
        host=host,
        port=port,
        token_env=token_env,
        cookie_name=cookie_name,
        cookie_secure=cookie_secure,
        static_dir=static_dir,
        events_path=events_path,
        live_logs_dir=live_logs_dir,
        repos=repos,
        cors_origins=cors_origins,
    )
    _validate_web_config(web_cfg)
    return web_cfg


_PRIVILEGED_OPS_KEYS: frozenset[str] = frozenset(
    {"projects", "facts", "probes", "sources", "discovery_probe_timeout_sec"}
)
_REPO_ALLOWED_OPS_KEYS: frozenset[str] = frozenset(
    {"enabled", "default_environment", "max_chars", "compact_max_chars"}
)
_GLOBAL_ALLOWED_OPS_KEYS: frozenset[str] = frozenset(
    {*_REPO_ALLOWED_OPS_KEYS, "discovery_probe_timeout_sec", "projects"}
)
_FACT_ALLOWED_KEYS: frozenset[str] = frozenset(
    {"key", "value", "topic", "environment", "level", "source", "observed_at", "ttl"}
)
_PROBE_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "id",
        "command",
        "environment",
        "topic",
        "fact_key",
        "ttl",
        "timeout_sec",
        "max_output_bytes",
        "verify_on_resolve",
    }
)


def _require_non_empty_str(raw_value: Any, field_name: str) -> str:
    if isinstance(raw_value, bool) or not isinstance(raw_value, str) or not raw_value.strip():
        raise ConfigLoadError(f"'{field_name}' must be a non-empty string.")
    return raw_value.strip()


def _parse_operational_fact(raw: Any, path: str) -> InstallationOperationalFact:
    if not isinstance(raw, dict):
        raise ConfigLoadError(f"'{path}' must be a mapping.")
    unknown = set(raw.keys()) - _FACT_ALLOWED_KEYS
    if unknown:
        raise ConfigLoadError(f"Unknown keys in '{path}': {', '.join(sorted(unknown))}.")
    key = _require_non_empty_str(raw.get("key"), f"{path}.key")
    value = _require_non_empty_str(raw.get("value"), f"{path}.value")
    topic = _require_non_empty_str(raw.get("topic"), f"{path}.topic")
    environment = _require_non_empty_str(raw.get("environment"), f"{path}.environment")
    raw_level = raw.get("level", OperationalFactLevel.OBSERVED.value)
    try:
        level = OperationalFactLevel(_require_non_empty_str(raw_level, f"{path}.level").lower())
    except ValueError as exc:
        raise ConfigLoadError(f"'{path}.level' must be example, declared, or observed.") from exc
    source = (
        _require_non_empty_str(raw["source"], f"{path}.source")
        if "source" in raw and raw["source"] is not None
        else "install:config"
    )
    observed_at = (
        _parse_optional_non_empty_str(raw["observed_at"], f"{path}.observed_at")
        if "observed_at" in raw
        else None
    )
    ttl = _parse_optional_non_empty_str(raw["ttl"], f"{path}.ttl") if "ttl" in raw else None
    if ttl is not None and parse_ttl_duration(ttl) is None:
        raise ConfigLoadError(f"'{path}.ttl' must be a valid duration such as 24h or 7d.")
    return InstallationOperationalFact(
        key=key,
        value=value,
        topic=topic,
        environment=environment,
        level=level,
        source=source,
        observed_at=observed_at,
        ttl=ttl,
    )


def _parse_operational_probe(raw: Any, path: str) -> OperationalProbeConfig:
    if not isinstance(raw, dict):
        raise ConfigLoadError(f"'{path}' must be a mapping.")
    unknown = set(raw.keys()) - _PROBE_ALLOWED_KEYS
    if unknown:
        raise ConfigLoadError(f"Unknown keys in '{path}': {', '.join(sorted(unknown))}.")
    probe_id = _require_non_empty_str(raw.get("id"), f"{path}.id")
    raw_cmd = raw.get("command")
    if not isinstance(raw_cmd, list) or not raw_cmd:
        raise ConfigLoadError(f"'{path}.command' must be a non-empty list of strings.")
    cmd: list[str] = []
    for idx, token in enumerate(raw_cmd):
        if isinstance(token, bool) or not isinstance(token, str) or not token or "\x00" in token:
            raise ConfigLoadError(f"'{path}.command[{idx}]' must be a valid non-empty string.")
        cmd.append(token)
    if is_shell_wrapper_command(cmd):
        raise ConfigLoadError(f"'{path}.command' must not invoke a shell wrapper.")

    environment = (
        _require_non_empty_str(raw["environment"], f"{path}.environment")
        if "environment" in raw and raw["environment"] is not None
        else "all"
    )
    topic = (
        _parse_optional_non_empty_str(raw["topic"], f"{path}.topic") if "topic" in raw else None
    )
    fact_key = (
        _require_non_empty_str(raw["fact_key"], f"{path}.fact_key")
        if "fact_key" in raw and raw["fact_key"] is not None
        else "observed"
    )
    ttl = (
        _require_non_empty_str(raw["ttl"], f"{path}.ttl")
        if "ttl" in raw and raw["ttl"] is not None
        else "24h"
    )
    if parse_ttl_duration(ttl) is None:
        raise ConfigLoadError(f"'{path}.ttl' must be a valid duration such as 24h or 7d.")
    timeout_sec = (
        _parse_strict_int(raw["timeout_sec"], f"{path}.timeout_sec")
        if "timeout_sec" in raw
        else 10
    )
    if timeout_sec <= 0:
        raise ConfigLoadError(f"'{path}.timeout_sec' must be > 0.")
    max_output_bytes = (
        _parse_strict_int(raw["max_output_bytes"], f"{path}.max_output_bytes")
        if "max_output_bytes" in raw
        else 4096
    )
    if max_output_bytes < 64:
        raise ConfigLoadError(f"'{path}.max_output_bytes' must be >= 64.")
    verify_on_resolve = raw.get("verify_on_resolve", False)
    if not isinstance(verify_on_resolve, bool):
        raise ConfigLoadError(f"'{path}.verify_on_resolve' must be a boolean.")
    return OperationalProbeConfig(
        id=probe_id,
        command=tuple(cmd),
        environment=environment,
        topic=topic,
        fact_key=fact_key,
        ttl=ttl,
        timeout_sec=timeout_sec,
        max_output_bytes=max_output_bytes,
        verify_on_resolve=verify_on_resolve,
    )


def _parse_operational_context(
    prev: OperationalContextConfig,
    raw: Any,
    *,
    yaml_dir: Path | None,
    global_layer: bool,
) -> OperationalContextConfig:
    """Merge and validate operational_context enforcing global vs repository trust boundary."""
    if not isinstance(raw, dict):
        raise ConfigLoadError("'operational_context' must be a mapping.")

    if not global_layer:
        privileged = sorted(set(raw.keys()) & _PRIVILEGED_OPS_KEYS)
        if privileged:
            raise ConfigLoadError(
                "Repository factory.yaml cannot configure global operational_context "
                f"fields: {', '.join(privileged)}."
            )
        unknown = set(raw.keys()) - _REPO_ALLOWED_OPS_KEYS
        if unknown:
            raise ConfigLoadError(
                f"Unknown keys in repository 'operational_context': {', '.join(sorted(unknown))}."
            )
    else:
        unknown = set(raw.keys()) - _GLOBAL_ALLOWED_OPS_KEYS
        if unknown:
            raise ConfigLoadError(
                f"Unknown keys in 'operational_context': {', '.join(sorted(unknown))}."
            )

    if "enabled" in raw:
        raw_enabled = raw["enabled"]
        if not isinstance(raw_enabled, bool):
            raise ConfigLoadError("'operational_context.enabled' must be a boolean.")
        if not global_layer and not prev.enabled and raw_enabled:
            raise ConfigLoadError(
                "Repository factory.yaml cannot re-enable operational_context disabled globally."
            )
        enabled = raw_enabled
    else:
        enabled = prev.enabled

    default_environment = (
        _parse_optional_non_empty_str(
            raw["default_environment"], "operational_context.default_environment"
        )
        if "default_environment" in raw
        else prev.default_environment
    )

    max_chars = (
        _parse_strict_int(raw["max_chars"], "operational_context.max_chars")
        if "max_chars" in raw
        else prev.max_chars
    )
    if max_chars <= 0:
        raise ConfigLoadError("'operational_context.max_chars' must be > 0.")
    if not global_layer and max_chars > prev.max_chars:
        raise ConfigLoadError(
            "Repository 'operational_context.max_chars' cannot exceed global max_chars."
        )

    compact_max_chars = (
        _parse_strict_int(raw["compact_max_chars"], "operational_context.compact_max_chars")
        if "compact_max_chars" in raw
        else prev.compact_max_chars
    )
    if compact_max_chars <= 0:
        raise ConfigLoadError("'operational_context.compact_max_chars' must be > 0.")
    if not global_layer and compact_max_chars > prev.compact_max_chars:
        raise ConfigLoadError(
            "Repository 'operational_context.compact_max_chars' cannot exceed global limit."
        )

    discovery_probe_timeout_sec = (
        _parse_strict_int(
            raw["discovery_probe_timeout_sec"],
            "operational_context.discovery_probe_timeout_sec",
        )
        if "discovery_probe_timeout_sec" in raw
        else prev.discovery_probe_timeout_sec
    )
    if discovery_probe_timeout_sec < 1 or discovery_probe_timeout_sec > 10:
        raise ConfigLoadError(
            "'operational_context.discovery_probe_timeout_sec' must be between 1 and 10."
        )

    projects = dict(prev.projects)
    if "projects" in raw and raw["projects"] is not None:
        raw_projects = raw["projects"]
        if not isinstance(raw_projects, dict):
            raise ConfigLoadError("'operational_context.projects' must be a mapping.")
        for project_key, raw_proj in raw_projects.items():
            clean_key = _require_non_empty_str(project_key, "operational_context.projects key")
            if not isinstance(raw_proj, dict):
                raise ConfigLoadError(
                    f"'operational_context.projects.{clean_key}' must be a mapping."
                )
            unknown_proj = set(raw_proj.keys()) - {"repo_path", "facts", "probes"}
            if unknown_proj:
                raise ConfigLoadError(
                    f"Unknown keys in 'operational_context.projects.{clean_key}': "
                    f"{', '.join(sorted(unknown_proj))}."
                )
            resolved_repo_path: str | None = None
            if "repo_path" in raw_proj and raw_proj["repo_path"] is not None:
                raw_rp = _require_non_empty_str(
                    raw_proj["repo_path"], f"operational_context.projects.{clean_key}.repo_path"
                )
                rp_candidate = Path(raw_rp)
                if not rp_candidate.is_absolute() and yaml_dir is not None:
                    rp_candidate = yaml_dir / rp_candidate
                resolved_repo_path = str(rp_candidate.resolve())

            parsed_facts: list[InstallationOperationalFact] = []
            if "facts" in raw_proj and raw_proj["facts"] is not None:
                if not isinstance(raw_proj["facts"], list):
                    raise ConfigLoadError(
                        f"'operational_context.projects.{clean_key}.facts' must be a list."
                    )
                for idx, entry in enumerate(raw_proj["facts"]):
                    parsed_facts.append(
                        _parse_operational_fact(
                            entry, f"operational_context.projects.{clean_key}.facts[{idx}]"
                        )
                    )

            parsed_probes: list[OperationalProbeConfig] = []
            if "probes" in raw_proj and raw_proj["probes"] is not None:
                if not isinstance(raw_proj["probes"], list):
                    raise ConfigLoadError(
                        f"'operational_context.projects.{clean_key}.probes' must be a list."
                    )
                for idx, entry in enumerate(raw_proj["probes"]):
                    parsed_probes.append(
                        _parse_operational_probe(
                            entry, f"operational_context.projects.{clean_key}.probes[{idx}]"
                        )
                    )

            projects[clean_key] = ProjectOperationalConfig(
                project_key=clean_key,
                repo_path=resolved_repo_path,
                facts=tuple(parsed_facts),
                probes=tuple(parsed_probes),
            )

    return OperationalContextConfig(
        enabled=enabled,
        default_environment=default_environment,
        max_chars=max_chars,
        compact_max_chars=compact_max_chars,
        discovery_probe_timeout_sec=discovery_probe_timeout_sec,
        projects=projects,
    )


def _parse_budget(base: BudgetConfig, raw_value: Any, *, global_layer: bool) -> BudgetConfig:
    if not isinstance(raw_value, dict):
        raise ConfigLoadError("'budget' must be a mapping.")
    trusted = {"max_order_calls", "max_month_calls", "experiment_calls", "experiment", "chat_calls"}
    if not global_layer and trusted.intersection(raw_value):
        raise ConfigLoadError("Call limits and experiment allocation require global configuration.")
    values = {}
    for key in ("max_task_tokens", "max_cooldown_retries", "max_order_calls", "chat_calls"):
        value = raw_value.get(key, getattr(base, key))
        if type(value) is not int or not 0 <= value < 2**63:
            raise ConfigLoadError(f"'budget.{key}' must be a non-negative integer.")
        values[key] = value
    # Legacy monthly/experiment fields are still loaded for compatibility but ignored by tasks.
    chat = bool(values["chat_calls"] or base.chat_calls)
    for key in ("max_month_calls", "experiment_calls"):
        value = raw_value.get(key, getattr(base, key))
        if type(value) is not int or value < 0:
            if chat and key in raw_value:
                raise ConfigLoadError(f"'budget.{key}' must be a non-negative integer.")
            value = getattr(base, key) if type(value) is not int else value
        values[key] = value
    experiment = raw_value.get("experiment", base.experiment)
    if not isinstance(experiment, bool):
        if chat and "experiment" in raw_value:
            raise ConfigLoadError("'budget.experiment' must be boolean.")
        experiment = base.experiment
    budget = replace(base, experiment=experiment, **values)
    if chat:
        if budget.experiment_calls > budget.max_month_calls or (
            budget.experiment and not budget.experiment_calls
        ):
            raise ConfigLoadError("Invalid budget.experiment_calls allocation.")
        if budget.max_month_calls and (
            budget.chat_calls > budget.max_month_calls - budget.experiment_calls
        ):
            raise ConfigLoadError(
                "budget.chat_calls must fit in the calls that are not experiments."
            )
    return budget


def _parse_governance(
    base: GovernanceConfig,
    raw_value: Any,
    *,
    global_layer: bool,
) -> GovernanceConfig:
    if not global_layer:
        raise ConfigLoadError(
            "'governance' is trusted global configuration and cannot be defined in repo "
            "factory.yaml."
        )
    if not isinstance(raw_value, dict):
        raise ConfigLoadError("'governance' must be a mapping.")
    allowed = {"protected_repos", "protected_surfaces", "require_verified_repo_identity"}
    unknown = set(raw_value.keys()) - allowed
    if unknown:
        raise ConfigLoadError(
            f"Unknown keys in 'governance': {', '.join(sorted(unknown))}."
        )

    protected_repos = base.protected_repos
    if "protected_repos" in raw_value and raw_value["protected_repos"] is not None:
        raw_repos = raw_value["protected_repos"]
        if isinstance(raw_repos, (str, bytes)) or not isinstance(raw_repos, (list, tuple)):
            raise ConfigLoadError("'governance.protected_repos' must be a list of strings.")
        parsed_repos: list[str] = []
        for entry in raw_repos:
            if not isinstance(entry, str) or isinstance(entry, bool) or not entry.strip():
                raise ConfigLoadError(
                    "Entries in 'governance.protected_repos' must be non-empty strings."
                )
            parsed_repos.append(entry.strip())
        protected_repos = tuple(parsed_repos)

    protected_surfaces = base.protected_surfaces
    if "protected_surfaces" in raw_value and raw_value["protected_surfaces"] is not None:
        raw_surfaces = raw_value["protected_surfaces"]
        if isinstance(raw_surfaces, (str, bytes)) or not isinstance(
            raw_surfaces, (list, tuple)
        ):
            raise ConfigLoadError("'governance.protected_surfaces' must be a list of strings.")
        parsed_surfaces: list[str] = list(base.protected_surfaces)
        seen = set(parsed_surfaces)
        for entry in raw_surfaces:
            if not isinstance(entry, str) or isinstance(entry, bool) or not entry.strip():
                raise ConfigLoadError(
                    "Entries in 'governance.protected_surfaces' must be non-empty strings."
                )
            cleaned = entry.strip()
            if cleaned not in seen:
                seen.add(cleaned)
                parsed_surfaces.append(cleaned)
        protected_surfaces = tuple(parsed_surfaces)

    require_verified = base.require_verified_repo_identity
    if "require_verified_repo_identity" in raw_value:
        raw_req = raw_value["require_verified_repo_identity"]
        if not isinstance(raw_req, bool):
            raise ConfigLoadError(
                "'governance.require_verified_repo_identity' must be a boolean."
            )
        require_verified = raw_req

    return GovernanceConfig(
        protected_repos=protected_repos,
        protected_surfaces=protected_surfaces,
        require_verified_repo_identity=require_verified,
    )


_EARLY_FEEDBACK_KEYS = frozenset({"repo_path", "check", "binary"})


def _parse_early_feedback(raw: Any, repo_path: Path | None) -> PostEditCheck | None:
    if not isinstance(raw, dict):
        raise ConfigLoadError("'early_feedback' must be a mapping of alias -> settings.")
    selected: PostEditCheck | None = None
    target = repo_path.resolve() if repo_path is not None else None
    seen_paths: dict[Path, str] = {}
    for raw_alias, entry in raw.items():
        if not isinstance(raw_alias, str) or not raw_alias.strip():
            raise ConfigLoadError("'early_feedback' aliases must be non-empty strings.")
        alias = raw_alias.strip()
        if not isinstance(entry, dict):
            raise ConfigLoadError(f"'early_feedback.{alias}' must be a mapping.")
        unknown = {key for key in entry if key not in _EARLY_FEEDBACK_KEYS}
        if unknown:
            names = ", ".join(sorted(str(key) for key in unknown))
            raise ConfigLoadError(f"Unknown keys in 'early_feedback.{alias}': {names}.")
        missing = _EARLY_FEEDBACK_KEYS - set(entry.keys())
        if missing:
            raise ConfigLoadError(
                f"Missing keys in 'early_feedback.{alias}': {', '.join(sorted(missing))}."
            )
        values: dict[str, str] = {}
        for field_name in _EARLY_FEEDBACK_KEYS:
            raw_value = entry[field_name]
            if isinstance(raw_value, bool) or not isinstance(raw_value, str):
                raise ConfigLoadError(
                    f"'early_feedback.{alias}.{field_name}' must be a non-empty string."
                )
            value = raw_value.strip()
            if not value:
                raise ConfigLoadError(
                    f"'early_feedback.{alias}.{field_name}' must be a non-empty string."
                )
            values[field_name] = value
        repo_candidate = Path(values["repo_path"])
        if not repo_candidate.is_absolute():
            raise ConfigLoadError(
                f"'early_feedback.{alias}.repo_path' must be an absolute path."
            )
        repo_resolved = repo_candidate.resolve()
        if repo_resolved in seen_paths:
            raise ConfigLoadError(
                f"Duplicate repo_path in 'early_feedback' between '{seen_paths[repo_resolved]}' "
                f"and '{alias}'."
            )
        seen_paths[repo_resolved] = alias
        if values["check"] != "ruff":
            raise ConfigLoadError(
                f"'early_feedback.{alias}.check' only supports 'ruff'."
            )
        binary_candidate = Path(values["binary"])
        if not binary_candidate.is_absolute():
            raise ConfigLoadError(
                f"'early_feedback.{alias}.binary' must be an absolute path."
            )
        if binary_candidate.resolve().is_relative_to(repo_resolved):
            raise ConfigLoadError(
                f"'early_feedback.{alias}.binary' must be outside the project."
            )
        if target is not None and repo_resolved == target:
            selected = PostEditCheck(check=values["check"], binary=values["binary"])
    return selected


def _apply_yaml_layer(
    config: FactoryConfig,
    data: dict[str, Any],
    *,
    yaml_dir: Path | None = None,
    defer_stages: bool = False,
    global_layer: bool = False,
    repo_path: Path | None = None,
) -> (
    tuple[FactoryConfig, tuple[PipelineStageConfig, ...] | None, list[dict[str, Any]]]
    | FactoryConfig
):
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

    workflow = config.workflow
    if "workflow" in data:
        raw_wf = data["workflow"]
        if isinstance(raw_wf, bool) or not isinstance(raw_wf, str) or not raw_wf.strip():
            raise ConfigLoadError("'workflow' must be a non-empty string.")
        try:
            workflow = validate_workflow_name(raw_wf)
        except WorkflowLoadError as exc:
            raise ConfigLoadError(str(exc)) from exc

    workflows_dir = config.workflows_dir
    if "workflows_dir" in data:
        raw_wf_dir = data["workflows_dir"]
        if raw_wf_dir is None:
            workflows_dir = None
        elif (
            isinstance(raw_wf_dir, bool)
            or not isinstance(raw_wf_dir, str)
            or not raw_wf_dir.strip()
        ):
            raise ConfigLoadError("'workflows_dir' must be a non-empty path string or null.")
        else:
            candidate_dir = Path(raw_wf_dir.strip())
            if not candidate_dir.is_absolute() and yaml_dir is not None:
                candidate_dir = yaml_dir / candidate_dir
            workflows_dir = candidate_dir

    commands = config.commands
    if isinstance(data.get("commands"), dict):
        raw_cmds = data["commands"]
        extra_checks = (
            _parse_extra_checks(raw_cmds["extra_checks"])
            if "extra_checks" in raw_cmds
            else commands.extra_checks
        )
        commands = VerificationCommands(
            worktree_setup_cmd=str(
                raw_cmds.get("worktree_setup_cmd", commands.worktree_setup_cmd)
            ),
            test_cmd=str(raw_cmds.get("test_cmd", commands.test_cmd)),
            lint_cmd=str(raw_cmds.get("lint_cmd", commands.lint_cmd)),
            e2e_cmd=str(raw_cmds.get("e2e_cmd", commands.e2e_cmd)),
            extra_checks=extra_checks,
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

    presets = dict(config.presets)
    if "presets" in data and data["presets"] is not None:
        presets = _parse_presets(presets, data["presets"])

    active_preset = config.active_preset
    if "active_preset" in data:
        raw_active = data["active_preset"]
        if raw_active is None:
            active_preset = None
        elif (
            isinstance(raw_active, bool)
            or not isinstance(raw_active, str)
            or not raw_active.strip()
        ):
            raise ConfigLoadError("'active_preset' must be a non-empty string or null.")
        else:
            active_preset = raw_active.strip()

    model_catalog = dict(config.model_catalog)
    if "model_catalog" in data and data["model_catalog"] is not None:
        model_catalog = _parse_model_catalog(model_catalog, data["model_catalog"])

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

    explicit_stages: tuple[PipelineStageConfig, ...] | None = None
    override_patches: list[dict[str, Any]] = []
    stages = config.stages
    if "stages" in data and data["stages"] is not None:
        raw_stages = data["stages"]
        if not isinstance(raw_stages, list):
            raise ConfigLoadError("'stages' must be a list.")
        explicit_stages = tuple(_parse_stage(item) for item in raw_stages)
        stages = explicit_stages

    if "stage_overrides" in data and data["stage_overrides"] is not None:
        if not isinstance(data["stage_overrides"], dict):
            raise ConfigLoadError("'stage_overrides' must be a mapping.")
        override_patches.append(data["stage_overrides"])
        if not defer_stages:
            stages = _apply_stage_overrides(stages, data["stage_overrides"])

    delivery = config.delivery
    if "delivery" in data and data["delivery"] is not None:
        delivery = _parse_delivery(delivery, data["delivery"])

    telegram = config.telegram
    if "telegram" in data and data["telegram"] is not None:
        telegram = _parse_telegram(telegram, data["telegram"])

    docker = config.docker
    if "docker" in data and data["docker"] is not None:
        docker = _parse_docker(docker, data["docker"], global_layer=global_layer)

    verify_docker = config.verify_docker
    if "verify_docker" in data and data["verify_docker"] is not None:
        verify_docker = _parse_verify_docker(verify_docker, data["verify_docker"])

    git_sync = config.git_sync
    if "git_sync" in data and data["git_sync"] is not None:
        git_sync = _parse_git_sync(git_sync, data["git_sync"])

    issues = config.issues
    if "issues" in data and data["issues"] is not None:
        issues = _parse_issues(issues, data["issues"])

    artifacts = config.artifacts
    if "artifacts" in data and data["artifacts"] is not None:
        artifacts = _parse_artifacts(artifacts, data["artifacts"], base_dir=yaml_dir)

    web = config.web
    if "web" in data and data["web"] is not None:
        web = _parse_web(web, data["web"], base_dir=yaml_dir)

    acceptance = (
        _parse_acceptance(config.acceptance, data["acceptance"])
        if "acceptance" in data
        else config.acceptance
    )
    operational_context = (
        _parse_operational_context(
            config.operational_context,
            data["operational_context"],
            yaml_dir=yaml_dir,
            global_layer=global_layer,
        )
        if "operational_context" in data and data["operational_context"] is not None
        else config.operational_context
    )
    budget = (
        _parse_budget(config.budget, data["budget"], global_layer=global_layer)
        if "budget" in data and data["budget"] is not None
        else config.budget
    )
    governance = config.governance
    if "governance" in data:
        if not global_layer:
            raise ConfigLoadError(
                "'governance' is trusted global configuration and cannot be defined in repo "
                "factory.yaml."
            )
        if data["governance"] is not None:
            governance = _parse_governance(
                config.governance,
                data["governance"],
                global_layer=global_layer,
            )
    post_edit_check = config.post_edit_check
    if "early_feedback" in data:
        if not global_layer:
            raise ConfigLoadError(
                "'early_feedback' is trusted global configuration and cannot be defined in repo "
                "factory.yaml."
            )
        post_edit_check = (
            _parse_early_feedback(data["early_feedback"], repo_path)
            if data["early_feedback"] is not None
            else None
        )
    updated_config = FactoryConfig(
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
        verify_docker=verify_docker,
        git_sync=git_sync,
        issues=issues,
        artifacts=artifacts,
        web=web,
        workflow=workflow,
        workflows_dir=workflows_dir,
        active_preset=active_preset,
        presets=presets,
        model_catalog=model_catalog,
        acceptance=acceptance,
        operational_context=operational_context,
        budget=budget,
        governance=governance,
        post_edit_check=post_edit_check,
    )
    if defer_stages:
        return updated_config, explicit_stages, override_patches
    return updated_config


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
        verify_docker=VerifyDockerConfig(),
        git_sync=GitSyncConfig(),
        issues=IssueTriggerConfig(),
        budget=BudgetConfig(),
    )

    explicit_stages: tuple[PipelineStageConfig, ...] | None = None
    pending_overrides: list[dict[str, Any]] = []
    explicit_roles: set[str] = set()

    if global_config_path is not None and global_config_path.is_file():
        global_data = _load_yaml_mapping(global_config_path)
        if isinstance(global_data.get("roles"), dict):
            explicit_roles.update(str(role_name) for role_name in global_data["roles"])
        layer_result = _apply_yaml_layer(
            config,
            global_data,
            yaml_dir=global_config_path.parent,
            global_layer=True,
            defer_stages=True,
            repo_path=repo_path,
        )
        assert isinstance(layer_result, tuple)
        config, layer_stages, layer_overrides = layer_result
        if layer_stages is not None:
            explicit_stages = layer_stages
            pending_overrides.clear()
        pending_overrides.extend(layer_overrides)

    arch_path = repo_path / "docs" / "brain" / "architecture.md"
    arch_cmds = parse_architecture_commands(arch_path)
    arch_extra_checks = parse_architecture_extra_checks(arch_path)
    if arch_cmds or arch_extra_checks:
        config = replace(
            config,
            commands=VerificationCommands(
                worktree_setup_cmd=config.commands.worktree_setup_cmd,
                test_cmd=arch_cmds.get("test_cmd", config.commands.test_cmd),
                lint_cmd=arch_cmds.get("lint_cmd", config.commands.lint_cmd),
                e2e_cmd=arch_cmds.get("e2e_cmd", config.commands.e2e_cmd),
                extra_checks=(
                    arch_extra_checks if arch_extra_checks else config.commands.extra_checks
                ),
            ),
        )

    repo_yaml = repo_path / "factory.yaml"
    if repo_yaml.is_file():
        repo_data = _load_yaml_mapping(repo_yaml)
        if isinstance(repo_data.get("roles"), dict):
            explicit_roles.update(str(role_name) for role_name in repo_data["roles"])
        layer_result = _apply_yaml_layer(
            config,
            repo_data,
            yaml_dir=repo_yaml.parent,
            defer_stages=True,
            repo_path=repo_path,
        )
        assert isinstance(layer_result, tuple)
        config, layer_stages, layer_overrides = layer_result
        if layer_stages is not None:
            explicit_stages = layer_stages
            pending_overrides.clear()
        pending_overrides.extend(layer_overrides)

    if explicit_roles:
        merged_roles = dict(config.roles)
        for odd_role, legacy_role in ROLE_LEGACY_FALLBACKS.items():
            if odd_role not in explicit_roles and legacy_role in merged_roles:
                merged_roles[odd_role] = merged_roles[legacy_role]
        config = replace(config, roles=merged_roles)

    if config.active_preset is not None and config.active_preset not in config.presets:
        raise ConfigLoadError(
            f"'active_preset' references unknown preset '{config.active_preset}'."
        )

    global_workflows_dir = global_config_path.parent / "workflows" if global_config_path else None
    try:
        workflow_profile = FileWorkflowLoader().load(
            config.workflow,
            repo_path=repo_path,
            workflows_dir=config.workflows_dir,
            global_workflows_dir=global_workflows_dir,
        )
    except WorkflowLoadError as exc:
        raise ConfigLoadError(str(exc)) from exc

    resolved_stages = explicit_stages if explicit_stages is not None else workflow_profile.stages
    for patch in pending_overrides:
        resolved_stages = _apply_stage_overrides(resolved_stages, patch)

    validated_stages = validate_pipeline_stages(resolved_stages)
    resolved_artifacts = config.artifacts
    if resolved_artifacts.root_dir is None:
        resolved_artifacts = replace(
            resolved_artifacts,
            root_dir=(config.db_path.parent / "artifacts").resolve(),
        )
    resolved_web = config.web
    web_repos = resolved_web.repos if resolved_web.repos else dict(config.telegram.repos)
    web_events_path = (
        resolved_web.events_path
        if resolved_web.events_path is not None
        else (config.db_path.parent / "events.jsonl").resolve()
    )
    web_live_logs_dir = (
        resolved_web.live_logs_dir
        if resolved_web.live_logs_dir is not None
        else (config.db_path.parent / "live_logs").resolve()
    )
    resolved_web = replace(
        resolved_web,
        repos=web_repos,
        events_path=web_events_path,
        live_logs_dir=web_live_logs_dir,
    )
    return replace(
        config,
        stages=validated_stages,
        artifacts=resolved_artifacts,
        web=resolved_web,
    )


class CascadeConfigLoader:
    """ConfigLoaderPort implementation backed by load_factory_config."""

    def load(
        self,
        repo_path: Path,
        global_config_path: Path | None = None,
    ) -> FactoryConfig:
        """Resolve effective FactoryConfig for a repository."""
        return load_factory_config(repo_path=repo_path, global_config_path=global_config_path)
