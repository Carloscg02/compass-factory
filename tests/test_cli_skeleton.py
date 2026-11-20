from pathlib import Path

import yaml
from typer.testing import CliRunner

import compass_factory
from compass_factory.cli import app

runner = CliRunner()


def test_package_version_is_0_1_0() -> None:
    assert compass_factory.__version__ == "0.1.0"


def test_cli_version_flags_return_expected_banner() -> None:
    for flag in ("--version", "-v"):
        result = runner.invoke(app, [flag])
        assert result.exit_code == 0
        assert "compass-factory v0.1.0" in result.stdout


def test_cli_help_shows_usage() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "Compass Factory" in result.stdout


def test_factory_example_yaml_is_generic_and_valid() -> None:
    example_path = Path(__file__).resolve().parent.parent / "factory.example.yaml"
    raw = example_path.read_text(encoding="utf-8")
    assert "/home/" not in raw
    assert "demo-repo" not in raw

    parsed = yaml.safe_load(raw)
    assert isinstance(parsed, dict)
    assert parsed["commands"]["worktree_setup_cmd"] == "N/A"
    assert isinstance(parsed["stages"], list)
    assert [stage["id"] for stage in parsed["stages"]] == [
        "spec",
        "build",
        "check",
        "code_audit",
        "consolidate",
        "risk_gate",
    ]
