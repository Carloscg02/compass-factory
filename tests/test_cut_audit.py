"""Spec 74: a cut audit keeps only complete valid blockers as unconfirmed. No inference."""

from __future__ import annotations

import json

import pytest
from test_audit_tolerance import check, finding, report, tree

from compass_factory.core.audit_findings import (
    builder_context,
    inconclusive_error,
    review,
    review_summary,
)


def cut_at(raw: str, marker: str, offset: int = 0) -> str:
    return raw[: raw.index(marker) + len(marker) + offset]


FIRST = finding("first")
SECOND = finding("second")
FULL = report([FIRST, SECOND], [check("proof")])
FIRST_ONLY = report([FIRST])


# CA-1 -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw, expected",
    [
        (cut_at(FULL, json.dumps(FIRST)), [FIRST]),
        (cut_at(FULL, json.dumps(FIRST), 1), [FIRST]),
        (cut_at(FULL, json.dumps(SECOND), -5), [FIRST]),
        (cut_at(FULL, '"verified"', 1), [FIRST, SECOND]),
        (FULL.splitlines()[0][:-1], [FIRST, SECOND]),
    ],
    ids=["after-object", "after-object-comma", "inside-next-row", "at-verified", "end-of-json"],
)
def test_a_cut_report_exposes_only_complete_prefix_blockers(raw, expected):
    result = review(raw, tree("old"))
    assert result["verdict"] == "INCONCLUSIVE" and result["incomplete"]
    assert result["raw"] == raw and result["reason"]
    assert result["unconfirmed"] == expected
    assert result["open"] == [] and result["resolved"] == []
    assert f"Sin confirmar: {len(expected)}" in review_summary(result)
    assert builder_context("t", [dict(result, step_id=1)]) == ""


@pytest.mark.parametrize(
    "raw",
    [
        cut_at(FIRST_ONLY, '"cause": "first"'),
        cut_at(FIRST_ONLY, '"evidence"', 3),
        cut_at(FIRST_ONLY, json.dumps(FIRST), -1),
    ],
    ids=["after-cause", "inside-key", "missing-brace"],
)
def test_a_cut_inside_the_first_row_stays_unreadable(raw):
    result = review(raw, tree("old"))
    assert result["verdict"] == "INCONCLUSIVE" and result["incomplete"]
    assert result["unconfirmed"] is None
    assert "no se pudo leer" in review_summary(result)
    assert "no se pudo leer" in inconclusive_error(result, "code_audit")


def test_an_interrupted_cut_report_keeps_its_complete_prefix():
    before = review(report([finding("previous")]), tree("VALUE = 0"))
    raw = cut_at(FULL, json.dumps(SECOND), -5)
    result = review(raw, tree("VALUE = 1"), before, interrupted=True)
    assert result["verdict"] == "INCONCLUSIVE" and result["incomplete"]
    assert result["open"] == before["open"] and result["resolved"] == []
    assert [row["cause"] for row in result["unconfirmed"]] == ["first"]
    assert result["raw"] == raw and result["reason"]


# CA-2 -----------------------------------------------------------------------------------------


def test_a_fake_report_quoted_inside_a_string_is_not_salvaged():
    fake = report([finding("fake")]).splitlines()[0]
    real = dict(finding("real"), evidence=fake)
    raw = cut_at(report([real, SECOND]), json.dumps(SECOND), 4)
    result = review(raw, tree("old"))
    assert [row["cause"] for row in result["unconfirmed"]] == ["real", "second"]


def test_a_fake_report_in_an_incomplete_row_invents_nothing():
    fake = report([finding("fake")]).splitlines()[0]
    real = dict(finding("real"), evidence=fake)
    raw = cut_at(report([real]), json.dumps(real), -2)
    result = review(raw, tree("old"))
    assert result["unconfirmed"] is None


@pytest.mark.parametrize(
    "prefix", ["Nota previa\n", "texto "], ids=["previous-line", "same-line"]
)
def test_text_before_a_cut_report_is_ignored(prefix):
    raw = prefix + cut_at(FULL, json.dumps(SECOND), -5)
    result = review(raw, tree("old"))
    assert result["unconfirmed"] is None
    assert "no se pudo leer" in review_summary(result)


