"""Pure domain workflow predicates, override parsing, and effective task config resolution."""

from __future__ import annotations

import json
from collections.abc import Collection, Mapping, Sequence
from dataclasses import replace
from pathlib import Path

from compass_factory.core.fsm import (
    InvalidPipelineConfigError,
    validate_pipeline_stages,
)
from compass_factory.core.models import (
    FactoryConfig,
    PipelineStageConfig,
    RoleRoutingConfig,
    StageKind,
)
from compass_factory.ports.workflow_loader import WorkflowLoaderPort, WorkflowLoadError

RUNTIME_SCOPE_GLOBAL = "global"
RUNTIME_KEY_ACTIVE_PRESET = "active_preset"
RUNTIME_KEY_ROLE_OVERRIDES = "role_overrides"
RUNTIME_KEY_MAX_ORDER_CALLS = "max_order_calls"

AUDIT_ROLES: frozenset[str] = frozenset({"auditor", "reviewer"})
BUILD_ROLES: frozenset[str] = frozenset({"builder", "worker"})
ROLE_LEGACY_FALLBACKS: Mapping[str, str] = {
    "explorer": "spec_writer",
    "worker": "builder",
    "reviewer": "auditor",
    "consolidator": "spec_writer",
    "refuter": "auditor",
}


def apply_role_legacy_fallbacks(
    roles: Mapping[str, RoleRoutingConfig],
) -> dict[str, RoleRoutingConfig]:
    """Fill missing ODD role mappings from legacy SDD role names when available."""
    resolved = dict(roles)
    for odd_role, legacy_role in ROLE_LEGACY_FALLBACKS.items():
        if odd_role not in resolved and legacy_role in resolved:
            resolved[odd_role] = resolved[legacy_role]
    return resolved


def is_decision_gate_stage(stage: PipelineStageConfig) -> bool:
    """Return True if a stage acts as a semantic/ADR human decision gate."""
    return stage.decision_gate or (stage.id == "spec" and not stage.read_only)


def expects_audit_verdict(stage: PipelineStageConfig) -> bool:
    """Return True if an agent stage output must be parsed for VERDICT: APPROVED/..."""
    if stage.audit_verdict is not None:
        return stage.audit_verdict
    if is_decision_gate_stage(stage) and stage.id != "code_audit":
        return False
    return stage.read_only


def should_inject_context_brief(stage: PipelineStageConfig) -> bool:
    """Return True if the pre-spec discovery context brief should be injected."""
    return stage.inject_context_brief or stage.id in {"spec", "build"}


def resolve_feedback_target_stage(
    stages: Sequence[PipelineStageConfig],
    current_stage_id: str,
    explicit_target: str | None = None,
) -> str:
    """Resolve which enabled stage should re-run after human feedback."""
    validated = validate_pipeline_stages(stages)
    by_id = {stage.id: stage for stage in validated}
    enabled_ids = {stage.id for stage in validated if stage.enabled}

    if explicit_target is not None:
        if explicit_target not in enabled_ids:
            raise InvalidPipelineConfigError(
                f"Target stage '{explicit_target}' does not exist or is disabled."
            )
        return explicit_target

    current_stage = by_id.get(current_stage_id)
    if current_stage is not None and is_decision_gate_stage(current_stage):
        return current_stage_id

    for stage in validated:
        if (
            stage.enabled
            and stage.kind == StageKind.AGENT
            and not stage.read_only
            and not is_decision_gate_stage(stage)
        ):
            return stage.id

    if "build" in enabled_ids:
        return "build"
    return current_stage_id


def parse_role_override_spec(raw: str) -> tuple[str, RoleRoutingConfig]:
    """Parse a 'role=runner:model' specification (preserving colons in model IDs)."""
    text = raw.strip()
    if "=" not in text:
        raise ValueError(
            f"Invalid role override '{raw}'. Expected format: role=runner:model."
        )
    role_part, target_part = text.split("=", 1)
    role = role_part.strip()
    if not role or any(ch.isspace() for ch in role):
        raise ValueError(f"Invalid role name in override '{raw}'.")

    target = target_part.strip()
    if ":" not in target:
        raise ValueError(
            f"Invalid runner:model target in override '{raw}'. Expected format: role=runner:model."
        )
    runner_part, model_part = target.split(":", 1)
    runner = runner_part.strip()
    model = model_part.strip()
    if not runner or any(ch.isspace() for ch in runner):
        raise ValueError(f"Invalid runner name in override '{raw}'.")
    if not model:
        raise ValueError(f"Model name must not be empty in override '{raw}'.")

    return role, RoleRoutingConfig(runner=runner, model=model)


