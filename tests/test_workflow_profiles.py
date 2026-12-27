from __future__ import annotations

from pathlib import Path

import pytest

from compass_factory.adapters.config_loader import ConfigLoadError, load_factory_config
from compass_factory.adapters.workflow_loader import (
    FileWorkflowLoader,
    list_workflow_profiles,
    load_workflow_profile,
)
from compass_factory.core.models import (
    FactoryConfig,
    ModelPresetConfig,
    RoleRoutingConfig,
    StageKind,
    VerificationCommands,
)
from compass_factory.core.workflows import (
    deserialize_role_overrides,
    expects_audit_verdict,
    is_decision_gate_stage,
    parse_role_override_spec,
    resolve_effective_task_config,
    resolve_feedback_target_stage,
    serialize_role_overrides,
    should_inject_context_brief,
)
from compass_factory.ports.workflow_loader import WorkflowLoadError


def test_builtin_sdd_and_odd_profiles_load_cleanly() -> None:
    loader = FileWorkflowLoader()
    profiles = {p.name: p for p in loader.list_workflows()}

    assert {"sdd", "odd"}.issubset(profiles.keys())

    sdd = loader.load("sdd")
    assert sdd.name == "sdd"
    assert sdd.source == "builtin"
    assert [s.id for s in sdd.stages] == [
        "spec",
        "build",
        "check",
        "code_audit",
        "consolidate",
        "risk_gate",
    ]
    sdd_by_id = {s.id: s for s in sdd.stages}
    assert is_decision_gate_stage(sdd_by_id["spec"]) is True
    assert expects_audit_verdict(sdd_by_id["spec"]) is False
    assert should_inject_context_brief(sdd_by_id["spec"]) is True
    assert should_inject_context_brief(sdd_by_id["build"]) is True
    assert expects_audit_verdict(sdd_by_id["code_audit"]) is True
    assert sdd_by_id["spec"].prompt_instructions is not None

    odd = loader.load("odd")
    assert odd.name == "odd"
    assert odd.source == "builtin"
    assert [s.id for s in odd.stages] == [
        "explore",
        "implement",
        "verify",
        "review",
        "consolidate",
        "risk_gate",
    ]
    odd_by_id = {s.id: s for s in odd.stages}
    assert odd_by_id["explore"].read_only is True
    assert is_decision_gate_stage(odd_by_id["explore"]) is True
    assert expects_audit_verdict(odd_by_id["explore"]) is False
    assert should_inject_context_brief(odd_by_id["explore"]) is True
    assert odd_by_id["implement"].read_only is False
    assert should_inject_context_brief(odd_by_id["implement"]) is True
    assert odd_by_id["verify"].kind == StageKind.COMMAND
    assert odd_by_id["verify"].commands == (
        "test_cmd",
        "lint_cmd",
        "extra_checks",
        "e2e_cmd",
        "compass check",
    )
    assert odd_by_id["verify"].on_failure_goto == "implement"
    assert odd_by_id["review"].read_only is True
    assert expects_audit_verdict(odd_by_id["review"]) is True
    assert odd_by_id["review"].on_failure_goto == "implement"
    assert odd_by_id["review"].on_escalate_goto == "explore"
    assert odd_by_id["risk_gate"].kind == StageKind.GATE
    assert odd_by_id["risk_gate"].read_only is True


