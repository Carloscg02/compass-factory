"""Read one auditor report with the real rules, like the one that hid a stale selection."""

import json
from pathlib import Path


def break_rule(source: Path) -> None:
    from compass_factory.core import audit_findings

    def strict(rows, blockers, known):
        if any(row["scenario"] not in known for row in rows):
            raise ValueError("verification has no matching open scenario")
        return rows, []

    assert audit_findings._split_verified
    audit_findings._split_verified = strict


def observe(data: dict) -> str:
    from compass_factory.core.audit_findings import review
    from compass_factory.core.models import WorktreeSnapshot

    verdict = "REQUEST_CHANGES" if data["blockers"] else "APPROVED"
    body = {"blockers": data["blockers"], "suggestions": [], "verified": data["verified"]}
    report = review(
        f"AUDIT_V1: {json.dumps(body)}\nVERDICT: {verdict}",
        WorktreeSnapshot("0" * 40, {"filter.py": b"selected = previous\n"}, {}),
    )
    found = ", ".join(item["cause"] for item in report["open"])
    return f"{report['verdict']}: {found or 'sin hallazgos'}"
