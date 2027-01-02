"""Pure observable criteria contract parser, validator, merger, and prompt formatters."""

from __future__ import annotations

import re
import shlex
from collections.abc import Collection, Sequence
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath

from compass_factory.core.models import (
    AcceptanceConfig,
    AcceptanceCriterion,
    AcceptanceScenario,
    CriteriaContract,
    VerificationCommands,
    VerificationVehicleKind,
)

_INVARIANT_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]*$")
CAPTURE_SLUG_PATTERN = r"[a-z0-9][a-z0-9-]{0,63}"
CAPTURE_SLUG_RE = re.compile(rf"^{CAPTURE_SLUG_PATTERN}$")
CAPTURE_TAG_RE = re.compile(rf"\[capture:({CAPTURE_SLUG_PATTERN})\]")
_VISUAL_CAPTURE_PREFIX = "capture:"
_FENCE_OPEN = re.compile(r"^[ \t]*(?P<fence>`{3,}|~{3,})(?P<info>.*)$")
_PENDING_HEADING_RE = re.compile(
    r"^\s*(?:#{1,4}\s*(?:\d+(?:\.\d+)*\.?\s+)?)?"
    r"(?:Registro de Cobertura Pendiente|Pending Coverage)\b\s*:?\s*$",
    re.IGNORECASE,
)
_ANY_HEADING_RE = re.compile(r"^\s*#{1,6}\s+\S")
_PLACEHOLDER_PENDING = frozenset({"", "-", "none", "n/a", "na", "ninguna", "ninguno"})
_PLACEHOLDER_PENDING_PREFIX_RE = re.compile(
    r"^(?:ning[uú]n[ao]?|none|n/?a|no\s+aplica)\b",
    re.IGNORECASE,
)

_HEADING_CRITERION_RE = re.compile(
    r"^\s*#{2,4}\s+(?:\*\*)?([A-Za-z]{1,6}-\d+)\b(?:\s*[:·—–-]\s*(.*?))?(?:\*\*)?\s*$"
)
_CRITERION_LINE_RE = re.compile(
    r"^\s*(?:[-*+]|\d+\.)\s+"
    r"(?:"
    r"Criterio\s*\(([^)]+)\)"
    r"|\[([^\]]+)\]"
    r"|\*\*([A-Za-z]{1,6}-\d+|[A-Za-z0-9._-]+)(?:\s*[·:—–-]\s*((?:(?!\*\*).)+))?\*\*"
    r"|([A-Za-z]{1,6}-\d+)"
    r")\s*(?::|\s[-—–]\s|\s+)?(.*)$",
    re.IGNORECASE,
)
_KV_LINE_RE = re.compile(
    r"^\s*(?:[-*+]\s+)?(?:\*\*)?(Criterio|Criterion|Veh[íi]culo|Vehicle|Esencial|Essential|"
    r"Objetivo|Target|Evidencia|Evidence|Cobertura pendiente|Pending coverage)"
    r"(?:\*\*)?\s*:\s*(.*)$",
    re.IGNORECASE,
)
_INLINE_VEHICLE_TARGET_RE = re.compile(r"^([^\s(]+)\s*\((.+)\)\s*$")
_LATEST_BRIEF_MARKER = "Latest Structured Brief:"
_BRIEF_STOP_MARKERS = (
    "\nDiscovery Conversation:",
    "\n[OPERATIONAL_CONTEXT_TRACE]",
)


class CriteriaContractError(ValueError):
    """Raised when strict criteria parsing encounters an invalid verification vehicle."""


@dataclass(frozen=True, slots=True)
class VisualCaptureDeclaration:
    """Parsed explicit visual capture objective; free text stays unlinked."""

    status: str
    slugs: tuple[str, ...] = ()
    problem: str = ""


def parse_visual_capture_declaration(raw: str) -> VisualCaptureDeclaration:
    """Validate the strict `capture:<slug>[,capture:<slug>]` objective grammar."""
    cleaned = (raw or "").strip()
    if not cleaned.startswith(_VISUAL_CAPTURE_PREFIX):
        return VisualCaptureDeclaration("free")
    tokens = [token.strip() for token in cleaned.split(",")]
    if len(tokens) > 2:
        return VisualCaptureDeclaration(
            "invalid",
            problem=(
                f"El objetivo visual «{cleaned}» no es válido: admite uno o dos slugs "
                "separados por coma."
            ),
        )
    slugs: list[str] = []
    for token in tokens:
        if not token.startswith(_VISUAL_CAPTURE_PREFIX):
            return VisualCaptureDeclaration(
                "invalid",
                problem=(
                    f"El objetivo visual «{cleaned}» no es válido: «{token}» no cumple "
                    "capture:<slug> con [a-z0-9][a-z0-9-]{0,63}."
                ),
            )
        slug = token[len(_VISUAL_CAPTURE_PREFIX) :]
        if not CAPTURE_SLUG_RE.fullmatch(slug):
            return VisualCaptureDeclaration(
                "invalid",
                problem=(
                    f"El objetivo visual «{cleaned}» no es válido: «{token}» no cumple "
                    "capture:<slug> con [a-z0-9][a-z0-9-]{0,63}."
                ),
            )
        if slug not in slugs:
            slugs.append(slug)
    return VisualCaptureDeclaration("valid", tuple(slugs))


def visual_capture_slugs(raw: str) -> tuple[str, ...]:
    """Contractual slugs of a valid explicit objective, or empty for free/malformed text."""
    declaration = parse_visual_capture_declaration(raw)
    return declaration.slugs if declaration.status == "valid" else ()


def visual_capture_problem(raw: str) -> str:
    """Deterministic problem of an explicit malformed visual objective, if any."""
    declaration = parse_visual_capture_declaration(raw)
    return declaration.problem if declaration.status == "invalid" else ""


