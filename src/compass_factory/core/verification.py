"""Pure domain verification evidence, anti-gaming detection, and formatting helpers."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Sequence
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import Any

from compass_factory.core.acceptance import format_feedback
from compass_factory.core.models import (
    AcceptanceCriterion,
    AcceptanceReceipt,
    AcceptanceResult,
    BaseRedReceipt,
    BaseRedStatus,
    CheckEvidenceItem,
    CommandCheckResult,
    CriteriaContract,
    EvidenceArtifact,
    FileDiffDetail,
    OperationalContextReceipt,
    RiskLevel,
    TamperingReport,
    VerificationEvidence,
    VerificationVehicleKind,
    WorktreeSnapshot,
)

_TEST_DIR_NAMES: frozenset[str] = frozenset({"tests", "test", "__tests__", "e2e"})
_DOC_EXTENSIONS: frozenset[str] = frozenset(
    {".md", ".txt", ".rst", ".adoc", ".json", ".yaml", ".yml"}
)
_CHECK_CONFIG_EXACT: frozenset[str] = frozenset(
    {"pytest.ini", "ruff.toml", ".ruff.toml", "mypy.ini", ".flake8"}
)
_CHECK_CONFIG_PREFIXES: tuple[str, ...] = (
    "vitest.config.",
    "jest.config.",
    "playwright.config.",
    "e2e.config.",
)
_SKIP_MARKER_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("@pytest.mark.skipif", re.compile(r"@pytest\.mark\.skipif\b")),
    ("@pytest.mark.skip", re.compile(r"@pytest\.mark\.skip\b")),
    ("@pytest.mark.xfail", re.compile(r"@pytest\.mark\.xfail\b")),
    ("pytest.skip(", re.compile(r"(?<![A-Za-z0-9_])pytest\.skip\s*\(")),
    ("pytest.xfail(", re.compile(r"(?<![A-Za-z0-9_])pytest\.xfail\s*\(")),
    ("unittest.skip", re.compile(r"(?<![A-Za-z0-9_])unittest\.skip(?:\b|\s*\()")),
    ("test.skip(", re.compile(r"(?<![A-Za-z0-9_])test\.skip\s*\(")),
    ("it.skip(", re.compile(r"(?<![A-Za-z0-9_])it\.skip\s*\(")),
    ("describe.skip(", re.compile(r"(?<![A-Za-z0-9_])describe\.skip\s*\(")),
    ("xit(", re.compile(r"(?<![A-Za-z0-9_])xit\s*\(")),
    ("xtest(", re.compile(r"(?<![A-Za-z0-9_])xtest\s*\(")),
)
_ERROR_EXCERPT_LIMIT = 500


def _normalize_rel_path(path: str) -> str:
    """Normalize a repository-relative path using POSIX forward slashes."""
    cleaned = path.replace("\\", "/").strip()
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned


def is_test_path(path: str) -> bool:
    """Return True when path refers to a test source file (excluding pure docs/specs)."""
    norm = _normalize_rel_path(path)
    if not norm:
        return False
    posix = PurePosixPath(norm)
    suffix = posix.suffix.lower()
    if suffix in _DOC_EXTENSIONS:
        return False

    name_lower = posix.name.lower()
    stem_lower = posix.stem.lower()
    if name_lower.startswith("test_") or stem_lower.endswith("_test"):
        return True
    if ".test." in name_lower or ".spec." in name_lower:
        return True
    if name_lower == "conftest.py":
        return True

    parent_parts = [part.lower() for part in posix.parts[:-1]]
    return any(part in _TEST_DIR_NAMES for part in parent_parts)


def is_check_config_path(path: str) -> bool:
    """Return True for dedicated test/lint/e2e configuration files (excluding pyproject.toml)."""
    norm = _normalize_rel_path(path)
    if not norm:
        return False
    name_lower = PurePosixPath(norm).name.lower()
    if name_lower == "pyproject.toml":
        return False
    if name_lower in _CHECK_CONFIG_EXACT:
        return True
    return any(name_lower.startswith(prefix) for prefix in _CHECK_CONFIG_PREFIXES)


def _find_skip_markers(lines: Sequence[str]) -> list[str]:
    """Return unique skip/xfail markers detected in added content lines."""
    found: list[str] = []
    seen: set[str] = set()
    for line in lines:
        if not line.strip():
            continue
        for label, pattern in _SKIP_MARKER_PATTERNS:
            if label not in seen and pattern.search(line):
                seen.add(label)
                found.append(label)
    return found


def analyze_test_tampering(diff_details: Sequence[FileDiffDetail]) -> TamperingReport:
    """Deterministically inspect diff details for test/check tampering without blocking TDD."""
    deleted_test_files: list[str] = []
    modified_test_files: list[str] = []
    added_skip_markers: list[str] = []
    modified_check_configs: list[str] = []
    reasons: list[str] = []

    for detail in diff_details:
        norm_path = _normalize_rel_path(detail.path)
        if not norm_path:
            continue
        status = detail.status.strip().upper()

        if is_check_config_path(norm_path) and status in {"A", "??", "M", "D", "R", "T"}:
            modified_check_configs.append(norm_path)
            if status == "D":
                action = "deleted"
            elif status in {"A", "??"}:
                action = "added"
            else:
                action = "modified"
            reasons.append(f"{action} check config: {norm_path}")
            continue

        if not is_test_path(norm_path):
            continue

        if status == "D":
            deleted_test_files.append(norm_path)
            reasons.append(f"deleted test file: {norm_path}")
            continue

        if status not in {"A", "??"} and detail.deleted_lines > 0:
            modified_test_files.append(norm_path)
            reasons.append(
                f"destructive edit in pre-existing test file: {norm_path} "
                f"(-{detail.deleted_lines} lines)"
            )

        for marker in _find_skip_markers(detail.added_content_lines):
            added_skip_markers.append(f"{norm_path}:{marker}")
            reasons.append(f"added skip/xfail marker '{marker}' in {norm_path}")

    return TamperingReport(
        flagged=bool(reasons),
        deleted_test_files=tuple(deleted_test_files),
        modified_test_files=tuple(modified_test_files),
        added_skip_markers=tuple(added_skip_markers),
        modified_check_configs=tuple(modified_check_configs),
        reasons=tuple(reasons),
    )


def _extract_error_excerpt(item: CommandCheckResult) -> str | None:
    """Extract a bounded error excerpt from a failed CommandCheckResult."""
    if item.passed:
        return None
    raw = item.stderr.strip() or item.stdout.strip()
    if not raw:
        return None
    if len(raw) <= _ERROR_EXCERPT_LIMIT:
        return raw
    return f"...{raw[-_ERROR_EXCERPT_LIMIT:]}"


def build_verification_evidence(
    *,
    stage_id: str,
    checks: Sequence[CommandCheckResult | CheckEvidenceItem] = (),
    tampering: TamperingReport | None = None,
    risk_level: RiskLevel | None = None,
    triggered_risk_rules: Sequence[str] = (),
    exception_summary: str | None = None,
    artifacts: Sequence[EvidenceArtifact] = (),
    recorded_at: str | None = None,
    acceptance: AcceptanceReceipt | None = None,
    operational_context: OperationalContextReceipt | None = None,
    criteria: CriteriaContract | None = None,
    base_red: BaseRedReceipt | None = None,
) -> VerificationEvidence:
    """Construct a VerificationEvidence record from check outcomes and tampering analysis."""
    normalized_checks: list[CheckEvidenceItem] = []
    for item in checks:
        if isinstance(item, CheckEvidenceItem):
            normalized_checks.append(item)
        else:
            normalized_checks.append(
                CheckEvidenceItem(
                    command=item.command,
                    passed=item.passed,
                    exit_code=item.exit_code,
                    duration_sec=item.duration_sec,
                    error_excerpt=_extract_error_excerpt(item),
                )
            )
    check_tuple = tuple(normalized_checks)
    all_passed = all(c.passed for c in check_tuple)
    return VerificationEvidence(
        stage_id=stage_id,
        checks=check_tuple,
        all_checks_passed=all_passed,
        tampering=tampering or TamperingReport(flagged=False),
        risk_level=risk_level,
        triggered_risk_rules=tuple(triggered_risk_rules),
        exception_summary=exception_summary,
        artifacts=tuple(artifacts),
        recorded_at=recorded_at or datetime.now(UTC).isoformat(),
        acceptance=acceptance,
        operational_context=operational_context,
        criteria=criteria,
        base_red=base_red,
    )


def _tampering_to_dict(tampering: TamperingReport) -> dict[str, Any]:
    return {
        "flagged": tampering.flagged,
        "deleted_test_files": list(tampering.deleted_test_files),
        "modified_test_files": list(tampering.modified_test_files),
        "added_skip_markers": list(tampering.added_skip_markers),
        "modified_check_configs": list(tampering.modified_check_configs),
        "reasons": list(tampering.reasons),
    }


def verification_evidence_to_dict(evidence: VerificationEvidence) -> dict[str, Any]:
    """Convert VerificationEvidence into a JSON-ready dictionary."""
    result = {
        "stage_id": evidence.stage_id,
        "checks": [
            {
                "command": item.command,
                "passed": item.passed,
                "exit_code": item.exit_code,
                "duration_sec": item.duration_sec,
                "error_excerpt": item.error_excerpt,
            }
            for item in evidence.checks
        ],
        "all_checks_passed": evidence.all_checks_passed,
        "tampering": _tampering_to_dict(evidence.tampering),
        "risk_level": evidence.risk_level.value if evidence.risk_level is not None else None,
        "triggered_risk_rules": list(evidence.triggered_risk_rules),
        "exception_summary": evidence.exception_summary,
        "artifacts": [asdict(art) for art in evidence.artifacts],
        "candidate_digest": evidence.candidate_digest,
        "attempt": evidence.attempt,
        "evidence_stale": evidence.evidence_stale,
        "missing_captures": list(evidence.missing_captures),
        "recorded_at": evidence.recorded_at,
    }
    if evidence.acceptance is not None:
        acceptance = asdict(evidence.acceptance)
        acceptance["results"] = list(acceptance["results"])
        result["acceptance"] = acceptance
    if evidence.operational_context is not None:
        ops = evidence.operational_context
        result["operational_context"] = {
            "environment": ops.environment,
            "selected_sheets": list(ops.selected_sheets),
            "sources": list(ops.sources),
            "facts_count": ops.facts_count,
            "issues": list(ops.issues),
            "omissions": list(ops.omissions),
            "redactions_applied": ops.redactions_applied,
            "fingerprint": ops.fingerprint,
            "resolved_at": ops.resolved_at,
        }
    if evidence.criteria is not None:
        contract = evidence.criteria
        result["criteria"] = {
            "criteria": [
                {
                    "id": item.id,
                    "criterion": item.criterion,
                    "vehicle_kind": item.vehicle_kind.value,
                    "vehicle_raw": item.vehicle_raw,
                    "invariant_id": item.invariant_id,
                    "target": item.target,
                    "essential": item.essential,
                    "pending_coverage": item.pending_coverage,
                    "source_stage": item.source_stage,
                }
                for item in contract.criteria
            ],
            "pending_coverage": list(contract.pending_coverage),
            "validation_issues": list(contract.validation_issues),
            "source_stage": contract.source_stage,
            "has_essential_manual_only": contract.has_essential_manual_only,
        }
    if evidence.base_red is not None:
        br = evidence.base_red
        result["base_red"] = {
            "mode": br.mode,
            "status": br.status.value,
            "base_ref": br.base_ref,
            "test_files": list(br.test_files),
            "command": br.command,
            "base_exit_code": br.base_exit_code,
            "candidate_passed": br.candidate_passed,
            "duration_sec": br.duration_sec,
            "reason": br.reason,
            "error_excerpt": br.error_excerpt,
        }
    return result


def serialize_verification_evidence(evidence: VerificationEvidence) -> str:
    """Serialize VerificationEvidence to JSON."""
    return json.dumps(verification_evidence_to_dict(evidence), ensure_ascii=False)


def _as_str_tuple(raw: Any) -> tuple[str, ...]:
    if not isinstance(raw, list):
        return ()
    return tuple(str(item) for item in raw if item is not None)


def _safe_str(value: Any) -> str:
    return "" if value is None else str(value)


def _deserialize_acceptance(raw: Any) -> AcceptanceReceipt | None:
    if not isinstance(raw, dict):
        return None
    mode, status, fingerprint = raw.get("mode"), raw.get("status"), raw.get("fingerprint")
    candidate, results = raw.get("candidate", ""), raw.get("results")
    if (
        mode not in ("shadow", "enforce")
        or status not in ("pass", "fail", "error")
        or not isinstance(fingerprint, str)
        or not isinstance(candidate, str)
        or not isinstance(results, list)
    ):
        return None
    entries = []
    for item in results:
        if not isinstance(item, dict):
            return None
        scenario_id = item.get("id")
        criterion, state, reason = item.get("criterion"), item.get("status"), item.get("reason")
        duration = item.get("duration_sec")
        if (
            not isinstance(scenario_id, str)
            or not isinstance(criterion, str)
            or state not in ("pass", "fail", "error")
            or not isinstance(reason, str)
            or type(duration) not in (int, float)
            or not math.isfinite(duration)
            or duration < 0
        ):
            return None
        entries.append(AcceptanceResult(scenario_id, criterion, state, duration, reason))
    return AcceptanceReceipt(mode, status, fingerprint, tuple(entries), candidate)


def _deserialize_operational_context(raw: Any) -> OperationalContextReceipt | None:
    if not isinstance(raw, dict):
        return None
    raw_env = raw.get("environment")
    environment = str(raw_env) if isinstance(raw_env, str) and raw_env.strip() else None
    facts_count = raw.get("facts_count", 0)
    redactions = raw.get("redactions_applied", 0)
    if type(facts_count) is not int or facts_count < 0:
        facts_count = 0
    if type(redactions) is not int or redactions < 0:
        redactions = 0
    return OperationalContextReceipt(
        environment=environment,
        selected_sheets=_as_str_tuple(raw.get("selected_sheets")),
        sources=_as_str_tuple(raw.get("sources")),
        facts_count=facts_count,
        issues=_as_str_tuple(raw.get("issues")),
        omissions=_as_str_tuple(raw.get("omissions")),
        redactions_applied=redactions,
        fingerprint=str(raw.get("fingerprint", "")),
        resolved_at=str(raw.get("resolved_at", "")),
    )


def _deserialize_criteria_contract(raw: Any) -> CriteriaContract | None:
    if not isinstance(raw, dict):
        return None
    items: list[AcceptanceCriterion] = []
    raw_criteria = raw.get("criteria")
    if isinstance(raw_criteria, list):
        for entry in raw_criteria:
            if not isinstance(entry, dict):
                continue
            raw_kind = entry.get("vehicle_kind")
            try:
                kind = VerificationVehicleKind(str(raw_kind))
            except ValueError:
                continue
            crit_id = _safe_str(entry.get("id")).strip()
            if not crit_id:
                continue
            vehicle_raw = _safe_str(entry.get("vehicle_raw")).strip() or kind.value
            raw_inv = entry.get("invariant_id")
            inv_id = str(raw_inv) if isinstance(raw_inv, str) and raw_inv.strip() else None
            raw_essential = entry.get("essential")
            items.append(
                AcceptanceCriterion(
                    id=crit_id,
                    criterion=_safe_str(entry.get("criterion")),
                    vehicle_kind=kind,
                    vehicle_raw=vehicle_raw,
                    invariant_id=inv_id,
                    target=_safe_str(entry.get("target")),
                    essential=True if raw_essential is None else bool(raw_essential),
                    pending_coverage=_safe_str(entry.get("pending_coverage")),
                    source_stage=_safe_str(entry.get("source_stage")),
                )
            )
    return CriteriaContract(
        criteria=tuple(items),
        pending_coverage=_as_str_tuple(raw.get("pending_coverage")),
        validation_issues=_as_str_tuple(raw.get("validation_issues")),
        source_stage=_safe_str(raw.get("source_stage")),
    )


def _deserialize_base_red(raw: Any) -> BaseRedReceipt | None:
    if not isinstance(raw, dict):
        return None
    raw_status = raw.get("status")
    try:
        status = BaseRedStatus(str(raw_status))
    except ValueError:
        return None
    mode = _safe_str(raw.get("mode", "shadow")).strip() or "shadow"
    raw_exit = raw.get("base_exit_code")
    base_exit_code = raw_exit if type(raw_exit) is int else None
    raw_cand = raw.get("candidate_passed")
    candidate_passed = raw_cand if type(raw_cand) is bool else None
    raw_dur = raw.get("duration_sec", 0.0)
    duration_sec = (
        float(raw_dur)
        if type(raw_dur) in (int, float) and math.isfinite(raw_dur) and raw_dur >= 0
        else 0.0
    )
    raw_excerpt = raw.get("error_excerpt")
    error_excerpt = str(raw_excerpt) if isinstance(raw_excerpt, str) and raw_excerpt else None
    return BaseRedReceipt(
        mode=mode,
        status=status,
        base_ref=_safe_str(raw.get("base_ref")),
        test_files=_as_str_tuple(raw.get("test_files")),
        command=_safe_str(raw.get("command")),
        base_exit_code=base_exit_code,
        candidate_passed=candidate_passed,
        duration_sec=duration_sec,
        reason=_safe_str(raw.get("reason")),
        error_excerpt=error_excerpt,
    )


def deserialize_verification_evidence(raw_json: str | None) -> VerificationEvidence | None:
    """Deserialize VerificationEvidence from JSON, returning None on missing or corrupt input."""
    if raw_json is None or not raw_json.strip():
        return None
    try:
        data = json.loads(raw_json)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None

    checks: list[CheckEvidenceItem] = []
    raw_checks = data.get("checks")
    if isinstance(raw_checks, list):
        for entry in raw_checks:
            if not isinstance(entry, dict):
                continue
            checks.append(
                CheckEvidenceItem(
                    command=str(entry.get("command", "")),
                    passed=bool(entry.get("passed", False)),
                    exit_code=int(entry.get("exit_code", 1)),
                    duration_sec=float(entry.get("duration_sec", 0.0)),
                    error_excerpt=(
                        str(entry["error_excerpt"])
                        if entry.get("error_excerpt") is not None
                        else None
                    ),
                )
            )

    raw_tampering = data.get("tampering")
    if isinstance(raw_tampering, dict):
        tampering = TamperingReport(
            flagged=bool(raw_tampering.get("flagged", False)),
            deleted_test_files=_as_str_tuple(raw_tampering.get("deleted_test_files")),
            modified_test_files=_as_str_tuple(raw_tampering.get("modified_test_files")),
            added_skip_markers=_as_str_tuple(raw_tampering.get("added_skip_markers")),
            modified_check_configs=_as_str_tuple(raw_tampering.get("modified_check_configs")),
            reasons=_as_str_tuple(raw_tampering.get("reasons")),
        )
    else:
        tampering = TamperingReport(flagged=False)

    raw_risk = data.get("risk_level")
    risk_level: RiskLevel | None = None
    if isinstance(raw_risk, str) and raw_risk:
        try:
            risk_level = RiskLevel(raw_risk)
        except ValueError:
            risk_level = None

    artifacts: list[EvidenceArtifact] = []
    raw_artifacts = data.get("artifacts")
    if isinstance(raw_artifacts, list):
        for entry in raw_artifacts:
            if not isinstance(entry, dict):
                continue
            artifacts.append(
                EvidenceArtifact(
                    path=str(entry.get("path", "")),
                    sha256=entry.get("sha256"),
                    stage_id=entry.get("stage_id"),
                    attempt=entry.get("attempt"),
                    build_digest=entry.get("build_digest"),
                    diagnostic=bool(entry.get("diagnostic")),
                    kind=str(entry.get("kind", "")),
                    mime_type=(
                        str(entry["mime_type"]) if entry.get("mime_type") is not None else None
                    ),
                    size_bytes=(
                        int(entry["size_bytes"]) if entry.get("size_bytes") is not None else None
                    ),
                )
            )

    return VerificationEvidence(
        stage_id=str(data.get("stage_id", "")),
        checks=tuple(checks),
        all_checks_passed=bool(data.get("all_checks_passed", all(c.passed for c in checks))),
        tampering=tampering,
        risk_level=risk_level,
        triggered_risk_rules=_as_str_tuple(data.get("triggered_risk_rules")),
        exception_summary=(
            str(data["exception_summary"]) if data.get("exception_summary") is not None else None
        ),
        artifacts=tuple(artifacts),
        recorded_at=str(data.get("recorded_at", "")),
        acceptance=_deserialize_acceptance(data.get("acceptance")),
        candidate_digest=data.get("candidate_digest"),
        attempt=data.get("attempt"),
        evidence_stale=bool(data.get("evidence_stale")),
        missing_captures=_as_str_tuple(data.get("missing_captures")),
        operational_context=_deserialize_operational_context(data.get("operational_context")),
        criteria=_deserialize_criteria_contract(data.get("criteria")),
        base_red=_deserialize_base_red(data.get("base_red")),
    )


def format_auditor_verification_context(
    evidence: VerificationEvidence | None,
    tampering: TamperingReport | None = None,
) -> str:
    """Format deterministic check evidence, anti-gaming flags, and Skeptic rule for Auditor."""
    effective_tampering = tampering or (
        evidence.tampering if evidence is not None else TamperingReport(flagged=False)
    )
    lines = ["Verification & Evidence Context:"]
    if evidence is not None and evidence.checks:
        lines.append(f"Executed Checks (stage: {evidence.stage_id}):")
        for check in evidence.checks:
            status_label = "PASS" if check.passed else "FAIL"
            lines.append(
                f"- [{status_label}] `{check.command}` "
                f"(exit_code={check.exit_code}, duration={check.duration_sec:.2f}s)"
            )
            if check.error_excerpt:
                lines.append(f"  excerpt: {check.error_excerpt}")
    else:
        lines.append("Executed Checks: none recorded yet.")

    if evidence and evidence.evidence_stale:
        lines.append("Stale receipt. The checked candidate or attempt changed.")
    if evidence and evidence.missing_captures:
        lines.append("Missing requested captures: " + ", ".join(evidence.missing_captures))
    if evidence and evidence.acceptance and evidence.acceptance.mode == "enforce":
        lines.append(format_feedback(evidence.acceptance))
    if evidence and evidence.base_red is not None:
        br = evidence.base_red
        lines.append(
            f"Base-Red ({br.mode}): status={br.status.value}, base_ref={br.base_ref or 'HEAD'}, "
            f"test_files={len(br.test_files)}, reason={br.reason or 'n/a'}"
        )

    if effective_tampering.flagged:
        lines.append("Anti-Gaming Diff Inspection: FLAGGED")
        for reason in effective_tampering.reasons:
            lines.append(f"- ALERT: {reason}")
    else:
        lines.append("Anti-Gaming Diff Inspection: CLEAN")

    lines.append(
        "Skeptic Rule: Verify that any claims in docs/, handoff.md, tasks.md, or the Builder's "
        "summary match the actual git diff and the deterministic check evidence above; never "
        "accept unverified pass claims or unaddressed test tampering."
    )
    return "\n".join(lines)


def format_consolidate_verification_context(
    evidence: VerificationEvidence | None,
    *,
    backlog_source_key: str | None = None,
    backlog_item_title: str | None = None,
) -> str:
    """Format a compact verification + backlog sync context for the consolidate stage."""
    lines = [
        "Consolidation Verification Context:",
        f"Summary: {format_evidence_compact_summary(evidence)}",
    ]
    if evidence is not None and evidence.checks:
        lines.append(f"Executed Checks (stage: {evidence.stage_id}):")
        for check in evidence.checks:
            status_label = "PASS" if check.passed else "FAIL"
            lines.append(
                f"- [{status_label}] `{check.command}` "
                f"(exit_code={check.exit_code}, duration={check.duration_sec:.2f}s)"
            )
    else:
        lines.append("Executed Checks: none recorded yet.")

    if evidence is not None and evidence.evidence_stale:
        lines.append("Warning: Verification receipt is marked stale.")

    lines.append(
        "Handoff Rule: Write docs/brain/handoff.md (<= 30 lines) reflecting this change as already "
        "delivered/completed based strictly on the verified checks above. NEVER write "
        "'pendiente de mergear PR' / 'pending PR merge' or pre-merge caveats, and NEVER contradict "
        "passing verify/docker_checker checks."
    )
    cleaned_key = backlog_source_key.strip() if backlog_source_key else ""
    if cleaned_key:
        title_note = f" ({backlog_item_title.strip()})" if backlog_item_title else ""
        lines.append(
            f"Backlog Sync Rule: Linked item `source_key={cleaned_key}`{title_note}. "
            f"Mark its heading as [DONE] in docs/brain/backlog.md while preserving "
            f"`<!-- key: {cleaned_key} -->`."
        )
    return "\n".join(lines)


def format_pr_evidence_markdown(evidence: VerificationEvidence | None) -> str:
    """Render a structured ## Verification Evidence Markdown section for Pull Request bodies."""
    if evidence is None:
        return "## Verification Evidence\n\nNo deterministic checks recorded."

    tampering_text = (
        f"FLAGGED ({'; '.join(evidence.tampering.reasons)})"
        if evidence.tampering.flagged
        else "CLEAN"
    )
    risk_text = evidence.risk_level.value if evidence.risk_level is not None else "pending"
    lines = [
        "## Verification Evidence",
        "",
        f"- **Stage**: `{evidence.stage_id}`",
        f"- **Risk Level**: `{risk_text}`",
        f"- **Anti-Gaming**: {tampering_text}",
    ]
    if evidence.candidate_digest:
        lines.append(f"- **Checked sources**: `{evidence.candidate_digest}`")
    if evidence.evidence_stale:
        lines.append("- **Stale verification**. Results belong to an earlier candidate or attempt.")
    if evidence.missing_captures:
        lines.append("- **Missing captures**: " + ", ".join(evidence.missing_captures))
    if evidence.triggered_risk_rules:
        rules_md = ", ".join(f"`{r}`" for r in evidence.triggered_risk_rules)
        lines.append(f"- **Triggered Risk Rules**: {rules_md}")
    lines.append("")
    if evidence.checks:
        lines.extend(
            [
                "| Command | Status | Exit Code | Duration |",
                "| --- | --- | --- | --- |",
            ]
        )
        for check in evidence.checks:
            status_label = "PASS" if check.passed else "FAIL"
            safe_cmd = check.command.replace("|", "\\|")
            lines.append(
                f"| `{safe_cmd}` | {status_label} | {check.exit_code} | {check.duration_sec:.2f}s |"
            )
    else:
        lines.append("_No deterministic check commands were executed._")

    if evidence.acceptance is not None:
        receipt = evidence.acceptance
        lines.extend(["", "### Acceptance", "", format_feedback(receipt, max_results=None), ""])
        lines.append(f"- **Suite fingerprint**: `{receipt.fingerprint}`")
        if receipt.candidate:
            lines.append(f"- **Evaluated candidate**: `{receipt.candidate}`")

    if evidence.base_red is not None:
        br = evidence.base_red
        files_md = ", ".join(f"`{path}`" for path in br.test_files) or "none"
        lines.extend(
            [
                "",
                f"### Base-Red ({br.mode})",
                "",
                f"- **Status**: `{br.status.value}`",
                f"- **Base Ref**: `{br.base_ref or 'HEAD'}`",
                f"- **Test Files**: {files_md}",
            ]
        )
        if br.command:
            lines.append(f"- **Command**: `{br.command}`")
        if br.base_exit_code is not None:
            lines.append(
                f"- **Base Exit Code**: `{br.base_exit_code}` (duration={br.duration_sec:.2f}s)"
            )
        if br.reason:
            lines.append(f"- **Reason**: {br.reason}")

    if evidence.artifacts:
        formatted_items: list[str] = []
        for art in evidence.artifacts:
            meta_parts = [art.kind]
            if art.size_bytes is not None:
                meta_parts.append(f"{art.size_bytes} B")
            formatted_items.append(f"`{art.path}` ({', '.join(meta_parts)})")
        artifacts_summary = ", ".join(formatted_items)
        lines.extend(["", f"- **Artifacts ({len(evidence.artifacts)})**: {artifacts_summary}"])

    if evidence.operational_context is not None:
        ops = evidence.operational_context
        sheets_str = ", ".join(f"`{s}`" for s in ops.selected_sheets) or "none"
        sources_str = ", ".join(f"`{s}`" for s in ops.sources) or "none"
        lines.extend(
            [
                "",
                (
                    f"- **Operational Context**: env=`{ops.environment or 'unspecified'}`, "
                    f"sheets={sheets_str}, sources={sources_str}, "
                    f"facts={ops.facts_count}, issues={len(ops.issues)}, "
                    f"omitted={len(ops.omissions)}"
                ),
            ]
        )

    if evidence.criteria is not None and evidence.criteria.has_content:
        contract = evidence.criteria
        lines.extend(["", "### Criteria Coverage", ""])
        for item in contract.criteria:
            ess_tag = "essential" if item.essential else "optional"
            target_suffix = f" (`{item.target}`)" if item.target else ""
            safe_criterion = item.criterion.replace("\n", " ").strip()
            lines.append(
                f"- `{item.id}` (`{item.vehicle_raw}`{target_suffix}, {ess_tag}): {safe_criterion}"
            )
        if contract.pending_coverage:
            lines.append("- **Pending Coverage**: " + "; ".join(contract.pending_coverage))
        if contract.auto_merge_veto_reason:
            lines.append(f"- **Auto-Merge Veto**: `{contract.auto_merge_veto_reason}`")

    return "\n".join(lines)


