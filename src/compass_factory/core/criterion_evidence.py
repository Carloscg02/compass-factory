"""Read-only projection linking structured criteria to recorded acceptance results."""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass

from compass_factory.core.criteria import CriteriaContractError, parse_verification_vehicle
from compass_factory.core.models import (
    AcceptanceCriterion,
    AcceptanceReceipt,
    AcceptanceResult,
    VerificationEvidence,
    VerificationVehicleKind,
)

_ACCEPTANCE_STATES = ("pass", "fail", "error")
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_STATE_LABELS = {
    "pass": ("PASS", "PASS"),
    "fail": ("FAIL — fallo", "FAIL(fallo)"),
    "error": ("ERROR — error", "ERROR"),
    "absent": ("AUSENTE — ausencia", "ausencia"),
    "expired": ("CADUCADO — caducidad", "caducidad"),
    "duplicate": ("DUPLICADO — ID duplicado", "duplicado"),
    "incoherent": ("INCOHERENTE — datos contradictorios", "incoherente"),
    "pending": ("PENDIENTE", "pendiente"),
}


def _is_sha256(value: object) -> bool:
    return isinstance(value, str) and bool(_SHA256_RE.fullmatch(value))


@dataclass(frozen=True, slots=True)
class CriterionAcceptanceEvidence:
    criterion_id: str
    vehicle_raw: str
    scenario_id: str | None
    state: str
    linked: bool
    detail: str = ""
    mode: str | None = None
    attempt: int | None = None


@dataclass(frozen=True, slots=True)
class CriterionEvidenceProjection:
    items: tuple[CriterionAcceptanceEvidence, ...]
    has_invariants: bool


@dataclass(frozen=True, slots=True)
class _ReceiptIndex:
    results_by_id: dict[str, AcceptanceResult]
    problem_kind: str | None
    problem_detail: str
    has_global_error: bool
    used_checked_digest: bool


def _structured_invariant_id(criterion: AcceptanceCriterion) -> str | None:
    if criterion.vehicle_kind is not VerificationVehicleKind.INVARIANT:
        return None
    invariant_id = criterion.invariant_id
    if (
        not isinstance(invariant_id, str)
        or not invariant_id
        or invariant_id != invariant_id.strip()
        or criterion.vehicle_raw != f"invariant:{invariant_id}"
    ):
        return ""
    try:
        parse_verification_vehicle(criterion.vehicle_raw)
    except CriteriaContractError:
        return ""
    return invariant_id


def _vigencia_problem(evidence: VerificationEvidence, receipt: AcceptanceReceipt):
    if evidence.evidence_stale or evidence.stale_by_sync:
        return "expired", "recibo marcado obsoleto", False
    if type(evidence.attempt) is not int or evidence.attempt <= 0:
        return "expired", "intento de verificación no es un entero positivo", False
    if not _is_sha256(evidence.candidate_digest):
        return "expired", "huella SHA256 del candidato actual inválida o ausente", False
    if not _is_sha256(receipt.candidate):
        return "expired", "huella SHA256 del candidato del recibo inválida o ausente", False
    matches_current = receipt.candidate == evidence.candidate_digest
    matches_checked = _is_sha256(evidence.checked_digest) and (
        receipt.candidate == evidence.checked_digest
    )
    if not (matches_current or matches_checked):
        return "expired", "recibo de otro candidato", False
    if not _is_sha256(receipt.fingerprint):
        return "expired", "huella SHA256 de la suite inválida", False
    return None, "", matches_checked and not matches_current


def _index_receipt(evidence: VerificationEvidence, receipt: AcceptanceReceipt) -> _ReceiptIndex:
    problem_kind, problem_detail, used_checked = _vigencia_problem(evidence, receipt)
    if problem_kind is not None:
        return _ReceiptIndex({}, problem_kind, problem_detail, False, False)
    if receipt.mode not in ("shadow", "enforce") or receipt.status not in _ACCEPTANCE_STATES:
        return _ReceiptIndex({}, "incoherent", "modo o estado global inválido", False, False)
    results_by_id: dict[str, AcceptanceResult] = {}
    duplicate_ids = False
    for result in receipt.results:
        if (
            not isinstance(result.id, str)
            or not result.id
            or result.status not in _ACCEPTANCE_STATES
            or type(result.duration_sec) not in (int, float)
            or not math.isfinite(result.duration_sec)
            or result.duration_sec < 0
            or not isinstance(result.criterion, str)
            or not isinstance(result.reason, str)
        ):
            return _ReceiptIndex({}, "incoherent", "resultado inválido", False, False)
        duplicate_ids = duplicate_ids or result.id in results_by_id
        results_by_id.setdefault(result.id, result)
    if duplicate_ids:
        return _ReceiptIndex(results_by_id, "duplicate", "", False, False)
    statuses = {result.status for result in receipt.results}
    expected = (
        "error" if "error" in statuses else "fail" if "fail" in statuses
        else "pass" if statuses else "error"
    )
    if receipt.status != expected:
        detail = f"estado global '{receipt.status}' contradice resultados '{expected}'"
        return _ReceiptIndex(results_by_id, "incoherent", detail, False, False)
    return _ReceiptIndex(results_by_id, None, "", receipt.status == "error", used_checked)