def visual_capture_issue(criterion: AcceptanceCriterion) -> str:
    """Stable criterion-prefixed issue for an explicitly malformed visual objective."""
    if criterion.vehicle_kind is not VerificationVehicleKind.VISUAL_CHECK:
        return ""
    problem = visual_capture_problem(criterion.target)
    return f"{criterion.id}: {problem}" if problem else ""


def capture_tags(text: str) -> tuple[str, ...]:
    """Valid `[capture:<slug>]` tags in order of first appearance."""
    return tuple(dict.fromkeys(CAPTURE_TAG_RE.findall(text or "")))


@dataclass(frozen=True, slots=True)
class FencedBlock:
    marker: str
    info: str
    content: str
    closed: bool
    start: int
    end: int


def scan_fenced_blocks(text: str) -> tuple[list[FencedBlock], list[bool]]:
    """Find top-level fenced blocks with the same boundaries for Markdown and YAML."""
    lines = text.splitlines()
    inside = [False] * len(lines)
    blocks: list[FencedBlock] = []
    index = 0
    while index < len(lines):
        opening = _FENCE_OPEN.match(lines[index])
        if opening is None:
            index += 1
            continue
        marker = opening.group("fence")
        info = opening.group("info").strip()
        marker_char, marker_len = marker[0], len(marker)
        closing = re.compile(rf"^[ \t]*{re.escape(marker_char)}{{{marker_len},}}[ \t]*$")
        cursor = index + 1
        content_lines: list[str] = []
        closed = False
        while cursor < len(lines):
            if closing.match(lines[cursor]):
                closed = True
                break
            content_lines.append(lines[cursor])
            cursor += 1
        end = cursor + 1 if closed else cursor
        for line_index in range(index, min(end, len(lines))):
            inside[line_index] = True
        content = "\n".join(content_lines)
        if closed and content_lines:
            content += "\n"
        blocks.append(FencedBlock(marker, info, content, closed, index, end))
        index = end
    return blocks, inside


def strip_fenced_blocks(text: str) -> str:
    blocks, inside = scan_fenced_blocks(text)
    if not blocks:
        return text
    lines = text.splitlines()
    return "\n".join(line for index, line in enumerate(lines) if not inside[index])


def active_acceptance_scenarios(config: AcceptanceConfig) -> tuple[AcceptanceScenario, ...]:
    """Return configured acceptance scenarios when evaluation mode is active."""
    if config.mode == "off":
        return ()
    return tuple(config.scenarios)


def _strip_wrapping_code(raw: str) -> str:
    text = raw.strip().rstrip(".,;")
    if len(text) >= 2 and text[0] == "`" and text[-1] == "`" and text.count("`") == 2:
        return text[1:-1].strip()
    if len(text) >= 2 and text[0] in {"'", '"'} and text[-1] == text[0]:
        return text[1:-1].strip()
    return text


def _dedupe_preserve_order(items: Sequence[str]) -> tuple[str, ...]:
    seen: set[str] = set()
    ordered: list[str] = []
    for item in items:
        cleaned = item.strip()
        if not cleaned or cleaned in seen:
            continue
        seen.add(cleaned)
        ordered.append(cleaned)
    return tuple(ordered)


def parse_verification_vehicle(
    raw: str,
    *,
    available_invariants: Collection[str] | None = None,
    literal: bool = False,
) -> tuple[VerificationVehicleKind, str, str | None]:
    """Validate and normalize a closed-vocabulary verification vehicle string."""
    cleaned = raw.strip() if literal else _strip_wrapping_code(raw)
    if not cleaned:
        raise CriteriaContractError("Empty verification vehicle.")

    lowered = cleaned.lower()
    simple_map = {
        VerificationVehicleKind.EXISTING_TEST.value: VerificationVehicleKind.EXISTING_TEST,
        VerificationVehicleKind.NEW_SEAM_TEST.value: VerificationVehicleKind.NEW_SEAM_TEST,
        VerificationVehicleKind.VISUAL_CHECK.value: VerificationVehicleKind.VISUAL_CHECK,
        VerificationVehicleKind.MANUAL_ONLY.value: VerificationVehicleKind.MANUAL_ONLY,
    }
    if lowered in simple_map:
        kind = simple_map[lowered]
        return kind, kind.value, None

    if lowered.startswith("invariant:"):
        inv_id = cleaned.split(":", 1)[1].strip()
        if not _INVARIANT_ID_RE.fullmatch(inv_id):
            raise CriteriaContractError(f"Malformed invariant identifier in '{cleaned}'.")
        if available_invariants is not None and inv_id not in available_invariants:
            raise CriteriaContractError(
                f"Unknown invariant 'invariant:{inv_id}' not registered in project config."
            )
        return VerificationVehicleKind.INVARIANT, f"invariant:{inv_id}", inv_id

    raise CriteriaContractError(
        f"Unsupported verification vehicle '{cleaned}'. "
        "Allowed: existing-test, new-seam-test, invariant:<id>, visual-check, manual-only."
    )


def _split_vehicle_and_targets(
    raw_vehicle: str,
    explicit_target: str = "",
    *,
    literal: bool = False,
) -> tuple[str, str, str]:
    if literal:
        cleaned_vehicle = raw_vehicle.strip()
        target = explicit_target
    else:
        cleaned_vehicle = raw_vehicle.strip().rstrip(".,;")
        if (
            len(cleaned_vehicle) >= 2
            and cleaned_vehicle[0] == "`"
            and cleaned_vehicle[-1] == "`"
            and cleaned_vehicle.count("`") == 2
        ):
            cleaned_vehicle = cleaned_vehicle[1:-1].strip()
        target = _strip_wrapping_code(explicit_target)
    match = _INLINE_VEHICLE_TARGET_RE.fullmatch(cleaned_vehicle)
    if match:
        if literal:
            vehicle_token = match.group(1).strip()
            inline_target = match.group(2)
        else:
            vehicle_token = _strip_wrapping_code(match.group(1))
            inline_target = _strip_wrapping_code(match.group(2))
        return vehicle_token, target, inline_target
    if literal:
        return cleaned_vehicle, target, ""
    return _strip_wrapping_code(cleaned_vehicle), target, ""