def test_workflow_loader_precedence_repo_over_dir_over_global_over_builtin(
    tmp_path: Path,
) -> None:
    global_wf = tmp_path / "global_workflows"
    custom_dir = tmp_path / "custom_workflows"
    repo = tmp_path / "repo"
    repo_wf = repo / "workflows"
    for d in (global_wf, custom_dir, repo_wf):
        d.mkdir(parents=True)

    (global_wf / "odd.yaml").write_text(
        """
name: odd
description: global override
stages:
  - id: g_stage
    kind: agent
    role: builder
""",
        encoding="utf-8",
    )
    (custom_dir / "odd.yaml").write_text(
        """
name: odd
description: dir override
stages:
  - id: dir_stage
    kind: agent
    role: builder
""",
        encoding="utf-8",
    )
    (repo_wf / "odd.yaml").write_text(
        """
name: odd
description: repo override
stages:
  - id: repo_stage
    kind: agent
    role: builder
""",
        encoding="utf-8",
    )
    (custom_dir / "custom_only.yaml").write_text(
        """
name: custom_only
description: custom workflow
stages:
  - id: analyze
    kind: agent
    role: spec_writer
    read_only: true
    decision_gate: true
    audit_verdict: false
  - id: patch
    kind: agent
    role: builder
""",
        encoding="utf-8",
    )

    repo_won = load_workflow_profile(
        "odd",
        repo_path=repo,
        workflows_dir=custom_dir,
        global_workflows_dir=global_wf,
    )
    assert repo_won.source == "repo"
    assert [s.id for s in repo_won.stages] == ["repo_stage"]

    # A custom odd.yaml did not replace either historical built-in profile.
    for alias in ("compass-odd", "odd-no-rdd"):
        legacy = load_workflow_profile(alias, repo_path=repo)
        assert legacy.source == "builtin:alias"
        assert legacy.stages[0].id == "explore"
        review = next(s for s in legacy.stages if s.id == "review")
        assert review.enabled == (alias == "compass-odd")

    dir_won = load_workflow_profile(
        "odd",
        repo_path=tmp_path / "other_repo",
        workflows_dir=custom_dir,
        global_workflows_dir=global_wf,
    )
    assert dir_won.source == "workflows_dir"
    assert [s.id for s in dir_won.stages] == ["dir_stage"]

    global_won = load_workflow_profile(
        "odd",
        repo_path=tmp_path / "other_repo",
        global_workflows_dir=global_wf,
    )
    assert global_won.source == "global"
    assert [s.id for s in global_won.stages] == ["g_stage"]

    listed = {p.name: p for p in list_workflow_profiles(repo_path=repo, workflows_dir=custom_dir)}
    assert "custom_only" in listed
    assert listed["custom_only"].source == "workflows_dir"


def test_workflow_loader_rejects_missing_and_invalid_names(tmp_path: Path) -> None:
    loader = FileWorkflowLoader()
    with pytest.raises(WorkflowLoadError):
        loader.load("does_not_exist", repo_path=tmp_path)
    with pytest.raises(WorkflowLoadError):
        loader.load("../etc/passwd", repo_path=tmp_path)
    with pytest.raises(WorkflowLoadError):
        loader.load("", repo_path=tmp_path)


def test_config_loader_odd_workflow_stage_overrides_and_presets(tmp_path: Path) -> None:
    global_cfg = tmp_path / "global.yaml"
    global_cfg.write_text(
        """
presets:
  cheap:
    description: Free / low cost
    roles:
      spec_writer:
        runner: opencode
        model: opencode/deepseek:free
      builder:
        runner: opencode
        model: opencode/qwen:free
active_preset: cheap
model_catalog:
  agy:
    - gemini-2.5-pro
  opencode:
    - opencode/deepseek:free
    - opencode/qwen:free
""",
        encoding="utf-8",
    )

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "factory.yaml").write_text(
        """
workflow: odd
presets:
  frontier:
    description: Highest accuracy
    roles:
      builder:
        runner: agy
        model: claude-opus-4
active_preset: frontier
stage_overrides:
  implement:
    max_retries: 5
  verify:
    enabled: false
""",
        encoding="utf-8",
    )

    cfg = load_factory_config(repo, global_config_path=global_cfg)
    assert cfg.workflow == "odd"
    assert cfg.active_preset == "frontier"
    assert set(cfg.presets.keys()) == {"cheap", "frontier"}
    assert cfg.model_catalog["opencode"] == ("opencode/deepseek:free", "opencode/qwen:free")
    assert [s.id for s in cfg.stages] == [
        "explore",
        "implement",
        "verify",
        "review",
        "consolidate",
        "risk_gate",
    ]
    by_id = {s.id: s for s in cfg.stages}
    assert by_id["implement"].max_retries == 5
    assert by_id["verify"].enabled is False


