"""Filesystem-backed loader for declarative YAML workflow profiles."""

from __future__ import annotations

import re
from dataclasses import replace
from importlib import resources
from pathlib import Path
from typing import Any

import yaml

from compass_factory.core.fsm import InvalidPipelineConfigError, validate_pipeline_stages
from compass_factory.core.models import PipelineStageConfig, StageKind, WorkflowProfile
from compass_factory.ports.workflow_loader import WorkflowLoadError

_SAFE_WORKFLOW_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_LEGACY_WORKFLOW_ALIASES: frozenset[str] = frozenset({"compass-odd", "odd-no-rdd"})


def validate_workflow_name(name: str) -> str:
    """Validate that a workflow profile name is a safe path-free identifier."""
    stripped = name.strip()
    if (
        not stripped
        or ".." in stripped
        or "/" in stripped
        or "\\" in stripped
        or not _SAFE_WORKFLOW_NAME_RE.match(stripped)
    ):
        raise WorkflowLoadError(
            f"Invalid workflow name '{name}'. Use alphanumeric, '.', '_', or '-' characters."
        )
    return stripped


def parse_odd_stage_options(
    stage_id: str, item: dict[str, Any], error_cls: type[Exception]
) -> dict[str, Any]:
    """Parse only fields supplied, so a partial override preserves the other options."""
    options = {}
    if "require_compass_brain" in item:
        if not isinstance(item["require_compass_brain"], bool):
            raise error_cls(f"Stage '{stage_id}' require_compass_brain must be a boolean.")
        options["require_compass_brain"] = item["require_compass_brain"]
    if "refuter_role" in item:
        role = item["refuter_role"]
        if role is not None and (not isinstance(role, str) or not role.strip()):
            raise error_cls(f"Stage '{stage_id}' refuter_role must be a non-empty string or null.")
        options["refuter_role"] = role.strip() if role is not None else None
    return options


def parse_stage_mapping(
    item: Any,
    *,
    error_cls: type[Exception] = WorkflowLoadError,
) -> PipelineStageConfig:
    """Parse a YAML stage mapping into PipelineStageConfig."""
    if not isinstance(item, dict):
        raise error_cls("Each stage entry must be a mapping.")
    stage_id = item.get("id")
    raw_kind = item.get("kind")
    if not isinstance(stage_id, str) or not stage_id.strip():
        raise error_cls("Stage entry must define a string 'id'.")
    try:
        kind = StageKind(str(raw_kind))
    except ValueError as exc:
        raise error_cls(f"Invalid stage kind '{raw_kind}' for stage '{stage_id}'.") from exc

    skills = tuple(str(s) for s in item.get("skills", ()) or ())
    commands = tuple(str(c) for c in item.get("commands", ()) or ())

    raw_prompt = item.get("prompt_instructions")
    prompt_instructions = (
        str(raw_prompt) if raw_prompt is not None and str(raw_prompt).strip() else None
    )

    raw_audit = item.get("audit_verdict")
    if raw_audit is None:
        audit_verdict: bool | None = None
    elif isinstance(raw_audit, bool):
        audit_verdict = raw_audit
    else:
        raise error_cls(f"Stage '{stage_id}' audit_verdict must be a boolean or null.")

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
        prompt_instructions=prompt_instructions,
        decision_gate=bool(item.get("decision_gate", False)),
        inject_context_brief=bool(item.get("inject_context_brief", False)),
        audit_verdict=audit_verdict,
        risk_tiered_review=bool(item.get("risk_tiered_review", False)),
        handoff_output=bool(item.get("handoff_output", False)),
        **parse_odd_stage_options(stage_id, item, error_cls),
    )


def _builtin_workflows_dir() -> Path:
    """Resolve the packaged workflows directory inside compass_factory."""
    package_dir = Path(__file__).resolve().parent.parent / "workflows"
    if package_dir.is_dir():
        return package_dir
    return Path(str(resources.files("compass_factory").joinpath("workflows")))


def _parse_workflow_yaml(
    yaml_path: Path, expected_name: str | None, source: str
) -> WorkflowProfile:
    """Parse and validate a workflow YAML file into a WorkflowProfile."""
    try:
        raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise WorkflowLoadError(f"Invalid workflow YAML in {yaml_path}: {exc}") from exc

    if not isinstance(raw, dict):
        raise WorkflowLoadError(f"Workflow file {yaml_path} must contain a YAML mapping.")

    raw_name = raw.get("name", yaml_path.stem)
    if not isinstance(raw_name, str) or not raw_name.strip():
        raise WorkflowLoadError(f"Workflow file {yaml_path} must define a non-empty 'name'.")
    name = validate_workflow_name(raw_name)
    if expected_name is not None and name != expected_name:
        raise WorkflowLoadError(
            f"Workflow file {yaml_path} declares name '{name}' instead of '{expected_name}'."
        )

    description = str(raw.get("description", "") or "").strip()
    raw_stages = raw.get("stages")
    if not isinstance(raw_stages, list) or not raw_stages:
        raise WorkflowLoadError(
            f"Workflow '{name}' in {yaml_path} must define a non-empty 'stages' list."
        )

    parsed_stages = tuple(
        parse_stage_mapping(item, error_cls=WorkflowLoadError) for item in raw_stages
    )
    try:
        validated_stages = validate_pipeline_stages(parsed_stages)
    except InvalidPipelineConfigError as exc:
        raise WorkflowLoadError(
            f"Invalid stages in workflow '{name}' ({yaml_path}): {exc}"
        ) from exc

    return WorkflowProfile(
        name=name,
        description=description,
        stages=validated_stages,
        source=source,
    )