def _parse_bool_flag(raw: str, *, default: bool = True) -> bool:
    cleaned = _strip_wrapping_code(raw).lower()
    if not cleaned:
        return default
    if cleaned in {"sí", "si", "yes", "true", "1", "essential", "esencial"}:
        return True
    if cleaned in {"no", "false", "0", "optional", "opcional"}:
        return False
    return default


def _is_placeholder_pending(text: str) -> bool:
    cleaned = text.strip().lower()
    return cleaned in _PLACEHOLDER_PENDING or bool(_PLACEHOLDER_PENDING_PREFIX_RE.match(cleaned))


def _build_criterion(
    *,
    crit_id: str,
    criterion_text: str,
    raw_vehicle: str,
    raw_target: str,
    raw_essential: str,
    raw_pending: str,
    source_stage: str,
    available_invariants: Collection[str] | None,
    strict: bool,
    validation_issues: list[str],
    literal_fields: bool = False,
) -> AcceptanceCriterion | None:
    vehicle_token, target, inline_target = _split_vehicle_and_targets(
        raw_vehicle,
        raw_target,
        literal=literal_fields,
    )
    if literal_fields and inline_target and target and target != inline_target:
        msg = (
            f"{crit_id}: «prueba» y «objetivo» declaran objetivos distintos "
            f"({inline_target!r} y {target!r}); no se usa."
        )
        if strict:
            raise CriteriaContractError(msg)
        validation_issues.append(msg)
        return None
    target = target or inline_target
    if not vehicle_token:
        msg = f"{crit_id}: Missing verification vehicle."
        if strict:
            raise CriteriaContractError(msg)
        validation_issues.append(msg)
        return None
    try:
        kind, canonical_raw, invariant_id = parse_verification_vehicle(
            vehicle_token,
            available_invariants=available_invariants,
            literal=literal_fields,
        )
    except CriteriaContractError as exc:
        msg = f"{crit_id}: {exc}"
        if strict:
            raise CriteriaContractError(msg) from exc
        validation_issues.append(msg)
        return None

    pending = "" if _is_placeholder_pending(raw_pending) else raw_pending.strip()
    criterion = AcceptanceCriterion(
        id=crit_id,
        criterion=criterion_text.strip(),
        vehicle_kind=kind,
        vehicle_raw=canonical_raw,
        invariant_id=invariant_id,
        target=target,
        essential=_parse_bool_flag(raw_essential, default=True),
        pending_coverage=pending,
        source_stage=source_stage,
        target_literal=literal_fields,
    )
    issue = visual_capture_issue(criterion)
    if issue:
        validation_issues.append(issue)
    return criterion


def criterion_from_fields(
    *,
    crit_id: str,
    criterion_text: str,
    raw_vehicle: str,
    raw_target: str = "",
    raw_essential: str = "",
    raw_pending: str = "",
    source_stage: str = "",
    available_invariants: Collection[str] | None = None,
    literal_fields: bool = False,
) -> tuple[AcceptanceCriterion | None, tuple[str, ...]]:
    """Build one criterion with the same validation semantics as Markdown entries."""
    issues: list[str] = []
    criterion = _build_criterion(
        crit_id=crit_id,
        criterion_text=criterion_text,
        raw_vehicle=raw_vehicle,
        raw_target=raw_target,
        raw_essential=raw_essential,
        raw_pending=raw_pending,
        source_stage=source_stage,
        available_invariants=available_invariants,
        strict=False,
        validation_issues=issues,
        literal_fields=literal_fields,
    )
    return criterion, tuple(issues)


def _finalize_pending_coverage(
    criteria: Sequence[AcceptanceCriterion],
    section_pending: Sequence[str],
) -> tuple[str, ...]:
    collected: list[str] = []
    for note in section_pending:
        if not _is_placeholder_pending(note):
            collected.append(note.strip())
    for item in criteria:
        if item.pending_coverage and not _is_placeholder_pending(item.pending_coverage):
            collected.append(item.pending_coverage.strip())

    existing_joined = "\n".join(collected).lower()
    for item in criteria:
        if item.vehicle_kind is VerificationVehicleKind.MANUAL_ONLY and not item.pending_coverage:
            id_token = item.id.lower()
            if id_token not in existing_joined:
                summary = f"{item.id}: {item.criterion}" if item.criterion else item.id
                collected.append(summary)
                existing_joined = f"{existing_joined}\n{summary.lower()}"
    return _dedupe_preserve_order(collected)


def parse_criteria_markdown(
    text: str,
    *,
    source_stage: str = "",
    available_invariants: Collection[str] | None = None,
    strict: bool = False,
) -> CriteriaContract:
    """Extract observable criteria and pending coverage without invoking any LLM."""
    contract, _declared_ids = _parse_criteria_markdown_details(
        text,
        source_stage=source_stage,
        available_invariants=available_invariants,
        strict=strict,
    )
    return contract


