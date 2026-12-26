"""Replay recorded browser observations through the real acceptance rule. No browser."""

from pathlib import Path


def break_rule(source: Path) -> None:
    from compass_factory.core import acceptance

    assert acceptance._check_scenario
    acceptance._check_scenario = lambda command, expected, run: (
        "fail" if run(command).results[0].exit_code else "pass",
        0.0,
        "",
    )


def observe(data: dict) -> str:
    from compass_factory.core.acceptance import evaluate
    from compass_factory.core.models import (
        AcceptanceConfig,
        AcceptanceScenario,
        CommandCheckResult,
        StageCheckReport,
    )

    def replay(command: str) -> StageCheckReport:
        ok = data["exit_code"] == 0
        item = CommandCheckResult(command, data["exit_code"], data["stdout"], "", 1.0, ok)
        return StageCheckReport(ok, (item,), None)

    scenario = AcceptanceScenario("mobile-login", "Login", "probe", data["expected_stdout"])
    return evaluate(AcceptanceConfig("enforce", (scenario,)), replay).status