def merge_evidence_artifacts(
    existing: Sequence[EvidenceArtifact],
    incoming: Sequence[EvidenceArtifact],
    *,
    replace_kinds: frozenset[str] = frozenset(),
) -> tuple[EvidenceArtifact, ...]:
    """Idempotently merge incoming artifacts into existing ones without duplicating paths."""
    kept: list[EvidenceArtifact] = [
        art for art in existing if art.kind not in replace_kinds
    ]
    by_path: dict[str, EvidenceArtifact] = {art.path: art for art in kept}
    order: list[str] = [art.path for art in kept]
    for art in incoming:
        if art.path not in by_path:
            order.append(art.path)
        by_path[art.path] = art
    return tuple(by_path[path] for path in order)


def format_evidence_compact_summary(evidence: VerificationEvidence | None) -> str:
    """Format a compact 1-line summary of VerificationEvidence for notifications and CLI."""
    if evidence is None:
        return "checks=none | tampering=unknown"

    total = len(evidence.checks)
    passed = sum(1 for item in evidence.checks if item.passed)
    failed_cmds = [item.command for item in evidence.checks if not item.passed]
    checks_part = f"checks={passed}/{total} PASS"
    if failed_cmds:
        checks_part += f" (FAIL: {', '.join(failed_cmds)})"
    tampering_part = (
        f"tampering=FLAGGED ({'; '.join(evidence.tampering.reasons)})"
        if evidence.tampering.flagged
        else "tampering=CLEAN"
    )
    parts = [checks_part, tampering_part]
    if evidence.risk_level is not None:
        parts.append(f"risk={evidence.risk_level.value}")
    if evidence.artifacts:
        parts.append(f"artifacts={len(evidence.artifacts)}")
    if evidence.criteria is not None and evidence.criteria.has_content:
        contract = evidence.criteria
        crit_part = f"criteria={len(contract.criteria)}"
        manual_veto_count = sum(
            1
            for item in contract.criteria
            if item.essential and item.vehicle_kind is VerificationVehicleKind.MANUAL_ONLY
        )
        if manual_veto_count:
            crit_part += f" (manual_veto={manual_veto_count})"
        elif contract.validation_issues:
            crit_part += f" (issues={len(contract.validation_issues)})"
        parts.append(crit_part)
    if evidence.base_red is not None:
        parts.append(f"base_red={evidence.base_red.status.value}")
    return " | ".join(parts)