def _parse_criteria_markdown_details(
    text: str,
    *,
    source_stage: str = "",
    available_invariants: Collection[str] | None = None,
    strict: bool = False,
) -> tuple[CriteriaContract, tuple[str, ...]]:
    if not text or not text.strip():
        return CriteriaContract(source_stage=source_stage), ()

    cleaned_text = strip_fenced_blocks(text)
    lines = cleaned_text.splitlines()

    parsed_by_id: dict[str, AcceptanceCriterion] = {}
    parsed_order: list[str] = []
    section_pending: list[str] = []
    validation_issues: list[str] = []
    declared_ids: list[str] = []

    def _declare_id(crit_id: str) -> None:
        if crit_id and crit_id not in declared_ids:
            declared_ids.append(crit_id)

    current_block: dict[str, str] | None = None
    in_pending_section = False
    table_headers: list[str] | None = None

    def _record_outcome(crit_id: str, crit: AcceptanceCriterion | None) -> None:
        if crit is not None:
            if crit.id not in parsed_by_id:
                parsed_order.append(crit.id)
            parsed_by_id[crit.id] = crit
            validation_issues[:] = [
                issue for issue in validation_issues if not issue.startswith(f"{crit.id}:")
            ]
            visual_issue = visual_capture_issue(crit)
            if visual_issue:
                validation_issues.append(visual_issue)
        elif crit_id in parsed_by_id:
            parsed_by_id.pop(crit_id, None)
            parsed_order[:] = [cid for cid in parsed_order if cid != crit_id]

    def _flush_block() -> None:
        nonlocal current_block
        if current_block is None:
            return
        if current_block.get("vehicle") or current_block.get("has_criterion_prefix"):
            crit = _build_criterion(
                crit_id=current_block["id"],
                criterion_text=current_block["criterion"],
                raw_vehicle=current_block.get("vehicle", ""),
                raw_target=current_block.get("target", ""),
                raw_essential=current_block.get("essential", ""),
                raw_pending=current_block.get("pending", ""),
                source_stage=source_stage,
                available_invariants=available_invariants,
                strict=strict,
                validation_issues=validation_issues,
            )
            _record_outcome(current_block["id"], crit)
        current_block = None

    idx = 0
    auto_seq = 1
    while idx < len(lines):
        raw_line = lines[idx]
        stripped = raw_line.strip()

        if _PENDING_HEADING_RE.match(raw_line):
            _flush_block()
            table_headers = None
            in_pending_section = True
            idx += 1
            continue

        if in_pending_section:
            if not stripped:
                idx += 1
                continue
            if _ANY_HEADING_RE.match(raw_line) or stripped.startswith("---"):
                in_pending_section = False
            elif stripped.startswith(("- ", "* ", "+ ")):
                note = stripped[2:].strip()
                if not _is_placeholder_pending(note):
                    section_pending.append(note)
                idx += 1
                continue
            else:
                in_pending_section = False

        heading_crit = _HEADING_CRITERION_RE.match(raw_line)
        if heading_crit:
            _flush_block()
            table_headers = None
            crit_id = _strip_wrapping_code(heading_crit.group(1))
            _declare_id(crit_id)
            heading_title = (heading_crit.group(2) or "").strip()
            current_block = {
                "id": crit_id,
                "criterion": heading_title,
                "has_criterion_prefix": "",
                "is_heading_block": "1",
            }
            idx += 1
            continue

        if stripped.startswith("|") and stripped.endswith("|"):
            cells = [cell.strip() for cell in stripped.strip("|").split("|")]
            if all(re.fullmatch(r":?-{3,}:?", cell.replace(" ", "")) for cell in cells if cell):
                idx += 1
                continue
            lowered_cells = [cell.lower() for cell in cells]
            has_vehicle_header = any("veh" in col for col in lowered_cells)
            has_criterion_header = any("criteri" in col for col in lowered_cells)
            if has_vehicle_header and has_criterion_header:
                _flush_block()
                table_headers = lowered_cells
                idx += 1
                continue
            if table_headers is not None and len(cells) == len(table_headers):
                row_map = dict(zip(table_headers, cells, strict=True))
                crit_text = ""
                crit_id = ""
                raw_veh = ""
                raw_target = ""
                raw_ess = ""
                raw_pend = ""
                for key, val in row_map.items():
                    if key in {"id", "ca"}:
                        crit_id = _strip_wrapping_code(val)
                    elif "criteri" in key:
                        crit_text = val.strip()
                    elif "veh" in key:
                        raw_veh = val.strip()
                    elif "objetivo" in key or "target" in key or "evidencia" in key:
                        raw_target = val.strip()
                    elif "esencial" in key or "essential" in key:
                        raw_ess = val.strip()
                    elif "pendiente" in key or "pending" in key:
                        raw_pend = val.strip()
                if crit_text or raw_veh:
                    if crit_id:
                        _declare_id(crit_id)
                    else:
                        crit_id = f"CA-{auto_seq}"
                        auto_seq += 1
                    crit = _build_criterion(
                        crit_id=crit_id,
                        criterion_text=crit_text,
                        raw_vehicle=raw_veh,
                        raw_target=raw_target,
                        raw_essential=raw_ess,
                        raw_pending=raw_pend,
                        source_stage=source_stage,
                        available_invariants=available_invariants,
                        strict=strict,
                        validation_issues=validation_issues,
                    )
                    _record_outcome(crit_id, crit)
                idx += 1
                continue
        else:
            table_headers = None

        crit_match = _CRITERION_LINE_RE.match(raw_line)
        if crit_match:
            crit_id = _strip_wrapping_code(
                next(
                    (
                        g
                        for g in (
                            crit_match.group(1),
                            crit_match.group(2),
                            crit_match.group(3),
                            crit_match.group(5),
                        )
                        if g
                    ),
                    "",
                )
            )
            bold_subtitle = (crit_match.group(4) or "").strip()
            remainder = (crit_match.group(6) or "").strip()
            criterion_text = remainder or bold_subtitle
            has_criterio_word = bool(re.match(r"^\s*(?:[-*+]|\d+\.)\s+Criterio\b", raw_line, re.I))
            is_pipe_line = "|" in remainder and bool(
                re.search(r"\b(?:veh[íi]culo|vehicle)\s*:", remainder, re.I)
            )
            if is_pipe_line:
                _flush_block()
                _declare_id(crit_id)
                parts = [p.strip() for p in remainder.split("|")]
                crit_text = parts[0]
                kv: dict[str, str] = {}
                for part in parts[1:]:
                    if ":" not in part:
                        continue
                    k, v = part.split(":", 1)
                    kv[k.strip().lower()] = v.strip()
                crit = _build_criterion(
                    crit_id=crit_id,
                    criterion_text=crit_text,
                    raw_vehicle=kv.get("vehículo") or kv.get("vehiculo") or kv.get("vehicle", ""),
                    raw_target=kv.get("objetivo") or kv.get("target") or kv.get("evidencia", ""),
                    raw_essential=kv.get("esencial") or kv.get("essential", ""),
                    raw_pending=kv.get("cobertura pendiente") or kv.get("pending coverage", ""),
                    source_stage=source_stage,
                    available_invariants=available_invariants,
                    strict=strict,
                    validation_issues=validation_issues,
                )
                _record_outcome(crit_id, crit)
                idx += 1
                continue

            if crit_id and (has_criterio_word or re.match(r"^[A-Za-z]{1,6}-\d+$", crit_id)):
                _flush_block()
                _declare_id(crit_id)
                current_block = {
                    "id": crit_id,
                    "criterion": criterion_text,
                    "has_criterion_prefix": "1" if has_criterio_word else "",
                }
                idx += 1
                continue

        if current_block is not None:
            kv_match = _KV_LINE_RE.match(raw_line)
            if kv_match:
                key = kv_match.group(1).lower()
                val = kv_match.group(2).strip()
                if key in {"criterio", "criterion"}:
                    current_block["criterion"] = val
                elif "veh" in key:
                    current_block["vehicle"] = val
                elif "esencial" in key or "essential" in key:
                    current_block["essential"] = val
                elif "objetivo" in key or "target" in key or "evidencia" in key:
                    current_block["target"] = val
                elif "pendiente" in key or "pending" in key:
                    current_block["pending"] = val
                idx += 1
                continue
            if _ANY_HEADING_RE.match(raw_line) or stripped.startswith("---"):
                _flush_block()
            elif not stripped and not current_block.get("is_heading_block"):
                _flush_block()

        idx += 1

    _flush_block()
    parsed_criteria = tuple(parsed_by_id[cid] for cid in parsed_order)
    final_pending = _finalize_pending_coverage(parsed_criteria, section_pending)
    return (
        CriteriaContract(
            criteria=parsed_criteria,
            pending_coverage=final_pending,
            validation_issues=_dedupe_preserve_order(validation_issues),
            source_stage=source_stage,
        ),
        tuple(declared_ids),
    )