def _candidate_workflow_dirs(
    *,
    repo_path: Path | None = None,
    workflows_dir: Path | None = None,
    global_workflows_dir: Path | None = None,
) -> list[tuple[str, Path]]:
    """Return candidate workflow directories ordered from highest to lowest precedence."""
    candidates: list[tuple[str, Path]] = []
    if repo_path is not None:
        candidates.append(("repo", repo_path / "workflows"))
    if workflows_dir is not None:
        candidates.append(("workflows_dir", workflows_dir))
    if global_workflows_dir is not None:
        candidates.append(("global", global_workflows_dir))
    candidates.append(("builtin", _builtin_workflows_dir()))
    return candidates


class FileWorkflowLoader:
    """WorkflowLoaderPort implementation loading YAML profiles from disk and package data."""

    def load(
        self,
        name: str,
        *,
        repo_path: Path | None = None,
        workflows_dir: Path | None = None,
        global_workflows_dir: Path | None = None,
    ) -> WorkflowProfile:
        """Load a workflow profile following repo > workflows_dir > global > builtin."""
        normalized = validate_workflow_name(name)
        for source, directory in _candidate_workflow_dirs(
            repo_path=repo_path,
            workflows_dir=workflows_dir,
            global_workflows_dir=global_workflows_dir,
        ):
            candidate = directory / f"{normalized}.yaml"
            if candidate.is_file():
                return _parse_workflow_yaml(candidate, expected_name=normalized, source=source)
        if normalized in _LEGACY_WORKFLOW_ALIASES:
            # An unrelated repo override of odd.yaml must not replace a historical pipeline.
            odd_profile = self.load("odd")
            if normalized == "odd-no-rdd":
                stages = tuple(
                    replace(stage, enabled=False) if stage.id == "review" else stage
                    for stage in odd_profile.stages
                )
                return replace(
                    odd_profile,
                    name="odd-no-rdd",
                    source="builtin:alias",
                    stages=stages,
                )
            return replace(odd_profile, name="compass-odd", source="builtin:alias")
        raise WorkflowLoadError(f"Workflow profile '{normalized}' not found.")

    def list_workflows(
        self,
        *,
        repo_path: Path | None = None,
        workflows_dir: Path | None = None,
        global_workflows_dir: Path | None = None,
    ) -> tuple[WorkflowProfile, ...]:
        """List all discoverable workflows deduplicated by effective precedence."""
        by_name: dict[str, WorkflowProfile] = {}
        for source, directory in _candidate_workflow_dirs(
            repo_path=repo_path,
            workflows_dir=workflows_dir,
            global_workflows_dir=global_workflows_dir,
        ):
            if not directory.is_dir():
                continue
            for yaml_file in sorted(directory.glob("*.yaml")):
                stem_name = validate_workflow_name(yaml_file.stem)
                if stem_name in by_name:
                    continue
                profile = _parse_workflow_yaml(yaml_file, expected_name=stem_name, source=source)
                by_name[profile.name] = profile

        priority = {"sdd": 0, "odd": 1}
        ordered = sorted(by_name.values(), key=lambda p: (priority.get(p.name, 2), p.name))
        return tuple(ordered)


def load_workflow_profile(
    name: str,
    *,
    repo_path: Path | None = None,
    workflows_dir: Path | None = None,
    global_workflows_dir: Path | None = None,
) -> WorkflowProfile:
    """Convenience function delegating to FileWorkflowLoader.load."""
    return FileWorkflowLoader().load(
        name,
        repo_path=repo_path,
        workflows_dir=workflows_dir,
        global_workflows_dir=global_workflows_dir,
    )


def list_workflow_profiles(
    *,
    repo_path: Path | None = None,
    workflows_dir: Path | None = None,
    global_workflows_dir: Path | None = None,
) -> tuple[WorkflowProfile, ...]:
    """Convenience function delegating to FileWorkflowLoader.list_workflows."""
    return FileWorkflowLoader().list_workflows(
        repo_path=repo_path,
        workflows_dir=workflows_dir,
        global_workflows_dir=global_workflows_dir,
    )
