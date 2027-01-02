"""Read-only projection linking structured criteria to recorded acceptance results."""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass

from compass_factory.core.criteria import (
    CAPTURE_SLUG_RE,
    CriteriaContractError,
    parse_verification_vehicle,
    visual_capture_slugs,
)
from compass_factory.core.criterion_tests import STATUS_RANK, cited_tests, has_unread_citation
from compass_factory.core.models import (
    AcceptanceCriterion,
    AcceptanceReceipt,
    AcceptanceResult,
    CriteriaContract,
    CriterionTest,
    VerificationEvidence,
    VerificationVehicleKind,
)

_ACCEPTANCE_STATES = ("pass", "fail", "error")
_TEST_KINDS = frozenset(
    {VerificationVehicleKind.EXISTING_TEST, VerificationVehicleKind.NEW_SEAM_TEST}
)
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_STATE_LABELS = {
    "pass": ("PASS", "PASS"),
    "captured": ("CAPTURA ACREDITADA — revisión visual pendiente", "capturada"),
    "fail": ("FAIL — fallo", "FAIL(fallo)"),
    "error": ("ERROR — error", "ERROR"),
    "skipped": ("OMITIDO — omisión", "omitido"),
    "absent": ("AUSENTE — ausencia", "ausencia"),
    "expired": ("CADUCADO — caducidad", "caducidad"),
    "duplicate": ("DUPLICADO — ID duplicado", "duplicado"),
    "incoherent": ("INCOHERENTE — datos contradictorios", "incoherente"),
    "pending": ("PENDIENTE", "pendiente"),
}


def is_sha256_digest(value: object) -> bool:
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
    test: str | None = None
    projects: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True, slots=True)
class CriterionEvidenceProjection:
    items: tuple[CriterionAcceptanceEvidence, ...]
    has_invariants: bool
    has_visuals: bool = False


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


def _evidence_vigencia_problem(evidence: VerificationEvidence) -> tuple[str | None, str]:
    if evidence.evidence_stale or evidence.stale_by_sync:
        return "expired", "recibo marcado obsoleto"
    if type(evidence.attempt) is not int or evidence.attempt <= 0:
        return "expired", "intento de verificación no es un entero positivo"
    if not is_sha256_digest(evidence.candidate_digest):
        return "expired", "huella SHA256 del candidato actual inválida o ausente"
    return None, ""


def _vigencia_problem(evidence: VerificationEvidence, receipt: AcceptanceReceipt):
    problem_kind, problem_detail = _evidence_vigencia_problem(evidence)
    if problem_kind is not None:
        return problem_kind, problem_detail, False
    if not is_sha256_digest(receipt.candidate):
        return "expired", "huella SHA256 del candidato del recibo inválida o ausente", False
    matches_current = receipt.candidate == evidence.candidate_digest
    matches_checked = is_sha256_digest(evidence.checked_digest) and (
        receipt.candidate == evidence.checked_digest
    )
    if not (matches_current or matches_checked):
        return "expired", "recibo de otro candidato", False
    if not is_sha256_digest(receipt.fingerprint):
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


def _accredited_png_slug(artifact: object, evidence: VerificationEvidence) -> str | None:
    path = getattr(artifact, "path", "")
    if getattr(artifact, "kind", "") != "screenshot":
        return None
    if not isinstance(path, str) or not path.endswith(".png"):
        return None
    slug = path[:-4]
    if not CAPTURE_SLUG_RE.fullmatch(slug):
        return None
    if getattr(artifact, "diagnostic", True):
        return None
    if not is_sha256_digest(getattr(artifact, "build_digest", None)):
        return None
    if (
        getattr(artifact, "stage_id", None) != evidence.stage_id
        or getattr(artifact, "attempt", None) != evidence.attempt
    ):
        return None
    return slug


def accredited_visual_labels(evidence: VerificationEvidence) -> tuple[str, ...]:
    """Slugs accredited by persisted labels or valid non-diagnostic PNGs of this receipt."""
    if not evidence.all_checks_passed:
        return ()
    missing = set(evidence.missing_captures)
    accredit: list[str] = []

    def _add(slug: str) -> None:
        if (
            CAPTURE_SLUG_RE.fullmatch(slug)
            and slug not in missing
            and slug not in accredit
        ):
            accredit.append(slug)

    for slug in evidence.captured_labels:
        _add(slug)
    if evidence.all_checks_passed:
        for artifact in evidence.artifacts:
            slug = _accredited_png_slug(artifact, evidence)
            if slug is not None:
                _add(slug)
    return tuple(accredit)


def contractual_visual_slugs(
    criteria: CriteriaContract | None,
    *,
    essential_only: bool = False,
) -> tuple[str, ...]:
    """Valid contractual visual slugs in criterion and token order."""
    if criteria is None:
        return ()
    found: list[str] = []
    for criterion in criteria.criteria:
        if criterion.vehicle_kind is not VerificationVehicleKind.VISUAL_CHECK:
            continue
        if essential_only and not criterion.essential:
            continue
        for slug in visual_capture_slugs(criterion.target):
            if slug not in found:
                found.append(slug)
    return tuple(found)