def finalize_pending_coverage(
    criteria: Sequence[AcceptanceCriterion],
    section_pending: Sequence[str],
) -> tuple[str, ...]:
    """Complete pending coverage notes using the shared Markdown semantics."""
    return _finalize_pending_coverage(criteria, section_pending)


def extract_pending_coverage_section(
    text: str,
    *,
    include_prose: bool = False,
) -> tuple[str, ...]:
    """Read the pending coverage section, optionally including plain paragraphs."""
    if not text or not text.strip():
        return ()
    cleaned = strip_fenced_blocks(text)
    notes: list[str] = []
    in_section = False
    for raw_line in cleaned.splitlines():
        stripped = raw_line.strip()
        if _PENDING_HEADING_RE.match(raw_line):
            in_section = True
            continue
        if not in_section:
            continue
        if not stripped:
            continue
        if _ANY_HEADING_RE.match(raw_line) or stripped.startswith("---"):
            in_section = False
            continue
        if stripped.startswith(("- ", "* ", "+ ")):
            note = stripped[2:].strip()
        elif include_prose:
            note = stripped
        else:
            in_section = False
            continue
        if note and not _is_placeholder_pending(note):
            notes.append(note)
    return _dedupe_preserve_order(notes)


def extract_criteria_from_context_brief(
    context_brief: str,
    *,
    available_invariants: Collection[str] | None = None,
) -> CriteriaContract:
    """Parse criteria from a task context_brief, isolating Latest Structured Brief when present."""
    if not context_brief or not context_brief.strip():
        return CriteriaContract(source_stage="discovery")
    target_text = context_brief
    marker_idx = context_brief.find(_LATEST_BRIEF_MARKER)
    if marker_idx != -1:
        sliced = context_brief[marker_idx + len(_LATEST_BRIEF_MARKER) :]
        end_positions = [
            sliced.find(stop) for stop in _BRIEF_STOP_MARKERS if sliced.find(stop) != -1
        ]
        if end_positions:
            sliced = sliced[: min(end_positions)]
        target_text = sliced
    return parse_criteria_markdown(
        target_text,
        source_stage="discovery",
        available_invariants=available_invariants,
    )


def _note_targets_criterion_id(note: str, crit_id: str) -> bool:
    pattern = re.compile(
        rf"^(?:\*\*)?`?{re.escape(crit_id)}`?(?:\*\*)?(?:\s*[:·—–-]|\s|$)",
        re.IGNORECASE,
    )
    return bool(pattern.match(note.strip()))


_ISSUE_ID_PREFIX_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]{0,39}):")
_ISSUE_ID_LABEL_RE = re.compile(r"^El criterio ([A-Za-z0-9][A-Za-z0-9._-]{0,39})\b")


def criterion_ids_from_issues(issues: Sequence[str]) -> tuple[str, ...]:
    """Criterion IDs named by validation issues of an earlier contract."""
    found: list[str] = []
    for issue in issues:
        match = _ISSUE_ID_PREFIX_RE.match(issue) or _ISSUE_ID_LABEL_RE.match(issue)
        if match is not None and match.group(1) not in found:
            found.append(match.group(1))
    return tuple(found)


def _same_criterion_content(left: AcceptanceCriterion, right: AcceptanceCriterion) -> bool:
    return (
        left.criterion == right.criterion
        and left.vehicle_kind is right.vehicle_kind
        and left.vehicle_raw == right.vehicle_raw
        and left.invariant_id == right.invariant_id
        and left.target == right.target
        and left.essential == right.essential
        and left.pending_coverage == right.pending_coverage
    )


def _with_literal_target_required(
    kept: AcceptanceCriterion, *sources: AcceptanceCriterion
) -> AcceptanceCriterion:
    """Keep literal identity whenever any source requires it for the same objective."""
    if kept.target_literal or not any(
        source.target_literal and source.target == kept.target for source in sources
    ):
        return kept
    return replace(kept, target_literal=True)