def _decide(
    criterion: AcceptanceCriterion,
    duplicate_id: bool,
    invariant_id: str | None,
    receipt_index: _ReceiptIndex | None,
) -> tuple[str, bool, str]:
    if duplicate_id:
        return "duplicate", False, ""
    if criterion.vehicle_kind is not VerificationVehicleKind.INVARIANT:
        return "pending", False, "sin resultado de aceptación vinculado"
    if not invariant_id:
        return "incoherent", False, "criterio INVARIANT sin identificador coherente"
    if receipt_index is None:
        return "absent", False, "no hay recibo de aceptación"
    if receipt_index.problem_kind is not None:
        return receipt_index.problem_kind, False, receipt_index.problem_detail
    result = receipt_index.results_by_id.get(invariant_id)
    if result is None:
        return "absent", False, "no figura en el recibo"
    note = (
        "comprobado antes de actualizar solo la documentación"
        if receipt_index.used_checked_digest
        else ""
    )
    if result.status == "pass" and receipt_index.has_global_error:
        detail = "error global de la suite invalida la afirmación de éxito"
        return "error", True, f"{detail}; {note}" if note else detail
    return result.status, True, note


def project_criterion_evidence(
    evidence: VerificationEvidence | None,
) -> CriterionEvidenceProjection | None:
    if evidence is None or evidence.criteria is None or not evidence.criteria.criteria:
        return None
    criteria = evidence.criteria.criteria
    has_invariants = any(
        item.vehicle_kind is VerificationVehicleKind.INVARIANT for item in criteria
    )
    receipt = evidence.acceptance
    receipt_index = _index_receipt(evidence, receipt) if receipt is not None else None
    criterion_id_counts = Counter(item.id for item in criteria)
    items: list[CriterionAcceptanceEvidence] = []
    for criterion in criteria:
        invariant_id = _structured_invariant_id(criterion)
        state, linked, detail = _decide(
            criterion,
            criterion_id_counts[criterion.id] > 1,
            invariant_id,
            receipt_index,
        )
        items.append(
            CriterionAcceptanceEvidence(
                criterion_id=criterion.id,
                vehicle_raw=criterion.vehicle_raw,
                scenario_id=invariant_id if invariant_id else None,
                state=state,
                linked=linked,
                detail=detail,
                mode=receipt.mode if receipt is not None else None,
                attempt=evidence.attempt,
            )
        )
    return CriterionEvidenceProjection(tuple(items), has_invariants)


def format_criterion_evidence_markdown(projection: CriterionEvidenceProjection) -> str:
    lines: list[str] = []
    if any(item.mode is not None for item in projection.items):
        raw_attempt = projection.items[0].attempt
        label = (
            str(raw_attempt)
            if type(raw_attempt) is int and raw_attempt > 0
            else "invalid/missing"
        )
        lines.append(f"Resultados por criterio (Verification attempt / intento: `{label}`):")
    else:
        lines.append("Resultados por criterio:")
    for item in projection.items:
        body = _STATE_LABELS.get(item.state, (item.state.upper(), item.state))[0]
        if item.state == "pass" and item.mode == "shadow":
            body += " — observación en shadow, sin conceder permiso"
        if item.detail:
            body += f": {item.detail}"
        if item.mode and item.scenario_id and item.state not in {"duplicate", "incoherent"}:
            body += f"; modo `{item.mode}`"
        lines.append(f"- `{item.criterion_id}` (`{item.vehicle_raw}`): {body}.")
    return "\n".join(lines)


def format_criterion_evidence_compact(projection: CriterionEvidenceProjection) -> str:
    tokens: list[str] = []
    for item in projection.items:
        label = _STATE_LABELS.get(item.state, (item.state.upper(), item.state))[1]
        if not item.linked:
            scenario = f"({item.scenario_id})" if item.scenario_id else ""
            tokens.append(f"{item.criterion_id}:{label}{scenario}")
            continue
        details = [item.scenario_id] if item.scenario_id else []
        if item.state == "pass" and item.mode == "shadow":
            details.extend(("observacion", "sin_permiso"))
        if item.mode:
            details.append(f"modo={item.mode}")
        suffix = f"({','.join(details)})" if details else ""
        tokens.append(f"{item.criterion_id}:vinculado:{label}{suffix}")
    return "cobertura_individual=" + ",".join(tokens)
