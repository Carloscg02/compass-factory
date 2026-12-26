"""Replay a sanitized review history through the real findings and breaker rules."""

import json
from pathlib import Path


def break_rule(source: Path) -> None:
    from compass_factory.core import review_breaker

    assert review_breaker.evaluate
    review_breaker.evaluate = lambda *args, **kwargs: None


def _stop(steps, stages, report, limit):
    try:
        from compass_factory.core import review_breaker
    except ImportError:
        return None  # Versions without a breaker always paid for the next build.
    return review_breaker.evaluate(
        steps, stages, report, limit=limit, calls_left=None, calls_needed=2
    )


def observe(data: dict) -> str:
    from compass_factory.core.audit_findings import review
    from compass_factory.core.fsm import DEFAULT_PIPELINE_STAGES as stages
    from compass_factory.core.models import StepRunRecord, WorktreeSnapshot

    steps, report = [], None

    def record(stage, role, runner, status, error=None):
        steps.append(
            StepRunRecord(
                len(steps) + 1, "task", stage, role, runner, None, 1, int(bool(error)), status,
                1.0, 0, 0, 0, 0.0, None, error, "2026-01-01T00:00:00+00:00",
            )
        )

    for builds, item in enumerate(data["reviews"], start=1):
        record("build", "builder", "cli", "success")
        if item["review"] == "checks":
            failure = f"Command `{item['failed']}` failed (exit_code=1):\nboom"
            record("check", None, "subprocess_checker", "failure", failure)
            seen = None
        else:
            record("check", None, "subprocess_checker", "success")
            body = dict(blockers=item["blockers"], suggestions=[], verified=item["verified"])
            answer = "REQUEST_CHANGES" if item["blockers"] else "APPROVED"
            files = {name: text.encode() for name, text in item["files"].items()}
            seen = report = review(
                f"AUDIT_V1: {json.dumps(body)}\nVERDICT: {answer}",
                WorktreeSnapshot("0" * 40, files, {}),
                report,
            )
            verdict = report["verdict"]
            if verdict == "APPROVED":
                return f"aprobada tras {builds} construcciones"
            if verdict == "INCONCLUSIVE":
                return f"sin aprobar tras {builds} construcciones"
            record("code_audit", "auditor", "cli", "failure")
        stop = _stop(steps, stages, seen, data["limit"])
        if stop is not None:
            return f"pausa tras {builds} construcciones: {', '.join(stop.reasons)}"
    return f"sin freno tras {builds} construcciones"