def merge_criteria_contracts(
    base: CriteriaContract | None,
    incoming: CriteriaContract | None,
    *,
    same_stage: bool = False,
) -> CriteriaContract:
    """Merge criteria contracts, refining between stages or uniting simultaneous sources."""
    if base is None or not base.has_content:
        return incoming if incoming is not None else CriteriaContract()
    if incoming is None or not incoming.has_content:
        return base

    base_criteria = list(base.criteria)
    used_ids = {c.id for c in base_criteria} | {c.id for c in incoming.criteria}
    explicit_ids = {
        c.id for c in base_criteria if not c.auto_id
    } | {c.id for c in incoming.criteria if not c.auto_id}

    def _next_free_id() -> str:
        seq = 1
        while f"CA-{seq}" in used_ids:
            seq += 1
        new_id = f"CA-{seq}"
        used_ids.add(new_id)
        return new_id

    if same_stage:
        incoming_explicit = {c.id: c for c in incoming.criteria if not c.auto_id}
        for index, crit in enumerate(base_criteria):
            if not crit.auto_id or crit.id not in incoming_explicit:
                continue
            if _same_criterion_content(crit, incoming_explicit[crit.id]):
                continue
            base_criteria[index] = replace(crit, id=_next_free_id())

    dropped_base_auto_ids: set[str] = set()
    literal_sources_by_explicit: dict[str, list[AcceptanceCriterion]] = {}
    if same_stage:
        incoming_explicit_list = [c for c in incoming.criteria if not c.auto_id]
        kept_base: list[AcceptanceCriterion] = []
        for crit in base_criteria:
            if crit.auto_id:
                matches = [
                    incoming_crit
                    for incoming_crit in incoming_explicit_list
                    if _same_criterion_content(crit, incoming_crit)
                ]
                if matches:
                    dropped_base_auto_ids.add(crit.id)
                    for incoming_crit in matches:
                        literal_sources_by_explicit.setdefault(incoming_crit.id, []).append(
                            crit
                        )
                    continue
            kept_base.append(crit)
        base_criteria = kept_base

    base_original = {c.id: c for c in base_criteria}
    merged_by_id: dict[str, AcceptanceCriterion] = {c.id: c for c in base_criteria}
    order: list[str] = [c.id for c in base_criteria]
    resolved_ids: set[str] = set()
    replaced_old_pending: set[str] = set()
    superseded_pending_ids: set[str] = set()
    dropped_auto_ids: set[str] = set()
    conflict_skipped_ids: set[str] = set()
    conflict_issues: list[str] = []
    auto_matches: set[str] = set()
    for crit in incoming.criteria:
        if not crit.auto_id:
            continue
        for old in base_criteria:
            if _same_criterion_content(old, crit):
                auto_matches.add(old.id)
                break

    for crit in incoming.criteria:
        if crit.auto_id:
            matching_old = next(
                (old for old in base_criteria if _same_criterion_content(old, crit)),
                None,
            )
            if matching_old is not None:
                if matching_old.id in merged_by_id:
                    merged_by_id[matching_old.id] = _with_literal_target_required(
                        merged_by_id[matching_old.id], crit
                    )
                dropped_auto_ids.add(crit.id)
                continue
            if same_stage and (crit.id in merged_by_id or crit.id in explicit_ids):
                crit = replace(crit, id=_next_free_id())
        elif literal_sources := literal_sources_by_explicit.get(crit.id):
            crit = _with_literal_target_required(crit, *literal_sources)
        old_original = base_original.get(crit.id)
        if (
            not crit.auto_id
            and old_original is not None
            and (crit.id in auto_matches or same_stage)
            and not _same_criterion_content(old_original, crit)
        ):
            conflict_skipped_ids.add(crit.id)
            if old_original.id in merged_by_id:
                merged_by_id[old_original.id] = _with_literal_target_required(
                    merged_by_id[old_original.id], crit
                )
            if crit.id in auto_matches:
                conflict_issues.append(
                    f"{crit.id}: la planificación incluye un criterio distinto con ese "
                    "identificador junto al criterio sin identificador; se conserva el anterior."
                )
            else:
                stage_label = f" de la etapa {base.source_stage}" if base.source_stage else ""
                conflict_issues.append(
                    f"{crit.id}: hay un conflicto entre fuentes simultáneas{stage_label}; "
                    "se conserva el criterio anterior."
                )
            continue
        if not crit.auto_id:
            resolved_ids.add(crit.id)
        old = merged_by_id.get(crit.id)
        if old is not None:
            if old.pending_coverage.strip():
                replaced_old_pending.add(old.pending_coverage.strip())
            if old.vehicle_kind is VerificationVehicleKind.MANUAL_ONLY:
                synth = f"{old.id}: {old.criterion}".strip() if old.criterion else old.id
                replaced_old_pending.add(synth)
        if (
            crit.vehicle_kind is not VerificationVehicleKind.MANUAL_ONLY
            or bool(crit.pending_coverage.strip())
            or any(_note_targets_criterion_id(n, crit.id) for n in incoming.pending_coverage)
        ):
            superseded_pending_ids.add(crit.id)
        if crit.id not in merged_by_id:
            order.append(crit.id)
        merged_by_id[crit.id] = (
            crit if old is None else _with_literal_target_required(crit, old)
        )

    merged_criteria = tuple(merged_by_id[cid] for cid in order)

    surviving_base_issues = (
        list(base.validation_issues)
        if same_stage
        else [
            issue
            for issue in base.validation_issues
            if not any(issue.startswith(f"{cid}:") for cid in resolved_ids)
        ]
    )
    merged_issues = _dedupe_preserve_order(
        [*surviving_base_issues, *incoming.validation_issues, *conflict_issues]
    )

    surviving_base_pending = [
        note
        for note in base.pending_coverage
        if note.strip() not in replaced_old_pending
        and not any(
            _note_targets_criterion_id(note, cid)
            for cid in superseded_pending_ids | dropped_base_auto_ids
        )
    ]
    incoming_pending = [
        note
        for note in incoming.pending_coverage
        if not any(
            _note_targets_criterion_id(note, cid) for cid in dropped_auto_ids | conflict_skipped_ids
        )
    ]
    merged_pending = _finalize_pending_coverage(
        merged_criteria, [*surviving_base_pending, *incoming_pending]
    )

    return CriteriaContract(
        criteria=merged_criteria,
        pending_coverage=merged_pending,
        validation_issues=merged_issues,
        source_stage=incoming.source_stage or base.source_stage,
    )


