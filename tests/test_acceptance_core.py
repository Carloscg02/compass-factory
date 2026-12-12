"""Contract tests for deterministic acceptance configuration and evidence."""

from dataclasses import replace
from pathlib import Path

import pytest

from compass_factory.adapters.config_loader import ConfigLoadError, load_factory_config
from compass_factory.core.acceptance import evaluate, fingerprint, format_feedback
from compass_factory.core.models import (
    AcceptanceConfig,
    AcceptanceScenario,
    CommandCheckResult,
    StageCheckReport,
)
from compass_factory.core.verification import (
    build_verification_evidence,
    deserialize_verification_evidence,
    format_auditor_verification_context,
    format_pr_evidence_markdown,
    serialize_verification_evidence,
    verification_evidence_to_dict,
)

_SUITE = """\
  scenarios:
    - id: release-marker
      criterion: Release marker exists.
      command: cat release-marker
      expected_stdout: "1"
"""


def test_acceptance_layers_can_extend_but_not_weaken_global_policy(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    global_yaml = tmp_path / "global.yaml"
    global_yaml.write_text("acceptance:\n  mode: shadow\n" + _SUITE)
    yaml_path = repo / "factory.yaml"
    yaml_path.write_text(
        "acceptance:\n  mode: enforce\n" + _SUITE.replace("release-marker", "deployment-marker")
    )
    config = load_factory_config(repo, global_yaml).acceptance
    assert config.mode == "enforce"
    assert [scenario.id for scenario in config.scenarios] == ["release-marker", "deployment-marker"]

    yaml_path.write_text("acceptance:\n  mode: off\n")
    with pytest.raises(ConfigLoadError, match="cannot lower"):
        load_factory_config(repo, global_yaml)

    yaml_path.write_text("acceptance:\n" + _SUITE.replace('stdout: "1"', 'stdout: "2"'))
    with pytest.raises(ConfigLoadError, match="cannot change global"):
        load_factory_config(repo, global_yaml)


@pytest.mark.parametrize(
    "section",
    [
        "null\n",
        "{mode: false}\n",
        "{mode: enforce, scenarios: []}\n",
        "{mode: shadow, mode: off}\n",
        "{mode: off, timeout: 1}\n",
        "\n  mode: shadow\n" + _SUITE.replace('stdout: "1"', "stdout: 1"),
        "\n  mode: shadow\n" + _SUITE.replace("cat release-marker", "test_cmd"),
        "\n  mode: shadow\n" + _SUITE.replace("cat release-marker", "N/A"),
        "\n  mode: shadow\n" + _SUITE + _SUITE.split("\n", 1)[1],
    ],
)
def test_invalid_acceptance_does_not_load(tmp_path: Path, section: str) -> None:
    (tmp_path / "factory.yaml").write_text(f"acceptance: {section}")
    with pytest.raises(ConfigLoadError):
        load_factory_config(tmp_path)


def test_off_mode_is_default_and_accepts_bare_yaml(tmp_path: Path) -> None:
    assert load_factory_config(tmp_path).acceptance == AcceptanceConfig()
    (tmp_path / "factory.yaml").write_text("acceptance:\n  mode: off\n")
    assert load_factory_config(tmp_path).acceptance == AcceptanceConfig()


@pytest.mark.parametrize(
    ("code", "stdout", "expected_status"),
    [
        (0, "private-expected\n", "pass"),
        (0, "private-expected\n\n", "fail"),
        (0, " private-expected\n", "fail"),
        (0, "private-actual", "fail"),
        (1, "private-expected", "fail"),
        (127, "", "error"),
        (-1, "", "error"),
        (False, "private-expected", "error"),
    ],
)
def test_results_hide_command_and_output(code: int, stdout: str, expected_status: str) -> None:
    scenario = AcceptanceScenario("marker", "Marker exists.", "private-command", "private-expected")
    config = AcceptanceConfig("enforce", (scenario,))

    def run(command: str) -> StageCheckReport:
        assert command == scenario.command
        result = CommandCheckResult(command, code, stdout, "private-stderr", 0.1, code == 0)
        return StageCheckReport(code == 0, (result,), failure_summary="private-summary")

    receipt = replace(evaluate(config, run), candidate="candidate-state")
    assert receipt.status == receipt.results[0].status == expected_status
    assert receipt.results[0].duration_sec == 0.1
    assert receipt.fingerprint == fingerprint(config)
    assert receipt.fingerprint != fingerprint(replace(config, mode="shadow"))
    evidence = build_verification_evidence(stage_id="verify", acceptance=receipt)
    serialized = serialize_verification_evidence(evidence)
    assert deserialize_verification_evidence(serialized) == evidence
    assert isinstance(verification_evidence_to_dict(evidence)["acceptance"]["results"], list)
    formats = [
        serialized,
        format_feedback(receipt),
        format_pr_evidence_markdown(evidence),
        format_auditor_verification_context(evidence),
    ]
    assert all("private-" not in rendered and "Marker exists." in rendered for rendered in formats)


def test_unexecuted_scenarios_do_not_pass() -> None:
    config = AcceptanceConfig(
        "shadow",
        (
            AcceptanceScenario("missing", "First check.", "missing", ""),
            AcceptanceScenario("exception", "Second check.", "exception", ""),
        ),
    )
    calls = []

    def run(command: str) -> StageCheckReport:
        calls.append(command)
        if command == "exception":
            raise RuntimeError("private-command output")
        return StageCheckReport(True, ())

    receipt = evaluate(config, run)
    assert calls == ["missing", "exception"]
    assert receipt.status == "error"
    assert [result.status for result in receipt.results] == ["error", "error"]
    assert "private-command" not in format_feedback(receipt)


def test_historical_receipts_keep_acceptance_optional() -> None:
    evidence = deserialize_verification_evidence('{"stage_id": "verify"}')
    assert evidence is not None
    assert evidence.acceptance is None
    assert "acceptance" not in verification_evidence_to_dict(evidence)


def test_requested_scenarios_are_additive(tmp_path):
    from compass_factory.core.acceptance import select_scenarios

    config_path = tmp_path / "factory.yaml"
    policy = """acceptance:
  mode: enforce
  scenarios:
    - {id: basic, criterion: Basic, command: cat rev, expected_stdout: latest}
    - {id: ci, criterion: CI, command: cat deployed, expected_stdout: latest, on_request: true}
"""
    config_path.write_text(policy)
    policy_obj = load_factory_config(tmp_path).acceptance
    assert [s.id for s in select_scenarios(policy_obj, "Docs").scenarios] == ["basic"]
    assert select_scenarios(policy_obj, "Release [eval:ci]") == policy_obj
    config_path.write_text(policy.replace("true", "3"))
    with pytest.raises(ConfigLoadError):
        load_factory_config(tmp_path)
    config_path.write_text(policy.replace("id: basic", "id: basic, on_request: true"))
    with pytest.raises(ConfigLoadError):
        load_factory_config(tmp_path)
