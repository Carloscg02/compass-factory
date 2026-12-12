"""Evaluate observable acceptance scenarios independently from agent verdicts."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Callable
from dataclasses import asdict

from compass_factory.core.models import (
    AcceptanceConfig,
    AcceptanceReceipt,
    AcceptanceResult,
    StageCheckReport,
)

ACCEPTANCE_MODES = ("off", "shadow", "enforce")
_COMMAND_ALIASES = frozenset({"test_cmd", "lint_cmd", "e2e_cmd", "worktree_setup_cmd"})


def is_literal_command(command: str) -> bool:
    stripped = command.strip()
    return bool(stripped) and stripped.upper() != "N/A" and stripped not in _COMMAND_ALIASES


def select_scenarios(policy: AcceptanceConfig, title: str) -> AcceptanceConfig:
    """Select additional named scenarios without allowing tasks to drop the baseline."""
    if policy.mode == "off":
        return policy
    requested = set(re.findall(r"\[eval:([^\]]*)\]", title))
    if requested - {s.id for s in policy.scenarios}:
        raise ValueError("Unknown acceptance scenario in task title. Check [eval:id].")
    selected = tuple(s for s in policy.scenarios if not s.on_request or s.id in requested)
    if not selected:
        raise ValueError("Active acceptance needs at least one baseline scenario.")
    return AcceptanceConfig(policy.mode, selected)


def fingerprint(config: AcceptanceConfig) -> str:
    """Identify the exact ordered policy used for an attempt."""
    canonical = json.dumps(asdict(config), sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("ascii")).hexdigest()


def _check_scenario(
    command: str, expected_stdout: str, run: Callable[[str], StageCheckReport]
) -> tuple[str, float, str]:
    if not is_literal_command(command):
        return "error", 0.0, "Scenario command is not executable."
    try:
        report = run(command)
    except Exception:
        return "error", 0.0, "Checker could not execute the scenario."
    if not isinstance(report, StageCheckReport) or len(report.results) != 1:
        return "error", 0.0, "Checker did not return exactly one scenario result."

    result = report.results[0]
    duration = result.duration_sec
    if type(duration) not in (int, float) or not math.isfinite(duration) or duration < 0:
        return "error", 0.0, "Checker returned an invalid duration."
    if result.command != command.strip():
        return "error", duration, "Checker returned a result for a different command."
    code = result.exit_code
    if type(code) is not int or code < 0 or code > 255 or code in (125, 126, 127):
        return "error", duration, "Scenario did not complete normally."
    if not code and (report.passed is not True or result.passed is not True):
        return "error", duration, "Checker reported an unsuccessful execution."
    if code:
        return "fail", duration, "Scenario exited with a nonzero status."
    if not isinstance(result.stdout, str):
        return "error", duration, "Checker returned invalid stdout."
    if result.stdout.removesuffix("\n") != expected_stdout.removesuffix("\n"):
        return "fail", duration, "Observed stdout did not match the expected output."
    return "pass", duration, "Observed stdout matched the expected output."


def evaluate(config: AcceptanceConfig, run: Callable[[str], StageCheckReport]) -> AcceptanceReceipt:
    """Execute each active scenario and retain only public, bounded evidence."""
    results = tuple(
        AcceptanceResult(
            scenario.id,
            scenario.criterion,
            *_check_scenario(scenario.command, scenario.expected_stdout, run),
        )
        for scenario in config.scenarios
        if config.mode in ("shadow", "enforce")
    )
    statuses = {result.status for result in results}
    status = "pass"
    if not results or "error" in statuses:
        status = "error"
    elif "fail" in statuses:
        status = "fail"
    return AcceptanceReceipt(config.mode, status, fingerprint(config), results)


def format_feedback(receipt: AcceptanceReceipt, *, max_results: int | None = 12) -> str:
    """Show aggregate and scenario outcomes using public criteria."""
    lines = [f"Acceptance ({receipt.mode}) · {receipt.status.upper()}"]
    results = receipt.results
    if max_results is not None and len(results) > max_results:
        results = tuple(sorted(results, key=lambda item: item.status == "pass"))[:max_results]
    lines.extend(
        f"- [{item.status.upper()}] {item.id} · {item.criterion} "
        f"({item.duration_sec:.2f}s) — {item.reason}"
        for item in results
    )
    if len(results) < len(receipt.results):
        lines.append(f"- {len(receipt.results) - len(results)} additional outcomes in the receipt.")
    return "\n".join(lines)