def extract_criteria_from_worktree(
    worktree_path: Path,
    changed_files: Sequence[str],
    *,
    stage_id: str = "",
    available_invariants: Collection[str] | None = None,
) -> CriteriaContract | None:
    """Read criteria only from changed `specs/**/spec.md` files within the candidate worktree."""
    root = worktree_path.resolve()
    combined: CriteriaContract | None = None
    for rel_path in changed_files:
        normalized = rel_path.strip().replace("\\", "/")
        if not normalized or normalized.startswith("/") or ".." in Path(normalized).parts:
            continue
        if not (normalized.startswith("specs/") and normalized.endswith("/spec.md")):
            continue
        candidate = (root / normalized).resolve()
        try:
            candidate.relative_to(root)
        except ValueError:
            continue
        if not candidate.is_file():
            continue
        try:
            content = candidate.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        parsed = parse_criteria_markdown(
            content,
            source_stage=stage_id,
            available_invariants=available_invariants,
        )
        if parsed.has_content:
            combined = merge_criteria_contracts(combined, parsed, same_stage=True)
    return combined


def format_discovery_invariants_context(
    scenarios: Sequence[AcceptanceScenario],
    *,
    include_variant: bool = False,
) -> str:
    """Format registered AcceptanceConfig scenarios and the closed vehicle rules for prompts."""
    variant_note = (
        " (or under a `Criteria Verification Contract` heading with a fenced ```yaml block "
        "rooted at `contrato:`)"
        if include_variant
        else ""
    )
    lines = [
        "Criteria Verification Contract (0 extra LLM calls):",
        "- Closed vehicle vocabulary ONLY: existing-test | new-seam-test | "
        "invariant:<id> | visual-check | manual-only.",
        "- Mark essential criteria (`esencial: sí|no`). Only use `manual-only` when no automated "
        "test/invariant/visual check is possible, and explain why under "
        "`Registro de Cobertura Pendiente` (essential `manual-only` vetoes `auto_merge`).",
        "- Write each criterion as an entry of `criterios` in a fenced ```contrato block"
        f"{variant_note}: `texto` is the observable outcome, `prueba` one vehicle "
        "and `objetivo` its exact test target when one is required.",
        "- For pytest, `objetivo` names the exact test (`tests/test_x.py::test_name`), also when "
        "it does not exist yet: the builder creates it with that name, and its own result is "
        "reported. A file alone proves nothing.",
        "- For Vitest and Playwright it is `web/x.test.ts::group > full title`, with the path from "
        "the root of the repository. Quote it in the `contrato` block.",
        "- For `visual-check`, write the canonical explicit objective in `objetivo`: "
        "`capture:<slug>` or up to two comma-separated `capture:<slug-a>,capture:<slug-b>` "
        "(slug `[a-z0-9][a-z0-9-]{0,63}`). Capture datos sintéticos (synthetic data) with "
        "`captureMobileEvidence(page, 'slug')`. Historical free objectives, `[capture:<slug>]`, "
        "commands and `.spec.ts` paths stay accepted; bracketed tags in title/summary request "
        "captures without creating contractual links.",
    ]
    if not scenarios:
        lines.append(
            "- Registered external invariants: No external invariants configured in this repo "
            "(do NOT invent `invariant:<id>`)."
        )
    else:
        lines.append("- Registered external invariants (`invariant:<id>` allowed IDs):")
        for scenario in scenarios:
            tag = f" [trigger tag: [eval:{scenario.id}]]" if scenario.on_request else " [default]"
            lines.append(f"  - `invariant:{scenario.id}`{tag}: {scenario.criterion}")
    return "\n".join(lines)


def format_criteria_prompt_context(
    contract: CriteriaContract,
    *,
    auditor: bool = False,
    stage_role: str = "planner",
) -> str:
    """Render structured CriteriaContract deterministically for stage prompts."""
    if not contract.has_content:
        return ""
    header = (
        "Criteria Verification Contract (Auditor Contrast — check assertions & coverage):"
        if auditor
        else f"Criteria Verification Contract (from {contract.source_stage or stage_role}):"
    )
    lines = [header]
    if not auditor and stage_role in {"builder", "worker"}:
        lines.append(
            "Respect the exact test identifiers listed below in `target`/`objetivo`; create "
            "tests with those exact names and do not rename or substitute them."
        )
        lines.append(
            "For `visual-check`, honor the canonical objective `capture:<slug>` or "
            "`capture:<slug-a>,capture:<slug-b>` with `captureMobileEvidence(page, 'slug')` and "
            "datos sintéticos (synthetic data). `[capture:<slug>]` tags in title or summary "
            "remain compatible capture requests."
        )
    for item in contract.criteria:
        ess_label = "essential" if item.essential else "non-essential"
        target_part = f" target={item.target}" if item.target else ""
        lines.append(
            f"- {item.id} [{item.vehicle_raw}{target_part}] ({ess_label}): {item.criterion}"
        )
    if contract.pending_coverage:
        lines.append("Registro de Cobertura Pendiente:")
        for note in contract.pending_coverage:
            lines.append(f"  - {note}")
    if contract.validation_issues:
        lines.append("Criteria Validation Issues:")
        for issue in contract.validation_issues:
            lines.append(f"  - {issue}")
    if contract.auto_merge_veto_reason:
        lines.append(f"Gate Note: auto-merge vetoed ({contract.auto_merge_veto_reason}).")
    return "\n".join(lines)


