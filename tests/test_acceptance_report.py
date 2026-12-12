"""Deterministic summary tests over the acceptance attempt record contract."""

import json
from dataclasses import replace

import pytest

from compass_factory.core.acceptance_report import summarize_acceptance
from compass_factory.core.models import StepRunRecord


def _trace(
    task: str,
    status: str,
    phase: str = "verify",
    *,
    fingerprint: str = "a" * 64,
    mode: str = "enforce",
) -> StepRunRecord:
    return StepRunRecord(
        id=1,
        task_id=task,
        stage_id="acceptance",
        role=None,
        runner="acceptance",
        model=None,
        attempt=1,
        exit_code=0,
        status=status,
        duration_sec=0.3,
        input_tokens=0,
        output_tokens=0,
        cached_tokens=0,
        cost_usd=0.0,
        summary=json.dumps(
            {
                "mode": mode,
                "fingerprint": fingerprint,
                "status": status,
                "phase": phase,
                "results": [
                    {
                        "id": "marker",
                        "status": status,
                        "duration_sec": 0.2,
                        "criterion": "Public marker criterion.",
                    },
                    {"id": "health", "status": "pass", "duration_sec": 0.1},
                ],
            }
        ),
        error=None,
        created_at="",
    )


def test_counts_unique_task_outcomes_and_scenario_attempts_by_suite() -> None:
    traces = iter(
        [
            _trace("first", "pass"),
            _trace("first", "fail", "delivery"),
            _trace("first", "fail", "delivery"),
            _trace("second", "fail"),
            _trace("second", "error"),
            _trace("second", "pass"),
            _trace("second", "pass", "delivery"),
            _trace("third", "error"),
            _trace("third", "pass", "delivery"),
            _trace("third", "fail", "verify"),
        ]
    )
    report = summarize_acceptance(traces)

    assert report == {
        "invalid_rows": 0,
        "suites": [
            {
                "fingerprint": "a" * 64,
                "mode": "enforce",
                "tasks": 3,
                "attempts": 10,
                "first_pass_tasks": 1,
                "repaired_tasks": 1,
                "delivery_regression_tasks": 1,
                "tool_error_attempts": 2,
                "duration_sec": 3.0,
                "scenarios": [
                    {
                        "id": "health",
                        "attempts": 10,
                        "pass": 10,
                        "fail": 0,
                        "error": 0,
                        "duration_sec": 1.0,
                    },
                    {
                        "id": "marker",
                        "attempts": 10,
                        "pass": 4,
                        "fail": 4,
                        "error": 2,
                        "duration_sec": 2.0,
                    },
                ],
            }
        ],
    }
    assert json.loads(json.dumps(report, allow_nan=False)) == report


def test_suites_do_not_mix_policies_or_transfer_outcomes() -> None:
    report = summarize_acceptance(
        [
            _trace("task", "pass", mode="shadow"),
            _trace("task", "fail", "delivery"),
            _trace("task", "pass", fingerprint="b" * 64),
            _trace("task", "error", "delivery"),
        ]
    )
    assert [
        (
            suite["fingerprint"],
            suite["mode"],
            suite["first_pass_tasks"],
            suite["repaired_tasks"],
            suite["delivery_regression_tasks"],
            suite["tool_error_attempts"],
        )
        for suite in report["suites"]
    ] == [
        ("a" * 64, "enforce", 0, 0, 0, 1),
        ("a" * 64, "shadow", 1, 0, 0, 0),
        ("b" * 64, "enforce", 1, 0, 0, 0),
    ]


@pytest.mark.parametrize(
    "change",
    [
        {"mode": False},
        {"fingerprint": ""},
        {"phase": None},
        {"status": "skip"},
        {"results": []},
        {"results": [{"id": "marker", "status": "pass", "duration_sec": float("inf")}]},
        {"results": [{"id": "marker", "status": "pass", "duration_sec": -1}]},
        {"results": [{"id": "marker", "status": "pass", "duration_sec": True}]},
    ],
)
def test_invalid_rows_do_not_contribute_partial_totals(change: dict[str, object]) -> None:
    trace = _trace("task", "pass")
    assert trace.summary is not None
    invalid = replace(trace, summary=json.dumps(json.loads(trace.summary) | change))
    ignored = replace(trace, runner="builder", summary="invalid")
    malformed = replace(trace, summary="{")
    assert summarize_acceptance([invalid, ignored, malformed]) == {"invalid_rows": 2, "suites": []}


def test_empty_report() -> None:
    assert summarize_acceptance([]) == {"invalid_rows": 0, "suites": []}
