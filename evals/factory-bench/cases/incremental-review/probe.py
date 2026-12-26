"""Replay two corrections of a reviewed candidate through the real review planner."""

from difflib import unified_diff
from pathlib import Path


def break_rule(source: Path) -> None:
    from compass_factory.core import incremental_review

    assert incremental_review.affected_files
    incremental_review.affected_files = lambda changed, contents: ()


def _delta(rules, old: dict, new: dict):
    files, patch = [], []
    for name in sorted({*old, *new}):
        before, after = old.get(name, "").splitlines(), new.get(name, "").splitlines()
        if before != after:
            files.append(name)
            patch += list(unified_diff(before, after, lineterm="", n=0))[2:]
    lines = sum(line[0] in "+-" for line in patch)
    return rules.ReviewDelta(tuple(files), lines, "\n".join(patch))


def observe(data: dict) -> str:
    # Package first: a version without it must fail instead of looking like the older flow.
    from compass_factory.core import models

    assert models
    try:
        from compass_factory.core import incremental_review as rules
    except ImportError:
        rules = None  # Older versions always reviewed everything and never checked again.

    candidate, total = dict(data["files"]), data["total_lines"]
    report = dict(
        verdict="REQUEST_CHANGES",
        open=[dict(id="a")],
        scope=dict(mode="full", tree="0", inputs="same", files=sorted(candidate)),
    )
    seen, lines = set(), 0
    for change in data["corrections"]:
        corrected = {**candidate, **change}
        if rules is None:
            seen, lines = set(corrected), lines + total
        else:
            contents = {name: text.encode() for name, text in corrected.items()}
            plan = rules.plan_review(
                report, _delta(rules, candidate, corrected), contents, inputs="same"
            )
            full = plan.mode == rules.FULL
            seen = set(corrected) if full else {*plan.files, *plan.affected}
            lines += total if full else plan.lines
            report["scope"] = dict(report["scope"], mode=plan.mode)
        candidate = corrected
    if data["ask"] == "lines":
        return f"{lines} de {total * len(data['corrections'])} líneas"
    if data["ask"] == "seen":
        return "revisado" if data["file"] in seen else "sin revisar"
    if rules is None:
        return "autoriza"
    approved = dict(report, verdict="APPROVED")
    delivered = {**candidate, **data["later"]}
    stale = rules.uncovered(
        approved, _delta(rules, candidate, delivered), inputs="same", final=False
    )
    return "no autoriza" if stale else "autoriza"