def test_config_loader_validation_errors_for_workflows_presets_and_catalog(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()

    (repo / "factory.yaml").write_text("workflow: unknown_wf\n", encoding="utf-8")
    with pytest.raises(ConfigLoadError):
        load_factory_config(repo)

    (repo / "factory.yaml").write_text("active_preset: missing\n", encoding="utf-8")
    with pytest.raises(ConfigLoadError):
        load_factory_config(repo)

    (repo / "factory.yaml").write_text(
        """
presets:
  broken:
    roles:
      builder:
        model: gpt-5
""",
        encoding="utf-8",
    )
    with pytest.raises(ConfigLoadError):
        load_factory_config(repo)

    (repo / "factory.yaml").write_text(
        """
model_catalog:
  agy: "not-a-list"
""",
        encoding="utf-8",
    )
    with pytest.raises(ConfigLoadError):
        load_factory_config(repo)

    (repo / "factory.yaml").write_text(
        """
model_catalog:
  agy: []
""",
        encoding="utf-8",
    )
    with pytest.raises(ConfigLoadError):
        load_factory_config(repo)


def test_core_workflows_helpers_predicates_and_precedence(tmp_path: Path) -> None:
    role, routing = parse_role_override_spec("builder=opencode:opencode/deepseek:free")
    assert role == "builder"
    assert routing == RoleRoutingConfig(runner="opencode", model="opencode/deepseek:free")

    with pytest.raises(ValueError):
        parse_role_override_spec("badformat")
    with pytest.raises(ValueError):
        parse_role_override_spec("builder=opencode:")

    serialized = serialize_role_overrides({"builder": routing})
    assert serialized is not None
    assert deserialize_role_overrides(serialized) == {"builder": routing}
    assert deserialize_role_overrides(None) == {}

    odd_stages = FileWorkflowLoader().load("odd").stages
    assert resolve_feedback_target_stage(odd_stages, "explore") == "explore"
    assert resolve_feedback_target_stage(odd_stages, "review") == "implement"
    assert (
        resolve_feedback_target_stage(odd_stages, "risk_gate", explicit_target="explore")
        == "explore"
    )

    repo = tmp_path / "repo"
    repo.mkdir()
    base_cfg = FactoryConfig(
        db_path=tmp_path / "factory.db",
        worktree_base_dir=tmp_path / ".worktrees",
        brain_path=None,
        commands=VerificationCommands(),
        roles={
            "spec_writer": RoleRoutingConfig("agy", "base-spec"),
            "builder": RoleRoutingConfig("agy", "base-build"),
            "auditor": RoleRoutingConfig("opencode", "base-audit"),
        },
        stages=FileWorkflowLoader().load("sdd").stages,
        workflow="sdd",
        active_preset="cheap",
        presets={
            "cheap": ModelPresetConfig(
                name="cheap",
                roles={"builder": RoleRoutingConfig("opencode", "cheap-build")},
            ),
            "frontier": ModelPresetConfig(
                name="frontier",
                roles={
                    "builder": RoleRoutingConfig("agy", "frontier-build"),
                    "auditor": RoleRoutingConfig("agy", "frontier-audit"),
                },
            ),
        },
    )

    runtime_settings = {
        ("global", "active_preset"): '"cheap"',
        ("global", "role_overrides"): '{"builder": {"runner": "opencode", "model": "global-rt"}}',
        (str(repo.resolve()), "role_overrides"): (
            '{"builder": {"runner": "opencode", "model": "repo-rt"}}'
        ),
    }

    resolved_runtime = resolve_effective_task_config(
        base_cfg,
        repo_path=repo,
        runtime_settings=runtime_settings,
        workflow_loader=FileWorkflowLoader(),
    )
    assert resolved_runtime.roles["builder"] == RoleRoutingConfig("opencode", "repo-rt")

    resolved_task = resolve_effective_task_config(
        base_cfg,
        repo_path=repo,
        runtime_settings=runtime_settings,
        workflow_name="odd",
        model_preset="frontier",
        role_overrides={"builder": RoleRoutingConfig("opencode", "task-override")},
        workflow_loader=FileWorkflowLoader(),
    )
    assert resolved_task.workflow == "odd"
    assert resolved_task.active_preset == "frontier"
    assert [s.id for s in resolved_task.stages] == [
        "explore",
        "implement",
        "verify",
        "review",
        "consolidate",
        "risk_gate",
    ]
    assert resolved_task.roles["auditor"] == RoleRoutingConfig("agy", "frontier-audit")
    assert resolved_task.roles["builder"] == RoleRoutingConfig("opencode", "task-override")


def test_odd_stage_overrides_can_disable_optional_features(tmp_path: Path) -> None:
    config = tmp_path / "factory.yaml"
    config.write_text(
        "workflow: odd\nstage_overrides:\n"
        "  review: {refuter_role: null}\n"
        "  verify: {require_compass_brain: false}\n"
    )
    stages = {s.id: s for s in load_factory_config(tmp_path).stages}
    assert stages["review"].refuter_role is None
    assert stages["verify"].require_compass_brain is False

    for patch in ("refuter_role: 1", "require_compass_brain: 'false'"):
        config.write_text(f"workflow: odd\nstage_overrides:\n  review: {{{patch}}}\n")
        with pytest.raises(ConfigLoadError):
            load_factory_config(tmp_path)
