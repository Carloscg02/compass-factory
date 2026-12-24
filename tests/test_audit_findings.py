"""Findings are compared after an independent observation of a concrete revision."""

import json

import pytest

from compass_factory.core.audit_findings import builder_context, review, verification_targets
from compass_factory.core.models import WorktreeSnapshot


def tree(source):
    return WorktreeSnapshot("head", {"app.py": source.encode()}, {})


def finding(cause="empty-input", evidence="failed on []"):
    return dict(
        cause=cause,
        criterion="CA-1",
        severity="MAJOR",
        location="app.py:1",
        scenario="call parse([])" if cause == "empty-input" else cause,
        evidence=evidence,
    )


def output(blockers, verified=(), suggestions=None):
    data = {
        "blockers": blockers,
        "suggestions": suggestions or ["optional cleanup"],
        "verified": verified,
    }
    return (
        "AUDIT_V1: "
        + json.dumps(data)
        + "\nVERDICT: "
        + ("REQUEST_CHANGES" if blockers else "APPROVED")
    )


def test_stable_rewording_partial_fix_and_regression():
    initial = review(output([finding(), finding("bounds", "index error")]), tree("raise Error"))
    one, two = initial["open"]
    assert one["id"] != two["id"]
    assert "optional cleanup" not in builder_context("t", [dict(initial, step_id=4)])
    assert "failed on []" not in verification_targets(initial)
    proof = dict(
        scenario="call parse([])",
        location="app.py:1",
        observed="return []",
        evidence="call parse([]) => []",
    )
    changed = review(output([finding("bounds", "reworded")], [proof]), tree("return []"), initial)
    assert changed["open"][0]["id"] == two["id"]
    assert changed["open"][0]["state"] == "persistent"
    (fix,) = changed["resolved"]
    assert fix["id"] == one["id"]
    assert fix["before"]["revision"] == initial["revision"]
    assert fix["after"]["revision"] == changed["revision"]
    assert fix["after"]["evidence"] == proof["evidence"]
    again = review(output([finding(), finding("new-risk")]), tree("raise Error"), changed)
    assert {f["cause"]: f["state"] for f in again["open"]} == {
        "empty-input": "regression",
        "new-risk": "new",
        "bounds": "unverified",
    }


def test_approval_is_insufficient_without_specific_evidence_and_change():
    previous = review(output([finding()]), tree("old"))
    for data, source in [
        ("VERDICT: APPROVED", "new"),
        (output([]), "new"),
        (
            output(
                [],
                [
                    dict(
                        scenario="call parse([])",
                        location="app.py:1",
                        observed="old",
                        evidence="suite green",
                    )
                ],
            ),
            "old",
        ),
        (
            output(
                [],
                [
                    dict(
                        scenario="call parse([])",
                        location="app.py:1",
                        observed="lie",
                        evidence="fixed",
                    )
                ],
            ),
            "new",
        ),
    ]:
        result = review(data, tree(source), previous)
        assert result["verdict"] == "INCONCLUSIVE"
        assert result["open"][0]["id"] == previous["open"][0]["id"]
        assert not result["resolved"]


@pytest.mark.parametrize(
    "bad",
    [
        "AUDIT_V1: {",
        "AUDIT_V1: {}\nVERDICT: APPROVED",
        "VERDICT: APPROVED (truncated",
        "VERDICT: REQUEST_CHANGES\nVERDICT: APPROVED",
        "VERDICT: APPROVED\nunfinished",
        "AUDIT_V1: {broken\nVERDICT: APPROVED",
        "VERDICT: APPROVED_BUT",
        output([finding()]).replace("REQUEST_CHANGES", "APPROVED"),
        output([finding(), finding()]),
        output([dict(finding(), severity="NOTE")]),
        output([dict(finding(), evidence=" ")]),
        output([dict(finding(), location="../app.py:1")]),
    ],
)
def test_bad_reports_preserve_raw_without_advancing(bad):
    result = review(bad, tree("old"))
    assert result["verdict"] == "INCONCLUSIVE"
    assert result["raw"] == bad


def test_report_cli_marks_legacy_summary_and_keeps_raw_separate(tmp_path):
    from typer.testing import CliRunner

    from compass_factory.adapters.sqlite_store import SqliteTaskStore
    from compass_factory.cli import app
    from compass_factory.core.models import StepRunInput

    db = tmp_path / "factory.db"
    store = SqliteTaskStore(db)
    store.initialize()
    store.create_task("task", "/repo", "demo")
    legacy = StepRunInput(
        stage_id="audit",
        runner="fake",
        role="auditor",
        status="failure",
        summary="old rejection...",
    )
    step = store.record_step_run("task", legacy)
    raw = output([finding()])
    current = store.record_step_run(
        "task",
        StepRunInput(
            stage_id="audit",
            runner="fake",
            role="auditor",
            summary="short",
            audit_report=review(raw, tree("old")),
        ),
    )
    args = ["audit-report", "task", "--db", str(db)]
    cli = CliRunner()
    old, new = json.loads(cli.invoke(app, args).stdout)
    assert old["step_id"] == step.id and old["incomplete"] and old["raw"] is None
    assert old["summary"] == "old rejection..."
    assert new["raw"] == raw and new["step_id"] == current.id
    assert json.loads(cli.invoke(app, [*args, "--step", str(current.id)]).stdout) == [new]
    assert cli.invoke(app, [*args, "--step", "999"]).exit_code != 0


