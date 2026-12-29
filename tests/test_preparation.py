import json
from pathlib import Path

from typer.testing import CliRunner

from compass_factory.cli import app


def preview(repo: Path) -> dict:
    result = CliRunner().invoke(app, ["config", "--checks", "--repo", str(repo), "--json"])
    assert result.exit_code == 0, result.output
    assert "secret-argument" not in result.output
    return json.loads(result.stdout)


def test_preview_is_offline_and_distinguishes_conditional_compass(tmp_path: Path) -> None:
    marker = tmp_path / "secret-argument"
    (tmp_path / "factory.yaml").write_text(
        f'workflow: odd\ncommands:\n  lint_cmd: "touch {marker}"\n'
    )
    plan = preview(tmp_path)
    assert plan["stages"] == [
        {"stage": "verify", "checks": ["test_cmd", "lint_cmd", "compass check (conditional)"]}
    ]
    assert plan["inactive"] == ["extra_checks", "e2e_cmd"]
    assert plan["executed"] is False
    assert not marker.exists()
    assert list(tmp_path.iterdir()) == [tmp_path / "factory.yaml"]


def test_override_and_unused_are_distinct_from_disabled(tmp_path: Path) -> None:
    brain = tmp_path / "docs/brain"
    brain.mkdir(parents=True)
    (brain / "architecture.md").write_text(
        "Static / Lint Gate: `npm run lint`\nFrontend Static: `npm run types`\n"
        "Extra Check: `npm run tokens`\nE2E / Browser UI Tests: `N/A`\n"
    )
    (tmp_path / "factory.yaml").write_text(
        "commands:\n  lint_cmd: 'N/A'\nstage_overrides:\n  check:\n"
        "    commands: [test_cmd, 'npm run types', 'secret-argument']\n"
    )
    plan = preview(tmp_path)
    assert plan["replaced"] == ["lint_cmd"]
    assert plan["unused"] == ["extra_checks"]
    assert plan["inactive"] == ["lint_cmd", "e2e_cmd"]
    assert plan["stages"] == [{"stage": "check", "checks": ["test_cmd", "literal", "literal"]}]
    (tmp_path / "factory.yaml").write_text("")
    normal = preview(tmp_path)
    assert normal["unused"] == normal["replaced"] == []
    assert normal["stages"][0]["checks"].count("extra_checks") == 2


def test_preview_invalid_config_does_not_echo_yaml(tmp_path: Path) -> None:
    (tmp_path / "factory.yaml").write_text("commands: [secret-argument")
    result = CliRunner().invoke(app, ["config", "--checks", "--repo", str(tmp_path)])
    assert result.exit_code == 1
    assert "secret-argument" not in result.output
    assert "plan" in result.output


def test_preview_reports_disabled_stage_and_literal_coverage(tmp_path: Path) -> None:
    (tmp_path / "factory.yaml").write_text(
        "commands:\n  lint_cmd: 'npm run lint'\n"
        "stage_overrides:\n  check:\n    commands: ['npm run lint']\n"
    )
    assert preview(tmp_path)["unused"] == ["test_cmd"]
    (tmp_path / "factory.yaml").write_text("stage_overrides:\n  check:\n    enabled: false\n")
    result = CliRunner().invoke(app, ["config", "--checks", "--repo", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert "Aviso" in result.stdout and "test_cmd" in result.stdout
    assert preview(tmp_path)["stages"] == []


def test_defaults_are_not_presented_as_project_declarations(tmp_path: Path) -> None:
    plan = preview(tmp_path)
    assert plan["undeclared"] == ["test_cmd", "lint_cmd", "e2e_cmd"]
    brain = tmp_path / "docs/brain"
    brain.mkdir(parents=True)
    (brain / "architecture.md").write_text(
        "Unit & Integration Tests: `npm test`\n"
        "Static / Lint Gate: `npm run lint`\n"
        "E2E / Browser UI Tests: `N/A`\n"
    )
    assert preview(tmp_path)["undeclared"] == []


def test_annotated_command_not_recognized_by_loader_is_not_denied(tmp_path: Path) -> None:
    brain = tmp_path / "docs/brain"
    brain.mkdir(parents=True)
    (brain / "architecture.md").write_text("Unit & Integration Tests: `npm test` (rápido)\n")
    assert "test_cmd" in preview(tmp_path)["undeclared"]
    result = CliRunner().invoke(app, ["config", "--checks", "--repo", str(tmp_path)])
    assert "no reconocida" in result.stdout
