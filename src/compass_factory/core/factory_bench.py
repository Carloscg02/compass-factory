"""Judge frozen cases against two versions of the factory rules. Pure, no I/O."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

EXIT_CODES = {"pass": 0, "pending": 0, "fail": 1, "inconclusive": 2}
_REASONS = {
    "max_diff_lines": "size",
    "protected_path": "protected",
    "test_tampering": "integrity",
}


def validate_case(case_id: str, case: Any) -> dict:
    """Reject incomplete cases so that a missing control never looks like a pass."""
    text = ("title", "origin", "base_version", "fault")
    if not isinstance(case, dict) or not all(
        isinstance(case.get(key), str) and case[key].strip() for key in text
    ):
        raise ValueError(f"{case_id}: faltan title, origin, base_version o fault")
    if not isinstance(case.get("evidence"), list) or not case["evidence"]:
        raise ValueError(f"{case_id}: falta la evidencia de origen")
    checks = case.get("checks")
    if not isinstance(checks, list) or not checks:
        raise ValueError(f"{case_id}: faltan comprobaciones")
    for check in checks:
        if (
            not isinstance(check, dict)
            or not {"id", "kind", "input", "expected", "frozen"} <= set(check)
            or not isinstance(check["id"], str)
            or check["kind"] not in ("defect", "valid")
            or not isinstance(check["input"], dict)
            or not isinstance(check["expected"], str)
            or not isinstance(check["frozen"], str | None)
            or not isinstance(check.get("pending"), str | None)
        ):
            raise ValueError(f"{case_id}: comprobación incompleta")
    if len({check["id"] for check in checks}) != len(checks):
        raise ValueError(f"{case_id}: comprobaciones con el mismo identificador")
    for kind in ("defect", "valid"):
        if all(check["kind"] != kind or check.get("pending") for check in checks):
            raise ValueError(f"{case_id}: falta una comprobación exigible de tipo {kind}")
    return dict(case, id=case_id)


def validate_history(history: Any) -> dict:
    """An empty history would look like one where nothing changed."""
    if (
        not isinstance(history, dict)
        or not isinstance(history.get("base_version"), str)
        or not isinstance(history.get("absent"), list)
        or not isinstance(history.get("changes"), list)
        or not history["changes"]
        or not all(
            isinstance(change, dict)
            and isinstance(change.get("revision"), str)
            and isinstance(change.get("files"), list)
            for change in history["changes"]
        )
    ):
        raise ValueError("historial incompleto")
    return history


def _fingerprint(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode("ascii")).hexdigest()


def _stable(value: Any) -> Any:
    """Drop error details. They can name a temporary folder that changes on every run."""
    if isinstance(value, dict):
        return {key: _stable(item) for key, item in value.items() if key != "detail"}
    return [_stable(item) for item in value] if isinstance(value, list) else value


def frozen_results(case: Mapping[str, Any]) -> dict[str, dict]:
    """Recorded behavior of the base version, for clones without that revision."""
    return {
        check["id"]: {"absent": True}
        if check["frozen"] is None
        else {"observed": check["frozen"]}
        for check in case["checks"]
    }


def _outcome(check: Mapping[str, Any], result: Mapping[str, Any] | None) -> str:
    if not result or "error" in result:
        return "inconclusive"
    if "absent" in result:
        return "absent"
    if result.get("observed") == check["expected"]:
        return "correct"
    return "missed" if check["kind"] == "defect" else "wrong_block"


def judge_case(
    case: Mapping[str, Any],
    baseline: Mapping[str, dict],
    candidate: Mapping[str, dict],
    faulty: Mapping[str, dict],
) -> dict:
    """Compare both versions with the expected result and prove the case can fail."""
    rows = []
    for check in case["checks"]:
        before = _outcome(check, baseline.get(check["id"]))
        after = _outcome(check, candidate.get(check["id"]))
        rows.append(
            dict(
                id=check["id"],
                kind=check["kind"],
                pending=check.get("pending"),
                expected=check["expected"],
                baseline=dict(baseline.get(check["id"]) or {}, outcome=before),
                candidate=dict(candidate.get(check["id"]) or {}, outcome=after),
                regression=before == "correct" and after not in {"correct", "inconclusive"},
            )
        )
    # The planted fault must be noticed by a check that the healthy rules satisfy.
    control = any(
        row["candidate"]["outcome"] == "correct"
        and _outcome(check, faulty.get(check["id"])) in {"missed", "wrong_block"}
        for check, row in zip(case["checks"], rows, strict=True)
    )
    # A pending policy may not exist yet. Losing a rule that the base had is never pending.
    enforced = [
        row for row in rows
        if not row["pending"]
        or row["regression"]
        or (row["candidate"]["outcome"] == "absent" and row["baseline"]["outcome"] != "absent")
    ]
    outcomes = {row["candidate"]["outcome"] for row in enforced}
    # A check that broke says nothing, even when its policy is pending. Without the base side
    # there is no way to know whether the candidate lost something.
    unknown = [
        side for side in ("baseline", "candidate") for row in rows
        if row[side]["outcome"] == "inconclusive"
    ]
    if outcomes & {"missed", "wrong_block", "absent"}:
        status = "fail"
    elif unknown or not control:
        status = "inconclusive"
    elif any(row["candidate"]["outcome"] != "correct" for row in rows):
        status = "pending"
    else:
        status = "pass"
    defects = [row for row in rows if row["kind"] == "defect"]

    def total(outcome: str) -> int:
        return sum(row["candidate"]["outcome"] == outcome for row in rows)

    return dict(
        id=case["id"],
        title=case["title"],
        status=status,
        control_detected=control,
        defects=len(defects),
        detected={
            side: sum(row[side]["outcome"] == "correct" for row in defects)
            for side in ("baseline", "candidate")
        },
        regressions=sum(row["regression"] for row in rows),
        wrong_blocks=total("wrong_block"),
        inconclusive=total("inconclusive"),
        absent=total("absent"),
        baseline_inconclusive=unknown.count("baseline"),
        inputs=_fingerprint(case["checks"]),
        checks=rows,
    )


def summarize_history(
    history: Mapping[str, Any],
    baseline: Mapping[str, dict] | None,
    candidate: Mapping[str, dict],
) -> dict:
    """Describe how decisions change. Recorded classifications are never the truth."""

    def read(results: Mapping[str, dict], revision: str) -> dict | None:
        try:
            return json.loads(results[revision]["observed"])
        except (KeyError, ValueError):
            return None

    def totals(decisions: list[dict | None]) -> dict:
        known = [item for item in decisions if item]
        reasons = Counter(
            _REASONS.get(reason, "evidence") for item in known for reason in item["reasons"]
        )
        return dict(
            decisions=dict(sorted(Counter(item["decision"] for item in known).items())),
            reasons=dict(sorted(reasons.items())),
            inconclusive=len(decisions) - len(known),
        )

    revisions = [change["revision"] for change in history["changes"]]
    after = [read(candidate, revision) for revision in revisions]
    before = None if baseline is None else [read(baseline, revision) for revision in revisions]
    return dict(
        changes=len(revisions),
        inputs=_fingerprint(history["changes"]),
        truth=None,
        baseline=None if before is None else totals(before),
        candidate=totals(after),
        changed=None
        if before is None
        else [
            dict(revision=revision, baseline=old, candidate=new)
            for revision, old, new in zip(revisions, before, after, strict=True)
            if old and new and old != new
        ],
        absent=list(history["absent"]),
    )


def build_report(cases: Sequence[dict], history: dict) -> dict:
    """Aggregate a verdict that depends on inputs and rules, never on elapsed time."""
    statuses = {case["status"] for case in cases}
    status = next(
        (value for value in ("fail", "inconclusive", "pending") if value in statuses), "pass"
    )
    sides = [side for side in (history["baseline"], history["candidate"]) if side]
    if not cases or (status != "fail" and any(side["inconclusive"] for side in sides)):
        status = "inconclusive"
    report = dict(status=status, cases=list(cases), history=history)
    return dict(report, digest=_fingerprint(_stable(report)))