def serialize_role_overrides(overrides: Mapping[str, RoleRoutingConfig]) -> str | None:
    """Serialize role routing overrides to canonical JSON or None when empty."""
    if not overrides:
        return None
    payload = {
        str(role): {"runner": cfg.runner, "model": cfg.model}
        for role, cfg in sorted(overrides.items())
    }
    return json.dumps(payload, sort_keys=True)


def deserialize_role_overrides(raw_json: str | None) -> dict[str, RoleRoutingConfig]:
    """Deserialize role routing overrides from JSON."""
    if raw_json is None or not raw_json.strip():
        return {}
    try:
        parsed = json.loads(raw_json)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid role_overrides JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ValueError("role_overrides JSON must be an object mapping role -> {runner, model}.")

    result: dict[str, RoleRoutingConfig] = {}
    for role, entry in parsed.items():
        if not isinstance(role, str) or not role.strip():
            raise ValueError("Role name in role_overrides JSON must be a non-empty string.")
        if not isinstance(entry, dict):
            raise ValueError(f"role_overrides['{role}'] must be an object.")
        runner = entry.get("runner")
        model = entry.get("model")
        if not isinstance(runner, str) or not runner.strip():
            raise ValueError(f"role_overrides['{role}'].runner must be a non-empty string.")
        if not isinstance(model, str) or not model.strip():
            raise ValueError(f"role_overrides['{role}'].model must be a non-empty string.")
        result[role.strip()] = RoleRoutingConfig(runner=runner.strip(), model=model.strip())
    return result


def _decode_runtime_preset(raw_value: str | None) -> str | None:
    """Decode an active_preset runtime setting stored as JSON."""
    if raw_value is None or not raw_value.strip():
        return None
    try:
        decoded = json.loads(raw_value)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid active_preset JSON in runtime_settings: {exc}") from exc
    if decoded is None:
        return None
    if not isinstance(decoded, str) or not decoded.strip():
        raise ValueError("active_preset in runtime_settings must be a non-empty string or null.")
    return decoded.strip()


def _validate_runners_available(
    roles: Mapping[str, RoleRoutingConfig],
    registered_runners: Collection[str] | None,
    *,
    context: str,
) -> None:
    """Validate that configured runners in overrides/presets are registered."""
    if registered_runners is None:
        return
    registered = set(registered_runners)
    for role_name, routing in roles.items():
        if routing.runner not in registered:
            raise ValueError(
                f"Unknown runner '{routing.runner}' for role '{role_name}' ({context})."
            )


def _merge_roles_and_sources(
    base_config: FactoryConfig,
    *,
    repo_path: Path | None = None,
    runtime_settings: Mapping[tuple[str, str], str] | None = None,
    model_preset: str | None = None,
    role_overrides: Mapping[str, RoleRoutingConfig] | str | None = None,
    registered_runners: Collection[str] | None = None,
) -> tuple[str | None, dict[str, RoleRoutingConfig], dict[str, str]]:
    """Compute effective preset, role routing dict, and per-role source labels."""
    settings = runtime_settings or {}
    repo_scope = str(repo_path.resolve()) if repo_path is not None else None

    effective_roles: dict[str, RoleRoutingConfig] = {}
    sources: dict[str, str] = {}

    def _apply_layer(roles: Mapping[str, RoleRoutingConfig], label: str) -> None:
        # Legacy overrides can still be persisted in runtime settings and queued tasks.
        # An explicit ODD route wins over its legacy equivalent in the same layer.
        for role, routing in apply_role_legacy_fallbacks(roles).items():
            effective_roles[role] = routing
            sources[role] = label

    _apply_layer(base_config.roles, "base")
    runtime_preset = base_config.active_preset
    if (RUNTIME_SCOPE_GLOBAL, RUNTIME_KEY_ACTIVE_PRESET) in settings:
        global_preset = _decode_runtime_preset(
            settings[(RUNTIME_SCOPE_GLOBAL, RUNTIME_KEY_ACTIVE_PRESET)]
        )
        if global_preset is not None:
            runtime_preset = global_preset
    if repo_scope is not None and (repo_scope, RUNTIME_KEY_ACTIVE_PRESET) in settings:
        repo_preset = _decode_runtime_preset(settings[(repo_scope, RUNTIME_KEY_ACTIVE_PRESET)])
        if repo_preset is not None:
            runtime_preset = repo_preset

    if runtime_preset is not None:
        if runtime_preset not in base_config.presets:
            raise ValueError(f"Unknown model preset '{runtime_preset}'.")
        preset_roles = base_config.presets[runtime_preset].roles
        _validate_runners_available(
            preset_roles, registered_runners, context=f"preset '{runtime_preset}'"
        )
        _apply_layer(preset_roles, f"preset:{runtime_preset}")

    global_rt_overrides = deserialize_role_overrides(
        settings.get((RUNTIME_SCOPE_GLOBAL, RUNTIME_KEY_ROLE_OVERRIDES))
    )
    _validate_runners_available(
        global_rt_overrides, registered_runners, context="runtime_settings:global"
    )
    _apply_layer(global_rt_overrides, "runtime:global")

    if repo_scope is not None:
        repo_rt_overrides = deserialize_role_overrides(
            settings.get((repo_scope, RUNTIME_KEY_ROLE_OVERRIDES))
        )
        _validate_runners_available(
            repo_rt_overrides, registered_runners, context=f"runtime_settings:{repo_scope}"
        )
        _apply_layer(repo_rt_overrides, "runtime:repo")

    effective_preset = runtime_preset
    if model_preset is not None:
        normalized_preset = model_preset.strip()
        if not normalized_preset:
            raise ValueError("model_preset must not be empty.")
        if normalized_preset not in base_config.presets:
            raise ValueError(f"Unknown model preset '{normalized_preset}'.")
        preset_roles = base_config.presets[normalized_preset].roles
        _validate_runners_available(
            preset_roles, registered_runners, context=f"task preset '{normalized_preset}'"
        )
        _apply_layer(preset_roles, f"task_preset:{normalized_preset}")
        effective_preset = normalized_preset

    if isinstance(role_overrides, str):
        parsed_task_overrides = deserialize_role_overrides(role_overrides)
    elif role_overrides is not None:
        parsed_task_overrides = dict(role_overrides)
    else:
        parsed_task_overrides = {}

    _validate_runners_available(
        parsed_task_overrides, registered_runners, context="task role_overrides"
    )
    _apply_layer(parsed_task_overrides, "task_override")

    return effective_preset, effective_roles, sources


