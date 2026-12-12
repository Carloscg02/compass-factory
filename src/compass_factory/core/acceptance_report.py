"""Aggregate recorded acceptance attempts without interpreting scenario criteria."""

from __future__ import annotations

import json
import math
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from compass_factory.core.models import StepRunRecord

_STATUSES = ("pass", "fail", "error")


@dataclass
class _TaskOutcomes:
    passed_first: bool
    passed: bool = False
    failed: bool = False
    repaired: bool = False
    delivery_regression: bool = False


@dataclass
class _ScenarioTotals:
    attempts: int = 0
    passed: int = 0
    failed: int = 0
    errors: int = 0
    duration_sec: float = 0.0


@dataclass
class _SuiteTotals:
    attempts: int = 0
    tool_error_attempts: int = 0
    duration_sec: float = 0.0
    tasks: dict[str, _TaskOutcomes] = field(default_factory=dict)
    scenarios: dict[str, _ScenarioTotals] = field(default_factory=dict)


def _read_trace(summary: str | None) -> dict[str, Any] | None:
    try:
        row = json.loads(summary or "")
        if (
            not isinstance(row, dict)
            or not isinstance(row.get("fingerprint"), str)
            or not row["fingerprint"]
            or row.get("mode") not in ("shadow", "enforce")
            or row.get("status") not in _STATUSES
            or not isinstance(row.get("phase"), str)
            or not row["phase"]
            or not isinstance(row.get("results"), list)
            or not row["results"]
        ):
            return None
        seen: set[str] = set()
        for result in row["results"]:
            if not isinstance(result, dict):
                return None
            scenario_id, duration = result.get("id"), result.get("duration_sec")
            if (
                not isinstance(scenario_id, str)
                or not scenario_id
                or scenario_id in seen
                or result.get("status") not in _STATUSES
                or type(duration) not in (int, float)
                or not math.isfinite(duration)
                or duration < 0
            ):
                return None
            seen.add(scenario_id)
        return row
    except (ValueError, OverflowError, RecursionError):
        return None


def summarize_acceptance(traces: Iterable[StepRunRecord]) -> dict[str, Any]:
    """Summarize acceptance traces supplied in execution order within each task."""
    suites: dict[tuple[str, str], _SuiteTotals] = {}
    invalid_rows = 0
    for trace in traces:
        if trace.runner != "acceptance":
            continue
        row = _read_trace(trace.summary)
        if row is None:
            invalid_rows += 1
            continue

        key = (row["fingerprint"], row["mode"])
        if key not in suites:
            suites[key] = _SuiteTotals()
        suite = suites[key]
        status = row["status"]
        if trace.task_id not in suite.tasks:
            suite.tasks[trace.task_id] = _TaskOutcomes(passed_first=status == "pass")
        task = suite.tasks[trace.task_id]

        suite.attempts += 1
        suite.tool_error_attempts += status == "error"
        if status == "pass":
            task.passed = True
            task.repaired |= task.failed
        elif status == "fail":
            task.failed = True
            task.delivery_regression |= task.passed and row["phase"] == "delivery"

        for item in row["results"]:
            scenario_id = item["id"]
            if scenario_id not in suite.scenarios:
                suite.scenarios[scenario_id] = _ScenarioTotals()
            scenario = suite.scenarios[scenario_id]
            scenario.attempts += 1
            scenario.passed += item["status"] == "pass"
            scenario.failed += item["status"] == "fail"
            scenario.errors += item["status"] == "error"
            scenario.duration_sec += item["duration_sec"]
            suite.duration_sec += item["duration_sec"]

    return {
        "invalid_rows": invalid_rows,
        "suites": [
            {
                "fingerprint": fingerprint,
                "mode": mode,
                "tasks": len(suite.tasks),
                "attempts": suite.attempts,
                "first_pass_tasks": sum(task.passed_first for task in suite.tasks.values()),
                "repaired_tasks": sum(task.repaired for task in suite.tasks.values()),
                "delivery_regression_tasks": sum(
                    task.delivery_regression for task in suite.tasks.values()
                ),
                "tool_error_attempts": suite.tool_error_attempts,
                "duration_sec": round(suite.duration_sec, 6),
                "scenarios": [
                    {
                        "id": scenario_id,
                        "attempts": scenario.attempts,
                        "pass": scenario.passed,
                        "fail": scenario.failed,
                        "error": scenario.errors,
                        "duration_sec": round(scenario.duration_sec, 6),
                    }
                    for scenario_id, scenario in sorted(suite.scenarios.items())
                ],
            }
            for (fingerprint, mode), suite in sorted(suites.items())
        ],
    }