def format_exception_report(
    *,
    task_id: str,
    stage_id: str,
    error: str,
    evidence: VerificationEvidence | None = None,
    attempts: int | None = None,
) -> str:
    """Format a structured Exception Report for failed tasks."""
    lines = [
        f"Exception Report ({task_id})",
        f"Stage: {stage_id}" + (f" (attempts={attempts})" if attempts is not None else ""),
        f"Cause: {error.strip() or 'Unknown failure'}",
    ]
    if evidence is not None:
        lines.append(f"Evidence: {format_evidence_compact_summary(evidence)}")
        for check in evidence.checks:
            if not check.passed:
                detail = f" — {check.error_excerpt}" if check.error_excerpt else ""
                lines.append(
                    f"- Failed check `{check.command}` (exit_code={check.exit_code}){detail}"
                )
        if evidence.tampering.flagged:
            for reason in evidence.tampering.reasons:
                lines.append(f"- Anti-Gaming alert: {reason}")
    return "\n".join(lines)


def diff_snapshot_changed_paths(
    before: WorktreeSnapshot,
    after: WorktreeSnapshot,
) -> tuple[str, ...] | None:
    """Return sorted changed paths between snapshots, or None on drift/symlinks/deletions."""
    if before.head_sha != after.head_sha or before.symlinks != after.symlinks:
        return None
    before_files: dict[str, bytes] = {**before.tracked_files, **before.untracked_files}
    after_files: dict[str, bytes] = {**after.tracked_files, **after.untracked_files}
    changed = [
        path
        for path in sorted(set(before_files) | set(after_files))
        if before_files.get(path) != after_files.get(path)
    ]
    if any(
        path in before.symlinks or path in after.symlinks or path not in after_files
        for path in changed
    ):
        return None
    return tuple(changed)


def is_docs_only_consolidation_paths(paths: Sequence[str] | None) -> bool:
    """Return True iff every changed path is a safe markdown doc under docs/brain/ or odd/."""
    if not paths:
        return False
    for raw_path in paths:
        norm = raw_path.replace("\\", "/").strip()
        if not norm or norm.startswith("/"):
            return False
        if norm == "docs/brain/architecture.md" or norm.startswith("docs/brain/decisions/"):
            return False
        posix = PurePosixPath(norm)
        if ".." in posix.parts or posix.suffix.lower() != ".md":
            return False
        if not (norm.startswith("docs/brain/") or norm.startswith("odd/")):
            return False
    return True
