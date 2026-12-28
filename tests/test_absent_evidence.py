"""Spec 65: no checks is not a pass. Nothing empty, stale or foreign delivers by itself."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest
from test_audit_tolerance import OddLab
from test_incremental_review import Delivery, FullLab
from test_order_contract import (
    ORDER,
    UNAUDITED,
    failing_delivery,
    with_delivery,
    with_remote,
)
from test_review_breaker import STAGES, Lab, permissive

from compass_factory.core.models import (
    AcceptanceConfig,
    AcceptanceReceipt,
    AcceptanceResult,
    AcceptanceScenario,
    CheckEvidenceItem,
    CriteriaContract,
    DeliveryConfig,
    StageCheckReport,
    StageKind,
    TaskStatus,
)
from compass_factory.core.verification import (
    CheckOutcome,
    build_verification_evidence,
    check_outcome,
    deserialize_verification_evidence,
    evidence_gap,
    explain_risk_rule,
    format_evidence_compact_summary,
    serialize_verification_evidence,
    verification_evidence_to_dict,
)
from compass_factory.core.workflows import expects_audit_verdict

PASS = CheckEvidenceItem("pytest", True, 0, 0.1)
FAIL = CheckEvidenceItem("ruff", False, 1, 0.1)
FLOWS = pytest.mark.parametrize("flow", [Lab, OddLab], ids=["sdd", "odd"])


def verified(*checks, **changes):
    evidence = build_verification_evidence(stage_id="verify", checks=checks)
    return replace(evidence, **{"candidate_digest": "abc", **changes})


# CA-6 -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("evidence", "outcome", "passed"),
    [
        (None, CheckOutcome.PENDING, None),
        (build_verification_evidence(stage_id="explore"), CheckOutcome.PENDING, False),
        (verified(), CheckOutcome.ABSENT, False),
        (verified(PASS, FAIL), CheckOutcome.FAILED, False),
        (verified(PASS), CheckOutcome.PASSED, True),
    ],
)
def test_absence_failure_and_success_are_different(evidence, outcome, passed):
    assert check_outcome(evidence) is outcome
    if evidence is None:
        return
    assert evidence.all_checks_passed is passed
    read = deserialize_verification_evidence(serialize_verification_evidence(evidence))
    assert (read.all_checks_passed, check_outcome(read)) == (passed, outcome)
    assert verification_evidence_to_dict(evidence)["check_outcome"] == outcome.value


@pytest.mark.parametrize(
    ("checks", "recorded", "outcome"),
    [
        ([], True, CheckOutcome.PENDING),
        ([], None, CheckOutcome.PENDING),
        ([dict(command="pytest", passed=False, exit_code=1)], True, CheckOutcome.FAILED),
        ([dict(command="pytest", passed=True, exit_code=0)], False, CheckOutcome.FAILED),
        ([dict(command="pytest", passed=True, exit_code=0)], None, CheckOutcome.PASSED),
    ],
)
def test_historical_receipts_are_read_without_inventing_a_pass(checks, recorded, outcome):
    raw = dict(stage_id="explore", checks=checks)
    if recorded is not None:
        raw["all_checks_passed"] = recorded
    evidence = deserialize_verification_evidence(json.dumps(raw))
    assert check_outcome(evidence) is outcome
    assert evidence.all_checks_passed is (outcome is CheckOutcome.PASSED)


def test_summary_never_says_pass_without_checks():
    for evidence in (verified(), build_verification_evidence(stage_id="explore")):
        assert "PASS" not in format_evidence_compact_summary(evidence)
    assert "checks=1/1 PASS" in format_evidence_compact_summary(verified(PASS))


# CA-7 -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("evidence", "gap"),
    [
        (None, "evidence:pending"),
        (build_verification_evidence(stage_id="explore"), "evidence:pending"),
        (verified(), "evidence:absent"),
        (verified(FAIL), "evidence:failed"),
        (verified(PASS, evidence_stale=True), "evidence:stale"),
        (verified(PASS, candidate_digest=None), "evidence:stale"),
        (verified(PASS), None),
    ],
)
def test_only_current_and_executed_checks_leave_no_gap(evidence, gap):
    assert evidence_gap(evidence) == gap
    if gap:
        assert "Regla de riesgo activada" not in explain_risk_rule(gap).explanation


class NoCommands:
    """A project whose verification has nothing to run."""

    def run_commands(self, *_args, **_kwargs):
        return StageCheckReport(True, (), None)


def ready(lab: Lab, monkeypatch) -> Delivery:
    """Everything else allows the automatic merge."""
    permissive(lab, monkeypatch)
    lab.cfg = replace(lab.cfg, delivery=DeliveryConfig(enabled=True))
    lab.orch._pr_delivery = Delivery()
    monkeypatch.setattr(lab.orch, "_sync_before_push", lambda *_a, **_k: (True, None, None))
    return lab.orch._pr_delivery


def rules(lab: Lab) -> list[str]:
    raw = lab.store.get_task(lab.task_id).verification_evidence_json
    return json.loads(raw)["triggered_risk_rules"]


@FLOWS
def test_executed_checks_keep_the_automatic_delivery(tmp_path, monkeypatch, flow):
    lab = flow(tmp_path)
    delivery = ready(lab, monkeypatch)
    assert lab.start().status == TaskStatus.COMPLETED
    assert delivery.sent == [True]


@FLOWS
def test_project_without_commands_is_not_merged_alone(tmp_path, monkeypatch, flow):
    lab = flow(tmp_path)
    delivery = ready(lab, monkeypatch)
    lab.orch._checker = NoCommands()
    # As with any other low risk veto, the PR is left open for a person to merge.
    assert lab.start().status == TaskStatus.COMPLETED
    assert rules(lab) == ["evidence:absent"] and delivery.sent == [False]


@FLOWS
def test_workflow_without_verification_is_not_merged_alone(tmp_path, monkeypatch, flow):
    lab = flow(tmp_path)
    delivery = ready(lab, monkeypatch)
    stages = tuple(
        replace(s, enabled=False) if s.kind == StageKind.COMMAND else s for s in lab.cfg.stages
    )
    lab.cfg = replace(lab.cfg, stages=stages)
    assert lab.start().status == TaskStatus.COMPLETED
    assert rules(lab) == ["evidence:pending"] and delivery.sent == [False]


@FLOWS
@pytest.mark.parametrize("target", ["delivery", "risk_gate"])
@pytest.mark.parametrize(
    "kept", ["empty", "historical", "stale", "unbound", "edited", "foreign", "unaudited"]
)
def test_no_retry_turns_missing_checks_into_an_automatic_merge(
    tmp_path, monkeypatch, flow, target, kept
):
    lab = flow(tmp_path)
    delivery = ready(lab, monkeypatch)
    original = lab.orch._finalize_completed

    def undelivered(task_id, *_args, **_kwargs):
        monkeypatch.setattr(lab.orch, "_finalize_completed", original)
        return lab.orch._fail_task(
            task_id, current_stage="risk_gate", error="PR delivery failed: push rejected"
        )

    monkeypatch.setattr(lab.orch, "_finalize_completed", undelivered)
    assert lab.start().status == TaskStatus.FAILED
    raw = json.loads(lab.store.get_task(lab.task_id).verification_evidence_json)
    raw.pop("check_outcome", None)
    raw |= {
        "empty": dict(checks=[], all_checks_passed=False),
        "historical": dict(checks=[], all_checks_passed=True),
        "stale": dict(evidence_stale=True),
        "unbound": dict(candidate_digest=None),
        "foreign": dict(candidate_digest="0" * 64),  # Nobody audited what those checks saw.
        "edited": {},  # The receipt is right, but it belongs to another revision.
        "unaudited": {},  # The same, and nobody audits any longer what changed since.
    }[kept]
    if kept == "unaudited":
        stages = tuple(
            replace(s, enabled=False)
            if s.kind == StageKind.AGENT and expects_audit_verdict(s)
            else s
            for s in lab.cfg.stages
        )
        lab.cfg = replace(lab.cfg, stages=stages)
    if kept in {"edited", "unaudited"}:
        worktree = Path(lab.store.get_task(lab.task_id).worktree_path)
        (worktree / "app.py").write_text("VALUE = 99\n")
    with sqlite3.connect(lab.cfg.db_path) as db:  # Exactly what an earlier version left there.
        db.execute(
            "UPDATE tasks SET verification_evidence_json = ? WHERE task_id = ?",
            (json.dumps(raw), lab.task_id),
        )
    lab.orch.retry_task(lab.task_id, target_stage=target, config=lab.cfg)
    lab.go()
    assert True not in delivery.sent


@pytest.mark.parametrize(("stages", "merges"), [(STAGES, True), (UNAUDITED, False)])
def test_others_changes_are_only_told_apart_by_an_audit_of_the_checked_candidate(
    tmp_path, monkeypatch, stages, merges
):
    """Without that audit, nobody can tell what others merged from what was never checked."""
    lab = Lab(tmp_path, stages=stages)
    start = lab.start
    permissive(lab, monkeypatch)
    calls = with_delivery(lab)
    with_remote(lab, tmp_path, "elsewhere.py")
    assert start(brief=ORDER, confirm=True).status == TaskStatus.COMPLETED
    assert [call["auto_merge"] for call in calls] == [merges]


@pytest.mark.parametrize(
    ("consolidated", "merges"), [("docs/brain/handoff.md", True), ("app.py", False)]
)
def test_documenting_after_the_audit_keeps_what_the_audit_covered(
    tmp_path, monkeypatch, consolidated, merges
):
    """The receipt moves on with the documents, but the audit saw the candidate that was checked."""
    lab = FullLab(tmp_path, writes={consolidated: "VALUE = 9\n"})
    start = lab.start
    permissive(lab, monkeypatch)
    calls = with_delivery(lab)
    with_remote(lab, tmp_path, "elsewhere.py")
    start(brief=ORDER, confirm=True)
    assert "consolidate" in lab.calls
    assert (True in [call["auto_merge"] for call in calls]) is merges


@pytest.mark.parametrize("gate_again", [True, False])
@pytest.mark.parametrize("stale", [False, True])
def test_others_changes_do_not_revive_a_receipt_that_was_already_stale(
    tmp_path, monkeypatch, stale, gate_again
):
    lab = Lab(tmp_path)
    start = lab.start
    permissive(lab, monkeypatch)
    calls = with_delivery(lab)
    with_remote(lab, tmp_path, "elsewhere.py")
    original = lab.orch._finalize_completed

    def undelivered(task_id, *_args, **_kwargs):
        return lab.orch._fail_task(
            task_id, current_stage="risk_gate", error="PR delivery failed: push rejected"
        )

    monkeypatch.setattr(lab.orch, "_finalize_completed", undelivered)
    assert start(brief=ORDER, confirm=True).status == TaskStatus.FAILED
    if stale:
        raw = json.loads(lab.store.get_task(lab.task_id).verification_evidence_json)
        with sqlite3.connect(lab.cfg.db_path) as db:
            db.execute(
                "UPDATE tasks SET verification_evidence_json = ? WHERE task_id = ?",
                (json.dumps({**raw, "evidence_stale": True}), lab.task_id),
            )
    if gate_again:  # Otherwise, no rule of the gate remembers that it was stale.
        lab.orch.retry_task(lab.task_id, target_stage="risk_gate", config=lab.cfg)
        assert lab.go().status == TaskStatus.FAILED
    monkeypatch.setattr(lab.orch, "_finalize_completed", original)
    lab.orch.retry_task(lab.task_id, target_stage="delivery", config=lab.cfg)
    assert lab.go().status == TaskStatus.COMPLETED
    assert [call["auto_merge"] for call in calls] == [not stale]


def test_a_veto_of_the_gate_survives_another_failed_delivery(tmp_path, monkeypatch):
    """The first failure left the receipt stale by the sync. The gate then rejected it."""
    lab = Lab(tmp_path)
    start = lab.start
    permissive(lab, monkeypatch)
    calls = failing_delivery(lab, failures=2)
    with_remote(lab, tmp_path, "feature.py")
    assert start(brief=ORDER, confirm=True).status == TaskStatus.FAILED
    for target in ("risk_gate", "delivery"):
        lab.orch.retry_task(lab.task_id, target_stage=target, config=lab.cfg)
        lab.go()
    assert rules(lab) == ["evidence:stale"]
    assert [call["auto_merge"] for call in calls] == [False]


def test_acceptance_alone_can_be_delivered_but_not_merged_alone(tmp_path, monkeypatch):
    """A repository may have no suite. Its acceptance still allows a reviewed delivery."""
    scenario = AcceptanceScenario("ok", "Funciona", "suite", "")
    lab = Lab(tmp_path, acceptance=AcceptanceConfig("enforce", (scenario,)))
    delivery = ready(lab, monkeypatch)
    lab.orch._checker = NoCommands()
    monkeypatch.setattr(
        lab.orch,
        "_observe_acceptance",
        lambda task, config, workspace, phase: AcceptanceReceipt(
            "enforce", "pass", fingerprint(config), (
                AcceptanceResult("ok", "Funciona", "pass", 0.1, "ok"),
            ), candidate="abc",
        ),
    )
    done = lab.start()
    assert (done.status, done.error) == (TaskStatus.COMPLETED, None)
    assert delivery.sent == [False]


def fingerprint(config) -> str:
    from compass_factory.core.acceptance import fingerprint as compute

    return compute(config.acceptance)


# CA-8 -----------------------------------------------------------------------------------------


@FLOWS
def test_recording_criteria_before_building_needs_no_checks(tmp_path, monkeypatch, flow):
    """The provisional receipt is pending, neither a pass nor a failure, and verify replaces it."""
    lab = flow(tmp_path)
    seen = []
    agent = lab.run

    def spy(req):
        if lab.calls:
            raw = lab.store.get_task(lab.task_id).verification_evidence_json
            seen.append((lab.calls[-1], check_outcome(deserialize_verification_evidence(raw))))
        return agent(req)

    lab.run = spy
    enqueue = lab.orch.enqueue_task

    def with_criteria(*args, **kwargs):
        task = enqueue(*args, **kwargs)
        lab.task_id = task.task_id
        lab.orch._record_criteria_contract_evidence(
            task, lab.cfg.stages[0].id, "planner", CriteriaContract(pending_coverage=("hueco",))
        )
        return lab.store.get_task(task.task_id)

    lab.orch.enqueue_task = with_criteria
    done = lab.start()
    assert done.status == TaskStatus.COMPLETED, done.error
    assert ("spec", CheckOutcome.PENDING) in seen
    final = deserialize_verification_evidence(
        lab.store.get_task(lab.task_id).verification_evidence_json
    )
    assert check_outcome(final) is CheckOutcome.PASSED
    assert final.criteria.pending_coverage == ("hueco",)