def missing_visual_slugs(
    evidence: VerificationEvidence | None,
    criteria: CriteriaContract | None = None,
    *,
    essential_only: bool = False,
) -> tuple[str, ...]:
    """Missing contractual visual views, sharing the projection accreditation rule."""
    if evidence is None:
        return ()
    contract = criteria if criteria is not None else evidence.criteria
    required = contractual_visual_slugs(contract, essential_only=essential_only)
    if not required:
        return ()
    accredited = set(accredited_visual_labels(evidence))
    missing = [slug for slug in required if slug not in accredited]
    for slug in evidence.missing_captures:
        if slug in required and slug not in accredited and slug not in missing:
            missing.append(slug)
    return tuple(missing)


def missing_visual_slugs_for_ready_receipt(
    evidence: VerificationEvidence | None,
    criteria: CriteriaContract | None,
) -> tuple[str, ...]:
    """Missing essential views only for a current, green verification receipt."""
    if evidence is None or not evidence.all_checks_passed:
        return ()
    problem_kind, _ = _evidence_vigencia_problem(evidence)
    if problem_kind is not None:
        return ()
    return missing_visual_slugs(evidence, criteria, essential_only=True)


def _decide_visual(
    criterion: AcceptanceCriterion,
    duplicate_id: bool,
    evidence: VerificationEvidence,
) -> tuple[str, bool, str]:
    if duplicate_id:
        return "duplicate", False, ""
    required = visual_capture_slugs(criterion.target)
    if not required:
        return "pending", False, "Sin vínculo exigible"
    problem_kind, problem_detail = _evidence_vigencia_problem(evidence)
    if problem_kind is not None:
        return problem_kind, False, problem_detail
    accredited = set(accredited_visual_labels(evidence))
    missing = [slug for slug in required if slug not in accredited]
    if missing:
        return "absent", False, "Faltan capturas: " + ", ".join(missing)
    return "captured", True, ""


def _decide_test(
    criterion: AcceptanceCriterion,
    cited: tuple[str, ...],
    tests_index: dict[str, list[CriterionTest]] | None,
    evidence: VerificationEvidence,
) -> tuple[str, bool, str]:
    target = criterion.target if criterion.target_literal else criterion.target.strip()
    if not cited:
        if not target:
            return "pending", False, "sin prueba citada"
        return "pending", False, "solo cita un archivo, no una prueba"
    if tests_index is None:
        return "pending", False, "sin informe de pruebas"
    if not criterion.target_literal and has_unread_citation(target):
        return "pending", False, "una de las pruebas citadas no se entiende"
    problem_kind, problem_detail = _evidence_vigencia_problem(evidence)
    if problem_kind is not None:
        return problem_kind, False, problem_detail
    states = [
        status
        for test_id in cited
        for status in [item.status for item in tests_index.get(test_id, ())] or ["pending"]
    ]
    worst = max(states, key=STATUS_RANK.__getitem__)
    if worst == "pending":
        return "pending", False, "sin resultado concluyente en el informe"
    if worst == "absent":
        return "absent", False, "no figura en el informe de pruebas"
    return worst, True, ""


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
    has_visuals = any(
        item.vehicle_kind is VerificationVehicleKind.VISUAL_CHECK for item in criteria
    )
    receipt = evidence.acceptance
    receipt_index = _index_receipt(evidence, receipt) if receipt is not None else None
    tests = evidence.criterion_tests
    tests_index: dict[str, list[CriterionTest]] | None = None if tests is None else {}
    for item in tests or ():
        tests_index.setdefault(item.id, []).append(item)
    criterion_id_counts = Counter(item.id for item in criteria)
    items: list[CriterionAcceptanceEvidence] = []
    for criterion in criteria:
        invariant_id = _structured_invariant_id(criterion)
        test_name: str | None = None
        projects: tuple[tuple[str, str], ...] = ()
        if criterion.vehicle_kind in _TEST_KINDS:
            cited = cited_tests(CriteriaContract(criteria=(criterion,)))
            test_name = ", ".join(cited) if cited else (criterion.target.strip() or None)
            if criterion_id_counts[criterion.id] > 1:
                state, linked, detail = "duplicate", False, ""
            else:
                state, linked, detail = _decide_test(
                    criterion, cited, tests_index, evidence
                )
                if tests_index is not None:
                    projects = tuple(
                        (result.project, _STATE_LABELS[result.status][0].split(" ")[0])
                        for test_id in cited
                        for result in tests_index.get(test_id, ())
                        if result.project
                    )
        elif criterion.vehicle_kind is VerificationVehicleKind.VISUAL_CHECK:
            state, linked, detail = _decide_visual(
                criterion, criterion_id_counts[criterion.id] > 1, evidence
            )
        else:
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
                test=test_name,
                projects=projects,
            )
        )
    return CriterionEvidenceProjection(tuple(items), has_invariants, has_visuals)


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
        if item.test:
            body += f" — prueba `{item.test}`"
            if item.projects:
                body += " (" + ", ".join(
                    f"{project}: {label}" for project, label in item.projects
                ) + ")"
        if item.mode and item.scenario_id and item.state not in {"duplicate", "incoherent"}:
            body += f"; modo `{item.mode}`"
        lines.append(f"- `{item.criterion_id}` (`{item.vehicle_raw}`): {body}.")
    return "\n".join(lines)


def format_criterion_evidence_compact(projection: CriterionEvidenceProjection) -> str:
    tokens: list[str] = []
    for item in projection.items:
        label = _STATE_LABELS.get(item.state, (item.state.upper(), item.state))[1]
        if item.test is not None:
            tokens.append(f"{item.criterion_id}:{label}")
            continue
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