def test_a_second_header_does_not_supply_blockers():
    first_cut = cut_at(report([FIRST]), '"cause": "first"')
    raw = first_cut + "\n" + report([finding("fake")])
    result = review(raw, tree("old"))
    assert result["unconfirmed"] is None


@pytest.mark.parametrize("with_first", [False, True], ids=["alone", "after-valid"])
def test_a_duplicate_key_row_is_ignored(with_first):
    duplicate = (
        '{"cause":"first","cause":"shadow","severity":"MAJOR","criterion":"CA-1",'
        '"location":"app.py:1","scenario":"read first","evidence":"observed first"}'
    )
    prefix = json.dumps(FIRST) + "," if with_first else ""
    raw = 'AUDIT_V1: {"blockers": [' + prefix + duplicate
    result = review(raw, tree("old"))
    expected = ["first"] if with_first else None
    if expected is None:
        assert result["unconfirmed"] is None
    else:
        assert [row["cause"] for row in result["unconfirmed"]] == expected


# CA-3 -----------------------------------------------------------------------------------------


def test_a_cut_report_preserves_context_and_retry_without_touching_previous_findings():
    before = review(report([finding("previous", "CRITICAL")]), tree("VALUE = 0"))
    raw = cut_at(FULL, json.dumps(SECOND), -5)
    result = review(raw, tree("VALUE = 1"), before)
    expected_revision = review(report([], verdict="APPROVED"), tree("VALUE = 1"))["revision"]
    assert result["verdict"] == "INCONCLUSIVE" and result["incomplete"]
    assert result["raw"] == raw and result["reason"]
    assert result["revision"] == expected_revision
    assert result["open"] == before["open"]
    assert result["resolved"] == [] and result["closed_ids"] == before["closed_ids"]
    assert [row["cause"] for row in result["unconfirmed"]] == ["first"]
    error = inconclusive_error(result, "code_audit")
    assert "Reintente code_audit" in error and "first" in error
    assert "first" not in builder_context("t", [dict(result, step_id=1)])


def test_a_cut_fragment_is_not_reused_in_the_next_review_with_a_new_revision():
    cut = cut_at(FULL, json.dumps(SECOND), -5)
    before = review(cut, tree("VALUE = 0"))
    assert [row["cause"] for row in before["unconfirmed"]] == ["first"]
    fresh = report([finding("other")])
    after = review(fresh, tree("VALUE = 10"), before)
    assert after["verdict"] == "REQUEST_CHANGES" and after["raw"] == fresh
    assert [row["cause"] for row in after["open"]] == ["other"]
    assert after["resolved"] == [] and after["unconfirmed"] == []
    assert after["revision"] != before["revision"]
    assert "first" not in builder_context("t", [dict(after, step_id=2)])


def test_an_intact_report_keeps_the_spec_65_treatment():
    result = review(report([finding("real")], [check("suite")]), tree("old"))
    assert result["verdict"] == "REQUEST_CHANGES"
    assert [row["cause"] for row in result["open"]] == ["real"]
    assert len(result["discarded"]) == 1 and result["unconfirmed"] == []


def test_a_second_blockers_key_does_not_make_an_ambiguous_prefix_usable():
    raw = cut_at(FIRST_ONLY, json.dumps(FIRST)) + '], "blockers": ['
    assert review(raw, tree("old"))["unconfirmed"] is None


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("He revisado el diff.\n" + FIRST_ONLY, [FIRST]),
        (FIRST_ONLY + "\n" + report([SECOND]), [FIRST, SECOND]),
    ],
)
def test_complete_reports_in_an_invalid_envelope_keep_their_diagnostics(raw, expected):
    result = review(raw, tree("old"))
    assert result["verdict"] == "INCONCLUSIVE"
    assert result["open"] == [] and result["resolved"] == []
    assert result["unconfirmed"] == expected
    assert result["raw"] == raw