def describe_effective_roles(
    base_config: FactoryConfig,
    *,
    repo_path: Path | None = None,
    runtime_settings: Mapping[tuple[str, str], str] | None = None,
    model_preset: str | None = None,
    role_overrides: Mapping[str, RoleRoutingConfig] | str | None = None,
) -> tuple[str | None, dict[str, RoleRoutingConfig], dict[str, str]]:
    """Return (effective_preset, effective_roles, role_source_labels) for display."""
    return _merge_roles_and_sources(
        base_config,
        repo_path=repo_path,
        runtime_settings=runtime_settings,
        model_preset=model_preset,
        role_overrides=role_overrides,
    )


def resolve_effective_task_config(
    base_config: FactoryConfig,
    *,
    repo_path: Path | None = None,
    runtime_settings: Mapping[tuple[str, str], str] | None = None,
    workflow_name: str | None = None,
    model_preset: str | None = None,
    role_overrides: Mapping[str, RoleRoutingConfig] | str | None = None,
    workflow_loader: WorkflowLoaderPort | None = None,
    global_workflows_dir: Path | None = None,
    registered_runners: Collection[str] | None = None,
) -> FactoryConfig:
    """Resolve effective FactoryConfig applying workflow, presets, and runtime/task overrides.

    Precedence for roles:
      factory.yaml base < active_preset (factory.yaml < runtime global < runtime repo)
      < runtime role_overrides (global < repo) < task.model_preset < task.role_overrides_json
    """
    effective_preset, effective_roles, _sources = _merge_roles_and_sources(
        base_config,
        repo_path=repo_path,
        runtime_settings=runtime_settings,
        model_preset=model_preset,
        role_overrides=role_overrides,
        registered_runners=registered_runners,
    )

    requested_workflow = (
        workflow_name.strip() if workflow_name is not None else base_config.workflow
    )
    if not requested_workflow:
        raise WorkflowLoadError("Workflow name must not be empty.")

    effective_stages = base_config.stages
    if requested_workflow != base_config.workflow or not effective_stages:
        if workflow_loader is None:
            raise WorkflowLoadError(
                f"Cannot switch to workflow '{requested_workflow}' without a WorkflowLoaderPort."
            )
        profile = workflow_loader.load(
            requested_workflow,
            repo_path=repo_path,
            workflows_dir=base_config.workflows_dir,
            global_workflows_dir=global_workflows_dir,
        )
        effective_stages = validate_pipeline_stages(profile.stages)

    budget = base_config.budget
    raw_calls = (runtime_settings or {}).get(
        (RUNTIME_SCOPE_GLOBAL, RUNTIME_KEY_MAX_ORDER_CALLS)
    )
    if raw_calls is not None:
        try:
            limit = json.loads(raw_calls)
        except (TypeError, ValueError) as exc:
            raise ValueError("Invalid max_order_calls runtime setting.") from exc
        if type(limit) is not int or limit < 1:
            raise ValueError("max_order_calls runtime setting must be a positive integer.")
        budget = replace(budget, max_order_calls=limit)

    return replace(
        base_config,
        workflow=requested_workflow,
        active_preset=effective_preset,
        roles=effective_roles,
        stages=effective_stages,
        budget=budget,
    )
