from pathlib import Path

import pytest

from compass_factory.adapters.config_loader import (
    CascadeConfigLoader,
    ConfigLoadError,
    load_factory_config,
    parse_architecture_commands,
    parse_architecture_extra_checks,
)
from compass_factory.core.fsm import InvalidPipelineConfigError
from compass_factory.core.models import StageKind


def test_load_factory_config_defaults_have_no_personal_data(tmp_path: Path) -> None:
    repo = tmp_path / "sample-repo"
    repo.mkdir()

    cfg = load_factory_config(repo)

    assert cfg.commands.worktree_setup_cmd == "N/A"
    assert cfg.commands.test_cmd == "pytest"
    assert cfg.commands.lint_cmd == "ruff check src tests"
    assert cfg.commands.e2e_cmd == "N/A"
    assert "/home/" not in str(cfg.db_path)
    assert "/home/" not in str(cfg.worktree_base_dir)
    assert cfg.brain_path is None
    assert cfg.risk_policy.auto_merge_low_risk is False
    assert [stage.id for stage in cfg.stages] == [
        "spec",
        "build",
        "check",
        "code_audit",
        "consolidate",
        "risk_gate",
    ]


def test_parse_architecture_commands_from_compass_harness_markdown(tmp_path: Path) -> None:
    arch = tmp_path / "architecture.md"
    arch.write_text(
        """# Arquitectura

## 2. Verification Commands
- **Unit & Integration Tests (In-Loop TDD)**: `pytest -q`
- **Static / Lint Gate**: `ruff check src`
- **E2E / Browser UI Tests (Optional)**: `playwright test`
""",
        encoding="utf-8",
    )

    cmds = parse_architecture_commands(arch)
    assert cmds == {
        "test_cmd": "pytest -q",
        "lint_cmd": "ruff check src",
        "e2e_cmd": "playwright test",
    }


def test_cascade_precedence_defaults_global_arch_repo(tmp_path: Path) -> None:
    global_cfg = tmp_path / "global.yaml"
    global_cfg.write_text(
        """
commands:
  worktree_setup_cmd: "npm ci"
  test_cmd: "global-test"
  lint_cmd: "global-lint"
roles:
  builder:
    runner: "opencode"
    model: "free-tier"
risk_policy:
  max_diff_lines: 250
""",
        encoding="utf-8",
    )

    repo = tmp_path / "target-repo"
    (repo / "docs" / "brain").mkdir(parents=True)
    (repo / "docs" / "brain" / "architecture.md").write_text(
        """## 2. Verification Commands
- **Unit & Integration Tests (In-Loop TDD)**: `arch-test`
- **Static / Lint Gate**: `arch-lint`
- **E2E / Browser UI Tests (Optional)**: `arch-e2e`
""",
        encoding="utf-8",
    )
    (repo / "factory.yaml").write_text(
        """
commands:
  worktree_setup_cmd: "python3 -m venv .venv && .venv/bin/pip install -e .[dev]"
  test_cmd: "repo-test"
roles:
  auditor:
    runner: "agy"
    model: "audit-model"
risk_policy:
  auto_merge_low_risk: true
""",
        encoding="utf-8",
    )

    loader = CascadeConfigLoader()
    cfg = loader.load(repo, global_config_path=global_cfg)

    # repo factory.yaml overrides architecture.md and global
    assert (
        cfg.commands.worktree_setup_cmd
        == "python3 -m venv .venv && .venv/bin/pip install -e .[dev]"
    )
    assert cfg.commands.test_cmd == "repo-test"
    # architecture.md overrides global
    assert cfg.commands.lint_cmd == "arch-lint"
    assert cfg.commands.e2e_cmd == "arch-e2e"
    # roles merged across global + defaults + repo
    assert cfg.roles["builder"].runner == "opencode"
    assert cfg.roles["builder"].model == "free-tier"
    assert cfg.roles["auditor"].runner == "agy"
    assert cfg.roles["spec_writer"].runner == "agy"
    # risk policy merged
    assert cfg.risk_policy.max_diff_lines == 250
    assert cfg.risk_policy.auto_merge_low_risk is True


def test_load_factory_config_supports_custom_stages_and_stage_overrides(tmp_path: Path) -> None:
    global_cfg = tmp_path / "global.yaml"
    global_cfg.write_text(
        """
stages:
  - id: "spec"
    kind: "agent"
    role: "spec_writer"
  - id: "build"
    kind: "agent"
    role: "builder"
  - id: "security_sast"
    kind: "command"
    commands: ["bandit -r src"]
    on_failure_goto: "build"
  - id: "security_audit"
    kind: "agent"
    role: "auditor"
    skills: ["cybersecurity-review"]
    read_only: true
    on_failure_goto: "build"
  - id: "risk_gate"
    kind: "gate"
    read_only: true
""",
        encoding="utf-8",
    )

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "factory.yaml").write_text(
        """
stage_overrides:
  spec:
    enabled: false
""",
        encoding="utf-8",
    )

    cfg = load_factory_config(repo, global_config_path=global_cfg)
    by_id = {s.id: s for s in cfg.stages}

    assert by_id["spec"].enabled is False
    assert by_id["security_sast"].kind == StageKind.COMMAND
    assert by_id["security_audit"].skills == ("cybersecurity-review",)
    assert by_id["security_audit"].read_only is True


