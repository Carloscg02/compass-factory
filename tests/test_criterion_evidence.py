"""Spec 70: criterion-level projection of recorded acceptance receipts."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace

import pytest

from compass_factory.core.models import (
    AcceptanceCriterion,
    AcceptanceReceipt,
    AcceptanceResult,
    CheckEvidenceItem,
    CriteriaContract,
    VerificationVehicleKind,
)
from compass_factory.core.verification import (
    build_verification_evidence,
    deserialize_verification_evidence,
    format_consolidate_verification_context,
    format_evidence_compact_summary,
    format_pr_evidence_markdown,
    serialize_verification_evidence,
    verification_evidence_to_dict,
)

CANDIDATE = hashlib.sha256(b"candidate").hexdigest()
OTHER_CANDIDATE = hashlib.sha256(b"other-candidate").hexdigest()
THIRD_CANDIDATE = hashlib.sha256(b"third-candidate").hexdigest()
FINGERPRINT = hashlib.sha256(b"suite").hexdigest()
PASS_CHECK = CheckEvidenceItem("pytest -q", True, 0, 0.1)


def _criterion(
    criterion_id: str,
    *,
    kind: VerificationVehicleKind = VerificationVehicleKind.NEW_SEAM_TEST,
    invariant_id: str | None = None,
    text: str = "Criterio observable",
    vehicle_raw: str | None = None,
) -> AcceptanceCriterion:
    if kind is VerificationVehicleKind.INVARIANT:
        raw = vehicle_raw
        if raw is None:
            raw = f"invariant:{invariant_id}" if invariant_id else "invariant:"
    elif vehicle_raw is None:
        raw = kind.value
    else:
        raw = vehicle_raw
    return AcceptanceCriterion(
        id=criterion_id,
        criterion=text,
        vehicle_kind=kind,
        vehicle_raw=raw,
        invariant_id=invariant_id,
    )


def _contract(*criteria: AcceptanceCriterion) -> CriteriaContract:
    return CriteriaContract(criteria=tuple(criteria))


def _result(
    scenario_id: str,
    status: str,
    *,
    criterion: str = "Escenario público",
    reason: str = "Motivo público",
) -> AcceptanceResult:
    return AcceptanceResult(scenario_id, criterion, status, 0.1, reason)


def _receipt(
    *results: AcceptanceResult,
    mode: str = "shadow",
    status: str | None = None,
    candidate: str = CANDIDATE,
    fingerprint: str = FINGERPRINT,
) -> AcceptanceReceipt:
    if status is None:
        statuses = {item.status for item in results}
        if not results or "error" in statuses:
            status = "error"
        elif "fail" in statuses:
            status = "fail"
        else:
            status = "pass"
    return AcceptanceReceipt(mode, status, fingerprint, tuple(results), candidate)


def _evidence(
    contract: CriteriaContract,
    receipt: AcceptanceReceipt | None,
    *,
    candidate: str | None = CANDIDATE,
    attempt: int | None = 1,
    evidence_stale: bool = False,
    stale_by_sync: bool = False,
):
    evidence = build_verification_evidence(
        stage_id="verify",
        checks=(PASS_CHECK,),
        acceptance=receipt,
        criteria=contract,
    )
    return replace(
        evidence,
        candidate_digest=candidate,
        attempt=attempt,
        evidence_stale=evidence_stale,
        stale_by_sync=stale_by_sync,
    )


def test_mixed_contract_links_invariant_result_and_marks_pending_by_id() -> None:
    contract = _contract(
        _criterion("CA-1"),
        _criterion(
            "CA-2",
            kind=VerificationVehicleKind.INVARIANT,
            invariant_id="queue-dependencies",
        ),
    )
    receipt = _receipt(
        _result(
            "queue-dependencies",
            "pass",
            criterion="Respect dependency order",
            reason="Observed stdout matched the expected output.",
        )
    )
    evidence = _evidence(contract, receipt)

    pr = format_pr_evidence_markdown(evidence)
    assert "CA-1" in pr and "PENDIENTE" in pr
    assert "CA-2" in pr and "queue-dependencies" in pr
    assert "PASS" in pr
    assert "shadow" in pr
    assert "observación" in pr.lower()
    assert "sin conceder permiso" in pr.lower()
    assert "no hay resultados individuales registrados" not in pr.lower()
    assert f"`{CANDIDATE}`" in pr
    assert f"`{FINGERPRINT}`" in pr
    assert "Verification attempt" in pr and "`1`" in pr

    compact = format_evidence_compact_summary(evidence)
    assert "CA-1" in compact and "pendiente" in compact.lower()
    assert "CA-2" in compact and "vinculado" in compact and "PASS" in compact
    assert "queue-dependencies" in compact
    assert "cobertura_individual=sin_acreditar" not in compact


def test_contract_without_invariants_keeps_spec_68_reading() -> None:
    criteria = _contract(
        _criterion("CA-1"),
        _criterion(
            "CA-2",
            kind=VerificationVehicleKind.MANUAL_ONLY,
            text="Inspección visual",
        ),
    )
    with_acceptance = _evidence(
        criteria,
        _receipt(_result("queue-dependencies", "pass")),
    )
    old_message = (
        "Resultados por criterio: no hay resultados individuales registrados; "
        "el éxito de los comandos no acredita cada criterio."
    )
    pr = format_pr_evidence_markdown(with_acceptance)
    assert old_message in pr
    compact = format_evidence_compact_summary(with_acceptance)
    assert "criteria=2 (manual_veto=1)" in compact
    assert "cobertura_individual=sin_acreditar" in compact


def test_only_coherent_invariant_criterion_links_structured_scenario_id() -> None:
    from compass_factory.core.criterion_evidence import project_criterion_evidence

    prose_contract = _contract(
        _criterion(
            "CA-9",
            kind=VerificationVehicleKind.NEW_SEAM_TEST,
            invariant_id="queue-dependencies",
            text="Debe cumplir queue-dependencies",
            vehicle_raw="new-seam-test",
        )
    )
    receipt = _receipt(_result("queue-dependencies", "pass"))
    prose_projection = project_criterion_evidence(_evidence(prose_contract, receipt))
    assert prose_projection is not None
    assert prose_projection.items[0].state == "pending"
    assert prose_projection.items[0].linked is False

    other_invariant = _contract(
        _criterion(
            "CA-2",
            kind=VerificationVehicleKind.INVARIANT,
            invariant_id="other",
            text="Menciona queue-dependencies en prosa",
        )
    )
    other_projection = project_criterion_evidence(_evidence(other_invariant, receipt))
    assert other_projection is not None
    assert other_projection.items[0].state == "absent"
    assert other_projection.items[0].scenario_id == "other"
    assert other_projection.items[0].linked is False
    pr = format_pr_evidence_markdown(_evidence(other_invariant, receipt))
    assert "AUSENTE" in pr and "ausencia" in pr.lower()

    incoherent = _contract(
        _criterion(
            "CA-3",
            kind=VerificationVehicleKind.INVARIANT,
            invariant_id="queue-dependencies",
            vehicle_raw="invariant:different",
        )
    )
    incoherent_projection = project_criterion_evidence(_evidence(incoherent, receipt))
    assert incoherent_projection is not None
    assert incoherent_projection.items[0].state == "incoherent"
    assert incoherent_projection.items[0].linked is False


def test_duplicate_and_contradictory_receipts_do_not_demonstrate_success() -> None:
    from compass_factory.core.criterion_evidence import project_criterion_evidence

    contract = _contract(
        _criterion(
            "CA-2",
            kind=VerificationVehicleKind.INVARIANT,
            invariant_id="queue-dependencies",
        )
    )
    duplicate = _receipt(
        _result("queue-dependencies", "pass"),
        _result("queue-dependencies", "pass"),
    )
    duplicate_projection = project_criterion_evidence(_evidence(contract, duplicate))
    assert duplicate_projection is not None
    assert duplicate_projection.items[0].state == "duplicate"
    assert duplicate_projection.items[0].linked is False
    duplicate_pr = format_pr_evidence_markdown(_evidence(contract, duplicate))
    assert "DUPLICADO" in duplicate_pr and "ID duplicado" in duplicate_pr
    duplicate_compact = format_evidence_compact_summary(_evidence(contract, duplicate))
    assert "duplicado" in duplicate_compact.lower()
    assert "vinculado:PASS" not in duplicate_compact

    contradictory = _receipt(_result("queue-dependencies", "fail"), status="pass")
    contradictory_projection = project_criterion_evidence(_evidence(contract, contradictory))
    assert contradictory_projection is not None
    assert contradictory_projection.items[0].state == "incoherent"
    assert contradictory_projection.items[0].linked is False
    contradictory_pr = format_pr_evidence_markdown(_evidence(contract, contradictory))
    assert "INCOHERENTE" in contradictory_pr
    assert "datos contradictorios" in contradictory_pr.lower()
    contradictory_compact = format_evidence_compact_summary(_evidence(contract, contradictory))
    assert "incoherente" in contradictory_compact.lower()
    assert "vinculado:PASS" not in contradictory_compact

    reverse = _receipt(_result("queue-dependencies", "pass"), status="fail")
    reverse_projection = project_criterion_evidence(_evidence(contract, reverse))
    assert reverse_projection is not None
    assert reverse_projection.items[0].state == "incoherent"
    assert reverse_projection.items[0].linked is False


def test_fail_error_absence_and_global_error_stay_distinguished() -> None:
    from compass_factory.core.criterion_evidence import project_criterion_evidence

    contract = _contract(
        _criterion(
            "CA-2",
            kind=VerificationVehicleKind.INVARIANT,
            invariant_id="queue-dependencies",
        )
    )

    individual_fail = _receipt(_result("queue-dependencies", "fail"))
    fail_item = project_criterion_evidence(_evidence(contract, individual_fail)).items[0]
    assert (fail_item.state, fail_item.linked) == ("fail", True)
    fail_pr = format_pr_evidence_markdown(_evidence(contract, individual_fail))
    assert "FAIL — fallo" in fail_pr

    scenario_error = _receipt(_result("queue-dependencies", "error"))
    error_item = project_criterion_evidence(_evidence(contract, scenario_error)).items[0]
    assert (error_item.state, error_item.linked) == ("error", True)
    error_pr = format_pr_evidence_markdown(_evidence(contract, scenario_error))
    assert "ERROR — error" in error_pr

    absent = _receipt(_result("another-scenario", "pass"))
    absent_item = project_criterion_evidence(_evidence(contract, absent)).items[0]
    assert (absent_item.state, absent_item.linked) == ("absent", False)
    absent_pr = format_pr_evidence_markdown(_evidence(contract, absent))
    assert "AUSENTE — ausencia" in absent_pr

    global_error = _receipt(
        _result("queue-dependencies", "pass"),
        _result("another-scenario", "error"),
    )
    global_item = project_criterion_evidence(_evidence(contract, global_error)).items[0]
    assert global_item.state == "error"
    assert global_item.detail == "error global de la suite invalida la afirmación de éxito"
    global_pr = format_pr_evidence_markdown(_evidence(contract, global_error))
    assert "error global" in global_pr.lower()
    global_compact = format_evidence_compact_summary(_evidence(contract, global_error))
    assert "vinculado:PASS" not in global_compact
    assert "ERROR" in global_compact

    suite_fail_with_one_pass = _receipt(
        _result("queue-dependencies", "pass"),
        _result("another-scenario", "fail"),
    )
    pass_item = project_criterion_evidence(
        _evidence(contract, suite_fail_with_one_pass)
    ).items[0]
    assert (pass_item.state, pass_item.linked) == ("pass", True)
    pass_compact = format_evidence_compact_summary(
        _evidence(contract, suite_fail_with_one_pass)
    )
    assert "vinculado:PASS" in pass_compact
    assert "queue-dependencies" in pass_compact


def _assert_expired(evidence) -> None:
    from compass_factory.core.criterion_evidence import project_criterion_evidence

    projection = project_criterion_evidence(evidence)
    assert projection is not None
    item = projection.items[0]
    assert (item.state, item.linked) == ("expired", False)
    pr = format_pr_evidence_markdown(evidence)
    assert "CADUCADO" in pr and "caducidad" in pr.lower()
    compact = format_evidence_compact_summary(evidence)
    assert "caducidad" in compact.lower()
    assert "vinculado:PASS" not in compact


def test_stale_candidate_fingerprint_and_attempt_expire_receipt() -> None:
    contract = _contract(
        _criterion(
            "CA-2",
            kind=VerificationVehicleKind.INVARIANT,
            invariant_id="queue-dependencies",
        )
    )
    receipt = _receipt(_result("queue-dependencies", "pass"))
    valid = _evidence(contract, receipt)
    assert format_evidence_compact_summary(valid).count("vinculado:PASS") == 1

    _assert_expired(replace(valid, evidence_stale=True))
    _assert_expired(replace(valid, stale_by_sync=True))
    _assert_expired(replace(valid, candidate_digest=OTHER_CANDIDATE))
    _assert_expired(replace(valid, candidate_digest=None))
    _assert_expired(replace(valid, candidate_digest="not-a-sha256"))
    _assert_expired(
        _evidence(contract, replace(receipt, candidate=OTHER_CANDIDATE))
    )
    _assert_expired(
        _evidence(contract, replace(receipt, candidate="not-a-sha256"))
    )

    invalid_fingerprint = _evidence(
        contract, replace(receipt, fingerprint="not-a-sha256")
    )
    _assert_expired(invalid_fingerprint)

    for attempt in (0, -1, None, True, "1"):
        _assert_expired(replace(valid, attempt=attempt))


def test_validity_recomputed_after_serialization_and_retry() -> None:
    from compass_factory.core.criterion_evidence import project_criterion_evidence

    contract = _contract(
        _criterion(
            "CA-2",
            kind=VerificationVehicleKind.INVARIANT,
            invariant_id="queue-dependencies",
        )
    )
    receipt = _receipt(_result("queue-dependencies", "pass"))
    valid = _evidence(contract, receipt)
    retried = replace(valid, attempt=2)
    projection = project_criterion_evidence(retried)
    assert projection is not None
    assert projection.items[0].state == "pass"
    assert projection.items[0].attempt == 2

    restored = deserialize_verification_evidence(serialize_verification_evidence(retried))
    assert restored is not None
    restored_projection = project_criterion_evidence(restored)
    assert restored_projection is not None
    assert restored_projection.items[0].state == "pass"
    restored_pr = format_pr_evidence_markdown(restored)
    assert "Verification attempt" in restored_pr and "`2`" in restored_pr

    payload = verification_evidence_to_dict(valid)
    payload["attempt"] = 0
    payload["acceptance"]["candidate"] = OTHER_CANDIDATE
    corrupt = deserialize_verification_evidence(json.dumps(payload))
    assert corrupt is not None
    corrupt_projection = project_criterion_evidence(corrupt)
    assert corrupt_projection is not None
    assert corrupt_projection.items[0].state == "expired"
    assert "caducidad" in format_pr_evidence_markdown(corrupt).lower()
    assert "vinculado:PASS" not in format_evidence_compact_summary(corrupt)

    stale = replace(retried, evidence_stale=True)
    _assert_expired(stale)


def test_without_invariants_does_not_render_attempt_in_pr() -> None:
    contract = _contract(
        _criterion("CA-1"),
        _criterion("CA-2", kind=VerificationVehicleKind.MANUAL_ONLY),
    )
    receipt = _receipt(_result("queue-dependencies", "pass"))
    evidence = _evidence(contract, receipt)

    pr = format_pr_evidence_markdown(evidence)
    assert "Verification attempt" not in pr
    assert f"**Evaluated candidate**: `{CANDIDATE}`" in pr
    assert f"**Suite fingerprint**: `{FINGERPRINT}`" in pr


def test_duplicate_criterion_id_does_not_attribute_success() -> None:
    from compass_factory.core.criterion_evidence import project_criterion_evidence

    first = _criterion(
        "CA-2",
        kind=VerificationVehicleKind.INVARIANT,
        invariant_id="queue-dependencies",
    )
    second = _criterion(
        "CA-2",
        kind=VerificationVehicleKind.INVARIANT,
        invariant_id="queue-dependencies",
    )
    contract = _contract(first, second)
    receipt = _receipt(_result("queue-dependencies", "pass"))
    evidence = _evidence(contract, receipt)

    projection = project_criterion_evidence(evidence)
    assert projection is not None
    assert [item.state for item in projection.items] == ["duplicate", "duplicate"]
    assert all(item.linked is False for item in projection.items)
    assert "vinculado:PASS" not in format_evidence_compact_summary(evidence)
    assert "DUPLICADO" in format_pr_evidence_markdown(evidence)


def test_syntactically_invalid_scenario_id_does_not_link_even_if_present() -> None:
    from compass_factory.core.criterion_evidence import project_criterion_evidence

    contract = _contract(
        _criterion(
            "CA-2",
            kind=VerificationVehicleKind.INVARIANT,
            invariant_id="bad id",
        )
    )
    receipt = _receipt(_result("bad id", "pass"))
    evidence = _evidence(contract, receipt)

    projection = project_criterion_evidence(evidence)
    assert projection is not None
    assert projection.items[0].state == "incoherent"
    assert projection.items[0].linked is False
    assert "vinculado:PASS" not in format_evidence_compact_summary(evidence)
    pr = format_pr_evidence_markdown(evidence)
    assert "INCOHERENTE" in pr and "datos contradictorios" in pr.lower()


def test_checked_digest_from_docs_only_consolidation_keeps_receipt_valid() -> None:
    from compass_factory.core.criterion_evidence import project_criterion_evidence

    contract = _contract(
        _criterion(
            "CA-2",
            kind=VerificationVehicleKind.INVARIANT,
            invariant_id="queue-dependencies",
        )
    )
    receipt = _receipt(_result("queue-dependencies", "pass"))
    evidence = replace(
        _evidence(contract, receipt, candidate=OTHER_CANDIDATE),
        checked_digest=CANDIDATE,
    )
    projection = project_criterion_evidence(evidence)
    assert projection is not None
    assert projection.items[0].state == "pass"
    assert projection.items[0].linked is True
    assert (
        "comprobado antes de actualizar solo la documentación"
        in projection.items[0].detail
    )
    pr = format_pr_evidence_markdown(evidence)
    assert "PASS" in pr
    assert "comprobado antes de actualizar solo la documentación" in pr
    compact = format_evidence_compact_summary(evidence)
    assert "vinculado:PASS" in compact
    assert "comprobado antes de actualizar solo la documentación" not in compact

    restored = deserialize_verification_evidence(serialize_verification_evidence(evidence))
    assert restored is not None
    restored_projection = project_criterion_evidence(restored)
    assert restored_projection is not None
    assert restored_projection.items[0].state == "pass"
    assert restored_projection.items[0].linked is True
    assert (
        "comprobado antes de actualizar solo la documentación"
        in restored_projection.items[0].detail
    )

    _assert_expired(replace(evidence, checked_digest=THIRD_CANDIDATE))
    _assert_expired(replace(evidence, evidence_stale=True))
    _assert_expired(replace(evidence, stale_by_sync=True))


@pytest.mark.parametrize("status", ["pass", "fail"])
def test_agents_only_read_the_result_when_the_mode_is_enforce(status) -> None:
    """`shadow` promises that working agents get no feedback. People do see it."""
    contract = _contract(
        _criterion(
            "CA-2",
            kind=VerificationVehicleKind.INVARIANT,
            invariant_id="queue-dependencies",
        )
    )
    result = _result("queue-dependencies", status)
    shadow = _evidence(contract, _receipt(result))
    enforce = _evidence(contract, _receipt(result, mode="enforce"))

    assert "vinculado" in format_evidence_compact_summary(shadow)
    told = format_consolidate_verification_context(shadow)
    assert "vinculado" not in told and "cobertura_individual=sin_acreditar" in told
    assert "vinculado" in format_consolidate_verification_context(enforce)
