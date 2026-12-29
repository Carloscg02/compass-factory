"""Offline view of configured command stages. Never run or display shell input."""

from pathlib import Path
from typing import TypedDict

from compass_factory.adapters.config_loader import (
    parse_architecture_commands,
    parse_architecture_extra_checks,
)
from compass_factory.adapters.subprocess_checker import resolve_command_entries
from compass_factory.core.models import FactoryConfig, StageKind, VerificationCommands

_CONTROLS = ("test_cmd", "lint_cmd", "extra_checks", "e2e_cmd")


class StagePreview(TypedDict):
    stage: str
    checks: list[str]


class CheckPreview(TypedDict):
    executed: bool
    stages: list[StagePreview]
    inactive: list[str]
    replaced: list[str]
    undeclared: list[str]
    unused: list[str]


def preview_checks(repo: Path, cfg: FactoryConfig) -> CheckPreview:
    arch = repo / "docs" / "brain" / "architecture.md"
    declared = parse_architecture_commands(arch)
    extras = parse_architecture_extra_checks(arch)
    original = VerificationCommands(**declared, extra_checks=extras)
    keys = [*declared, *(["extra_checks"] if extras else [])]
    scheduled: set[str] = set()
    effective = {key: resolve_command_entries([key], cfg.commands) for key in _CONTROLS}
    stages: list[StagePreview] = []
    for stage in cfg.stages:
        if not stage.enabled or stage.kind != StageKind.COMMAND:
            continue
        labels = []
        for raw in stage.commands:
            key = raw.strip()
            label = key if key in _CONTROLS else "literal"
            if key.lower() == "compass check":
                label = "compass check (conditional)" if stage.require_compass_brain else key
            for command in resolve_command_entries([key], cfg.commands):
                scheduled.add(command)
                labels.append(label)
        stages.append({"stage": stage.id, "checks": labels})
    return {
        "executed": False,
        "undeclared": [k for k in ("test_cmd", "lint_cmd", "e2e_cmd") if k not in declared],
        "replaced": [
            key for key in keys if resolve_command_entries([key], original) != effective[key]
        ],
        "unused": [key for key, commands in effective.items() if set(commands) - scheduled],
        "stages": stages,
        "inactive": [key for key, commands in effective.items() if not commands],
    }