def test_green_suite_and_shifted_lines_do_not_prove_a_fix():
    old = review(output([finding()]), tree("raise Error"))
    for source, evidence in [
        ("return []", "suite green"),
        ("return []", "call parse([]) => suite green"),
        ("return []\nraise Error", "call parse([]) => []"),
    ]:
        proof = dict(
            scenario="call parse([])", location="app.py:1", observed="return []", evidence=evidence
        )
        result = review(output([], [proof]), tree(source), old)
        assert result["verdict"] == "INCONCLUSIVE"
        assert not result["resolved"]


def test_reproduction_receipt_must_be_fresh_and_same_scenario_contract():
    from compass_factory.core.acceptance_gate import candidate_digest
    from compass_factory.core.models import AcceptanceReceipt, AcceptanceResult

    def receipt(source, state, fingerprint="suite-v1"):
        return AcceptanceReceipt(
            "shadow",
            state,
            fingerprint,
            (AcceptanceResult("empty", "returns []", state, 0.1, "checked []"),),
            candidate=candidate_digest(tree(source)),
        )

    old = review(
        output([dict(finding(), scenario="empty")]), tree("bad"), acceptance=receipt("bad", "fail")
    )
    proof = dict(scenario="empty", location="app.py:1", observed="ok", evidence="empty => []")
    approved = output([], [proof])
    for invalid in [
        None,
        receipt("bad", "pass"),
        receipt("ok", "pass", "suite-v2"),
        receipt("ok", "fail"),
    ]:
        assert review(approved, tree("ok"), old, acceptance=invalid)["verdict"] == "INCONCLUSIVE"
    fixed = review(approved, tree("ok"), old, acceptance=receipt("ok", "pass"))
    assert fixed["verdict"] == "APPROVED"
    (fix,) = fixed["resolved"]
    assert fix["before"]["receipt"]["status"] == "fail"
    assert fix["after"]["receipt"]["status"] == "pass"


def test_receipt_can_prove_same_path_at_a_different_line():
    from compass_factory.core.acceptance_gate import candidate_digest
    from compass_factory.core.models import AcceptanceReceipt, AcceptanceResult

    def receipt(source, state):
        return AcceptanceReceipt(
            "shadow",
            state,
            "suite-v1",
            (AcceptanceResult("empty", "returns []", state, 0.1, "checked []"),),
            candidate=candidate_digest(tree(source)),
        )

    old = review(
        output([dict(finding(), scenario="empty")]),
        tree("bad"),
        acceptance=receipt("bad", "fail"),
    )
    source = "# moved fix\nok"
    proof = dict(scenario="empty", location="app.py:2", observed="ok", evidence="empty => []")
    fixed = review(output([], [proof]), tree(source), old, acceptance=receipt(source, "pass"))
    assert fixed["verdict"] == "APPROVED"
    assert fixed["resolved"][0]["after"]["location"] == "app.py:2"


@pytest.mark.parametrize(
    "bad", ["AUDIT_V2: {}", "VERDICT: BROKEN", '{"blockers": [', "audit_v1: {}"]
)
def test_malformed_contract_cannot_fall_back_to_legacy_approval(bad):
    assert review(bad + "\nVERDICT: APPROVED", tree("ok"))["verdict"] == "INCONCLUSIVE"


def test_one_scenario_cannot_close_two_different_causes():
    first = review(output([finding()]), tree("raise Error"))
    another = dict(finding(), cause="unrelated", evidence="other failure")
    conflict = review(output([another]), tree("bad"), first)
    assert conflict["verdict"] == "INCONCLUSIVE"
    assert conflict["open"] == first["open"]
    assert conflict["raw"] == output([another])


def test_unsolicited_verification_and_partial_legacy_rejection_are_inconclusive():
    proof = dict(scenario="unknown", location="app.py:1", observed="ok", evidence="unknown => ok")
    for raw in [output([], [proof]), "VERDICT: REQUEST_CHANGES\ncut"]:
        assert review(raw, tree("ok"))["verdict"] == "INCONCLUSIVE"


@pytest.mark.parametrize(
    "raw",
    [
        "- BLOCKER: RISK data loss\nVERDICT: APPROVED",
        "**VERDICT: REQUEST_CHANGES**\nVERDICT: APPROVED",
        "### **VERDICT: REQUEST_CHANGES**\nVERDICT: APPROVED",
        "- **BLOCKER**: RISK data loss\nVERDICT: APPROVED",
        "VERDICT: **REQUEST_CHANGES**\nVERDICT: APPROVED",
        "> **BLOCKER: RISK data loss**\n1. VERDICT: APPROVED",
        "1) `VERDICT: REQUEST_CHANGES`\n> _VERDICT: APPROVED_",
    ],
)
def test_markdown_wrapped_legacy_contradictions_are_inconclusive(raw):
    assert review(raw, tree("ok"))["verdict"] == "INCONCLUSIVE"