_BACKTICK_SPAN_RE = re.compile(r"`([^`\n]+)`")
_PKG_MANAGERS = frozenset({"npm", "pnpm", "yarn"})
_KNOWN_STANDALONE_CLIS = frozenset(
    {"pytest", "ruff", "vitest", "playwright", "mypy", "bandit", "eslint", "tsc", "jest"}
)
_SCRIPT_ALIASES: dict[str, str] = {
    "test": "vitest",
    "test:e2e": "playwright",
    "lint": "eslint",
    "typecheck": "tsc",
}


def _split_shell_segments(command: str) -> list[str]:
    return [seg.strip() for seg in re.split(r"\s*(?:&&|\|\||;)\s*", command) if seg.strip()]


def _extract_segment_capabilities(segment: str) -> list[tuple[str, str]]:
    """Extract canonical (capability_key, display_cmd) pairs from one command segment."""
    try:
        tokens = shlex.split(segment)
    except ValueError:
        tokens = segment.split()
    idx = 0
    if tokens and tokens[0] == "env":
        idx += 1
    while idx < len(tokens) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", tokens[idx]):
        idx += 1
    if idx >= len(tokens):
        return []
    tokens = tokens[idx:]
    exe = PurePosixPath(tokens[0].replace("\\", "/")).name.lower()

    if exe.startswith("python") and len(tokens) >= 3 and tokens[1] == "-m":
        mod = tokens[2].lower()
        if mod in _KNOWN_STANDALONE_CLIS:
            return [(mod, segment)]
        return []

    if exe in _PKG_MANAGERS:
        # e.g. npm --prefix web run check:tokens | pnpm test
        run_idx = next((i for i, tok in enumerate(tokens[1:], 1) if tok == "run"), None)
        if run_idx is not None and run_idx + 1 < len(tokens):
            script = tokens[run_idx + 1].lower()
            caps = [(f"npm:{script}", segment)]
            if script in _SCRIPT_ALIASES:
                caps.append((_SCRIPT_ALIASES[script], segment))
            return caps
        if len(tokens) >= 2 and tokens[1].lower() in {"test", "t"}:
            return [("npm:test", segment), ("vitest", segment)]
        return []

    if exe == "npx" and len(tokens) >= 2:
        tool = tokens[1].lower()
        if tool in _KNOWN_STANDALONE_CLIS:
            return [(tool, segment)]
        return []

    if exe == "compass" and len(tokens) >= 2 and tokens[1].lower() == "check":
        return [("compass:check", segment)]

    if exe in {"cargo", "go"} and len(tokens) >= 2 and tokens[1].lower() == "test":
        return [(f"{exe}:test", segment)]

    if exe in _KNOWN_STANDALONE_CLIS:
        reverse_script = {v: f"npm:{k}" for k, v in _SCRIPT_ALIASES.items()}.get(exe)
        caps = [(exe, segment)]
        if reverse_script:
            caps.append((reverse_script, segment))
        return caps

    return []


def _collect_configured_command_strings(
    command_config: VerificationCommands,
    stage_commands: Sequence[str] | None,
) -> list[str]:
    entries = (
        ["test_cmd", "lint_cmd", "extra_checks", "e2e_cmd"]
        if stage_commands is None
        else list(stage_commands)
    )
    resolved: list[str] = []
    for entry in entries:
        alias = entry.strip()
        if not alias:
            continue
        if alias == "extra_checks":
            for extra in command_config.extra_checks:
                cleaned = extra.strip()
                if cleaned and cleaned.upper() != "N/A":
                    resolved.append(cleaned)
            continue
        attr_val = {
            "test_cmd": command_config.test_cmd,
            "lint_cmd": command_config.lint_cmd,
            "e2e_cmd": command_config.e2e_cmd,
            "worktree_setup_cmd": command_config.worktree_setup_cmd,
        }.get(alias, alias)
        cleaned = str(attr_val).strip()
        if cleaned and cleaned.upper() != "N/A":
            resolved.append(cleaned)
    return resolved


def audit_criteria_command_coverage(
    contract: CriteriaContract,
    command_config: VerificationCommands,
    stage_commands: Sequence[str] | None = None,
) -> CriteriaContract:
    """Validate deterministically that commands cited by essential criteria are configured."""
    if not contract.has_content:
        return contract

    configured_cmds = _collect_configured_command_strings(command_config, stage_commands)
    covered_keys: set[str] = set()
    for cmd_str in configured_cmds:
        for seg in _split_shell_segments(cmd_str):
            for cap_key, _disp in _extract_segment_capabilities(seg):
                covered_keys.add(cap_key)

    extra_issues: list[str] = []
    for crit in contract.criteria:
        if not crit.essential or crit.vehicle_kind is VerificationVehicleKind.MANUAL_ONLY:
            continue
        spans = _BACKTICK_SPAN_RE.findall(crit.criterion or "")
        spans.extend(_BACKTICK_SPAN_RE.findall(crit.target or ""))
        if crit.target and "`" not in crit.target:
            spans.extend(part.strip() for part in crit.target.split(",") if part.strip())

        for span in spans:
            for seg in _split_shell_segments(span):
                caps = _extract_segment_capabilities(seg)
                if not caps:
                    continue
                if not any(cap_key in covered_keys for cap_key, _ in caps):
                    extra_issues.append(
                        f"{crit.id}: command '{seg}' required by essential criterion is not "
                        "configured in deterministic verification commands."
                    )

    if not extra_issues:
        return contract
    merged_issues = _dedupe_preserve_order([*contract.validation_issues, *extra_issues])
    return CriteriaContract(
        criteria=contract.criteria,
        pending_coverage=contract.pending_coverage,
        validation_issues=merged_issues,
        source_stage=contract.source_stage,
    )