def test_load_factory_config_rejects_malformed_yaml_and_invalid_pipeline(tmp_path: Path) -> None:
    repo = tmp_path / "bad-yaml-repo"
    repo.mkdir()
    (repo / "factory.yaml").write_text("commands: [unclosed", encoding="utf-8")

    with pytest.raises(ConfigLoadError):
        load_factory_config(repo)

    repo_bad_graph = tmp_path / "bad-graph-repo"
    repo_bad_graph.mkdir()
    (repo_bad_graph / "factory.yaml").write_text(
        """
stages:
  - id: "check"
    kind: "command"
    commands: ["pytest"]
    on_failure_goto: "nonexistent"
""",
        encoding="utf-8",
    )

    with pytest.raises(InvalidPipelineConfigError):
        load_factory_config(repo_bad_graph)


def test_load_factory_config_rejects_missing_repo_path(tmp_path: Path) -> None:
    with pytest.raises(ConfigLoadError):
        load_factory_config(tmp_path / "does-not-exist")


def test_parse_architecture_extra_checks_and_cascade_precedence(tmp_path: Path) -> None:
    frontend_static = (
        "npm --prefix web run typecheck && npm --prefix web run lint "
        "&& npm --prefix web run check:tokens"
    )
    arch = tmp_path / "architecture.md"
    arch.write_text(
        f"""## 2. Verification Commands
- **Unit & Integration Tests (In-Loop TDD)**: `pytest`
- **Static / Lint Gate**: `ruff check`
- **Frontend Unit (web/)**: `npm --prefix web run test`
- **Frontend Static (web/)**: `{frontend_static}`
- **Extra Check**: `N/A`
- **Extra Check 2**: `python3 -m build --no-isolation`
- **E2E / Browser UI Tests (Agent Eyes)**: `npm --prefix web run test:e2e`
""",
        encoding="utf-8",
    )

    assert parse_architecture_extra_checks(arch) == (
        "npm --prefix web run test",
        frontend_static,
        "python3 -m build --no-isolation",
    )

    repo_root = Path(__file__).resolve().parents[1]
    real_cfg = CascadeConfigLoader().load(repo_root)
    assert real_cfg.commands.extra_checks == (
        "npm --prefix web run test",
        frontend_static,
    )

    # Repo factory.yaml overrides architecture.md extra_checks (both [] and custom list)
    repo = tmp_path / "repo-override"
    (repo / "docs" / "brain").mkdir(parents=True)
    (repo / "docs" / "brain" / "architecture.md").write_text(
        arch.read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (repo / "factory.yaml").write_text(
        """commands:
  extra_checks: []
""",
        encoding="utf-8",
    )
    assert CascadeConfigLoader().load(repo).commands.extra_checks == ()

    (repo / "factory.yaml").write_text(
        """commands:
  extra_checks:
    - "custom-web-check"
    - "N/A"
""",
        encoding="utf-8",
    )
    assert CascadeConfigLoader().load(repo).commands.extra_checks == ("custom-web-check",)

    # architecture.md overrides global factory.yaml (same cascade as test_cmd/lint_cmd/e2e_cmd)
    repo_no_yaml = tmp_path / "repo-no-yaml"
    (repo_no_yaml / "docs" / "brain").mkdir(parents=True)
    (repo_no_yaml / "docs" / "brain" / "architecture.md").write_text(
        arch.read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    global_cfg = tmp_path / "global.yaml"
    global_cfg.write_text(
        """commands:
  extra_checks: []
""",
        encoding="utf-8",
    )
    loaded_arch_over_global = CascadeConfigLoader().load(
        repo_no_yaml, global_config_path=global_cfg
    )
    assert loaded_arch_over_global.commands.extra_checks == (
        "npm --prefix web run test",
        frontend_static,
        "python3 -m build --no-isolation",
    )

    # When architecture.md declares no extra checks, global.yaml extra_checks is preserved
    repo_plain = tmp_path / "repo-plain"
    repo_plain.mkdir()
    global_cfg.write_text(
        """commands:
  extra_checks:
    - "global-extra"
""",
        encoding="utf-8",
    )
    loaded_plain = CascadeConfigLoader().load(repo_plain, global_config_path=global_cfg)
    assert loaded_plain.commands.extra_checks == ("global-extra",)

    with pytest.raises(ConfigLoadError):
        (repo / "factory.yaml").write_text(
            """commands:
  extra_checks: "not-a-list"
""",
            encoding="utf-8",
        )
        CascadeConfigLoader().load(repo)


def test_parse_architecture_commands_accepts_numbered_and_compact_labels(tmp_path: Path) -> None:
    arch = tmp_path / "architecture.md"
    arch.write_text(
        """# Arquitectura

## 2. Verification Commands
1. Unit & Integration Tests: `pytest -q`
Static/Lint Gate: `ruff check .`
E2E/Browser UI Tests: `playwright test`
1. Extra Check: `npm test`
""",
        encoding="utf-8",
    )
    assert parse_architecture_commands(arch) == {
        "test_cmd": "pytest -q",
        "lint_cmd": "ruff check .",
        "e2e_cmd": "playwright test",
    }
    assert parse_architecture_extra_checks(arch) == ("npm test",)


def test_parse_architecture_commands_rejects_colonless_and_long_lines(
    tmp_path: Path,
) -> None:
    arch = tmp_path / "architecture.md"
    arch.write_text(
        "Unit & Integration Tests sin dos puntos\n"
        "Static / Lint Gate sin dos puntos\n"
        "Extra Check " + "x" * 5000 + "\n",
        encoding="utf-8",
    )
    assert parse_architecture_commands(arch) == {}
    assert parse_architecture_extra_checks(arch) == ()
    arch.write_text(
        "Extra Check: " + " " * 5000 + "x`!\n",
        encoding="utf-8",
    )
    assert parse_architecture_extra_checks(arch) == ()