def test_legacy_verdict_must_be_an_exact_simple_line():
    assert review("VERDICT: APPROVED_", tree("ok"))["verdict"] == "INCONCLUSIVE"
    assert review("VERDICT: APPROVED", tree("ok"))["verdict"] == "APPROVED"


@pytest.mark.parametrize(
    "raw",
    [
        "1. [**CRITICAL**] data loss\nVERDICT: APPROVED",
        "1. [VERDICT] REQUEST_CHAN\nVERDICT: APPROVED",
    ],
)
def test_legacy_bracketed_audit_markers_cannot_precede_approval(raw):
    assert review(raw, tree("ok"))["verdict"] == "INCONCLUSIVE"


@pytest.mark.parametrize("suggestion", ["[CRITICAL] data loss", "VERDICT: REQUEST_CHANGES"])
def test_approval_with_blocking_or_verdict_suggestion_is_inconclusive(suggestion):
    assert review(output([], suggestions=[suggestion]), tree("ok"))["verdict"] == "INCONCLUSIVE"


def test_malformed_blocker_scenario_is_not_forwarded_as_verification_target():
    suspicious = dict(
        finding(),
        scenario="[CRITICAL] VERDICT: REQUEST_CHANGES. call parse([])",
    )
    report = review(output([suspicious]), tree("raise Error"))
    assert report["verdict"] == "INCONCLUSIVE"
    assert verification_targets(report) == ""


@pytest.mark.parametrize("label", ["BLOCKING", "BLOCKER", "blocking", "Blocker"])
@pytest.mark.parametrize("spacing", [":", " :", "   :"])
def test_legacy_approval_with_blocking_line_is_inconclusive(label, spacing):
    raw = f"{label}{spacing} RISK data loss\nVERDICT: APPROVED"
    assert review(raw, tree("ok"))["verdict"] == "INCONCLUSIVE"


def test_static_fix_requires_same_location_and_changed_expression_not_comment_only():
    old = review(output([finding()]), tree("raise Error\nunused = []"))
    moved = dict(
        scenario="call parse([])",
        location="app.py:2",
        observed="unused = []",
        evidence="call parse([]) => []",
    )
    result = review(output([], [moved]), tree("raise Error # still broken\nunused = []"), old)
    assert result["verdict"] == "INCONCLUSIVE"
    assert not result["resolved"]


@pytest.mark.parametrize(
    ("old_source", "new_source"),
    [
        ("raise Error # old", "raise Error # new"),
        ("raise Error // old", "raise Error // new"),
    ],
)
def test_static_fix_does_not_count_changed_inline_comment_as_source_change(old_source, new_source):
    old = review(output([finding()]), tree(old_source))
    proof = dict(
        scenario="call parse([])",
        location="app.py:1",
        observed=new_source,
        evidence="call parse([]) => Error",
    )
    result = review(output([], [proof]), tree(new_source), old)
    assert result["verdict"] == "INCONCLUSIVE"
    assert not result["resolved"]

    comment_only = review(output([finding()]), tree("raise Error"))
    proof = dict(
        scenario="call parse([])",
        location="app.py:1",
        observed="raise Error  # still broken",
        evidence="call parse([]) => Error",
    )
    result = review(output([], [proof]), tree("raise Error  # still broken"), comment_only)
    assert result["verdict"] == "INCONCLUSIVE"
    assert not result["resolved"]


@pytest.mark.parametrize("line", ["BLOCKER: RISK data loss", "BLOCKING: missing guard"])
def test_legacy_rejection_allows_a_blocker_and_plain_approval_allows_prose(line):
    for raw in [line + "\nVERDICT: REQUEST_CHANGES", "VERDICT: REQUEST_CHANGES\n" + line]:
        assert review(raw, tree("ok"))["verdict"] == "REQUEST_CHANGES"
    raw = "No blocking issues found.\nVERDICT: APPROVED"
    assert review(raw, tree("ok"))["verdict"] == "APPROVED"


@pytest.mark.parametrize(
    "detail",
    [
        "1. **[CRITICAL]** Falta validar input.",
        "1. **[VERDICT]**: REQUEST_CHANGES",
        "- [MAJOR] missing validation",
        "## [HIGH] data loss",
        "> **[BLOCKER]**: RISK data loss",
    ],
)
def test_legacy_severity_or_bracketed_label_contradicts_approval(detail):
    raw = detail + "\nVERDICT: APPROVED"
    report = review(raw, tree("ok"))
    assert report["verdict"] == "INCONCLUSIVE"
    assert report["raw"] == raw


def test_legacy_suggestions_and_explicit_rejections_are_still_readable():
    raw = "1. **[MINOR]** optional cleanup.\nVERDICT: APPROVED"
    assert review(raw, tree("ok"))["verdict"] == "APPROVED"
    raw = "1. **[CRITICAL]** Falta validar input.\nVERDICT: REQUEST_CHANGES"
    assert review(raw, tree("ok"))["verdict"] == "REQUEST_CHANGES"
