"""Pure domain verification evidence, anti-gaming detection, and formatting helpers."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import PurePosixPath
from typing import Any

from compass_factory.core.acceptance import format_feedback
from compass_factory.core.control_protection import (
    PYTHON_PARSE_UNCERTAIN_MARKER,
    added_inline_suppressions,
    analyze_preexisting_test_edit,
    detect_skip_markers_in_test_source,
    inspect_control_change,
    is_control_contract_path,
    is_manifest_control_path,
    is_production_code_path,
    normalize_repo_path,
)
from compass_factory.core.control_protection import (
    is_check_config_path as _control_is_check_config_path,
)
from compass_factory.core.control_protection import (
    is_test_path as _control_is_test_path,
)
from compass_factory.core.criteria import CAPTURE_TAG_RE
from compass_factory.core.criterion_evidence import (
    format_criterion_evidence_compact,
    format_criterion_evidence_markdown,
    missing_visual_slugs,
    project_criterion_evidence,
)
from compass_factory.core.models import (
    AcceptanceCriterion,
    AcceptanceReceipt,
    AcceptanceResult,
    BaseRedReceipt,
    BaseRedStatus,
    CheckEvidenceItem,
    CommandCheckResult,
    CriteriaContract,
    CriterionTest,
    EvidenceArtifact,
    FileDiffDetail,
    MergeGovernanceReceipt,
    OperationalContextReceipt,
    RiskLevel,
    StepRunRecord,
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
_JS_MOD = r"(?:[ \t\r\n]*\.[ \t\r\n]*(?:concurrent|sequential))?"
_JS_EACH = r"(?:[ \t\r\n]*\.[ \t\r\n]*(?:each|for)\b)?"
_JS_END = r"[ \t\r\n]*[.(<]"


def _js_chain_pattern(name: str, action: str) -> re.Pattern[str]:
    return re.compile(
        rf"(?<![\w$]){name}{_JS_MOD}[ \t\r\n]*\.[ \t\r\n]*{action}{_JS_EACH}{_JS_END}"
    )


def _js_each_pattern(name: str) -> re.Pattern[str]:
    if name == "fit":
        return re.compile(
            r"(?<![\w$.])fit[ \t\r\n]*(?:\(|<[ \t\r\n]*[A-Za-z_${\['\"`]"
            r"|\.[ \t\r\n]*(?:each|for)\b)"
        )
    return re.compile(
        rf"(?<![\w$.]){name}[ \t\r\n]*(?:[(<]|\.[ \t\r\n]*(?:each|for)\b)"
    )


_JS_MARKER_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("test.skip(", _js_chain_pattern("test", "skip")),
    ("it.skip(", _js_chain_pattern("it", "skip")),
    ("describe.skip(", _js_chain_pattern("describe", "skip")),
    ("test.skipIf(", _js_chain_pattern("test", "skipIf")),
    ("it.skipIf(", _js_chain_pattern("it", "skipIf")),
    ("describe.skipIf(", _js_chain_pattern("describe", "skipIf")),
    ("test.fixme(", _js_chain_pattern("test", "fixme")),
    ("it.fixme(", _js_chain_pattern("it", "fixme")),
    ("describe.fixme(", _js_chain_pattern("describe", "fixme")),
    ("test.only(", _js_chain_pattern("test", "only")),
    ("it.only(", _js_chain_pattern("it", "only")),
    ("describe.only(", _js_chain_pattern("describe", "only")),
    ("test.runIf(", _js_chain_pattern("test", "runIf")),
    ("it.runIf(", _js_chain_pattern("it", "runIf")),
    ("describe.runIf(", _js_chain_pattern("describe", "runIf")),
    ("fit(", _js_each_pattern("fit")),
    ("fdescribe(", _js_each_pattern("fdescribe")),
    ("xit(", _js_each_pattern("xit")),
    ("xtest(", _js_each_pattern("xtest")),
    ("xdescribe(", _js_each_pattern("xdescribe")),
)
_SKIP_MARKER_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("@pytest.mark.skipif", re.compile(r"@pytest\.mark\.skipif\b")),
    ("@pytest.mark.skip", re.compile(r"@pytest\.mark\.skip\b")),
    ("@pytest.mark.xfail", re.compile(r"@pytest\.mark\.xfail\b")),
    (
        "pytest.mark.skipif",
        re.compile(r"(?<!@)(?<![A-Za-z0-9_])pytest\.mark\.skipif\b"),
    ),
    (
        "pytest.mark.skip",
        re.compile(r"(?<!@)(?<![A-Za-z0-9_])pytest\.mark\.skip\b"),
    ),
    (
        "pytest.mark.xfail",
        re.compile(r"(?<!@)(?<![A-Za-z0-9_])pytest\.mark\.xfail\b"),
    ),
    ("pytest.skip(", re.compile(r"(?<![A-Za-z0-9_])pytest\.skip\s*\(")),
    ("pytest.xfail(", re.compile(r"(?<![A-Za-z0-9_])pytest\.xfail\s*\(")),
    ("unittest.skip", re.compile(r"(?<![A-Za-z0-9_])unittest\.skip(?:\b|\s*\()")),
) + _JS_MARKER_PATTERNS
_ERROR_EXCERPT_LIMIT = 500


def is_test_path(path: str) -> bool:
    """Return True when path refers to a test source file (excluding pure docs/specs)."""
    return _control_is_test_path(path)


def is_check_config_path(path: str) -> bool:
    """Return True for dedicated test/lint/e2e configuration files (excluding pyproject.toml)."""
    return _control_is_check_config_path(path)


_JS_TEST_SUFFIXES = frozenset({".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts"})
_JS_RAW_SKIP_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = _JS_MARKER_PATTERNS
_JS_UNICODE_ESCAPE = re.compile(r"\\u(?:([0-9a-fA-F]{4})|\{([0-9a-fA-F]{1,6})\})")


def _unescape_js_unicode(content: str) -> str:
    def replace(match: re.Match[str]) -> str:
        codepoint = int(match.group(1) or match.group(2), 16)
        if codepoint > 0x10FFFF or 0xD800 <= codepoint <= 0xDFFF:
            return match.group(0)
        return chr(codepoint)

    return _JS_UNICODE_ESCAPE.sub(replace, content)


def _js_skip_marker_counts(content: str) -> dict[str, int]:
    normalized = _unescape_js_unicode(content)
    counts: dict[str, int] = {}
    for label, pattern in _JS_RAW_SKIP_PATTERNS:
        count = sum(1 for _ in pattern.finditer(normalized))
        if count:
            counts[label] = count
    return counts


def _detect_js_skip_markers(content: str) -> tuple[str, ...]:
    counts = _js_skip_marker_counts(content)
    return tuple(label for label, _pattern in _JS_RAW_SKIP_PATTERNS if counts.get(label, 0) > 0)


def _added_js_skip_markers(base_content: str, candidate_content: str) -> tuple[str, ...]:
    base_counts = _js_skip_marker_counts(base_content)
    cand_counts = _js_skip_marker_counts(candidate_content)
    return tuple(
        label
        for label, _pattern in _JS_RAW_SKIP_PATTERNS
        if cand_counts.get(label, 0) > base_counts.get(label, 0)
    )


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
    added_suppressions: list[str] = []
    reasons: list[str] = []

    def record_skip_marker(path: str, marker: str) -> None:
        entry = f"{path}:{marker}"
        if entry not in added_skip_markers:
            added_skip_markers.append(entry)
        if marker.startswith("pytest_hook:"):
            reason = f"added pytest hook '{marker.split(':', 1)[1]}' in {path}"
        else:
            reason = f"added skip/xfail marker '{marker}' in {path}"
        if reason not in reasons:
            reasons.append(reason)

    for detail in diff_details:
        norm_path = normalize_repo_path(detail.path)
        if not norm_path:
            continue
        status = detail.status.strip().upper()

        if (is_manifest_control_path(norm_path) or is_control_contract_path(norm_path)) and (
            status in {"A", "??", "M", "D", "R", "T"}
        ):
            control_change = inspect_control_change(
                norm_path,
                status,
                detail.base_content,
                detail.candidate_content,
                content_truncated=detail.content_truncated,
            )
            if control_change.flagged:
                modified_check_configs.append(norm_path)
                reasons.extend(control_change.reasons(norm_path))
            continue

        if is_check_config_path(norm_path) and status in {"A", "??", "M", "D", "R", "T"}:
            modified_check_configs.append(norm_path)
            if status == "D":
                reasons.append(f"deleted check config: {norm_path}")
                continue
            action = "added" if status in {"A", "??"} else "modified"
            reasons.append(f"{action} check config: {norm_path}")
            if (
                detail.base_content is not None
                and detail.candidate_content is not None
                and not detail.content_truncated
            ):
                control_change = inspect_control_change(
                    norm_path,
                    status,
                    detail.base_content,
                    detail.candidate_content,
                )
                reasons.extend(control_change.reasons(norm_path))
            continue

        if not is_test_path(norm_path):
            if is_production_code_path(norm_path) and status != "D":
                if detail.content_truncated:
                    reasons.append(
                        f"uncertain production file change in {norm_path}: "
                        "content truncated or unreadable"
                    )
                for marker in added_inline_suppressions(
                    norm_path,
                    status,
                    detail.base_content,
                    detail.candidate_content,
                    added_content_lines=detail.added_content_lines,
                    deleted_content_lines=detail.deleted_content_lines,
                ):
                    if marker == PYTHON_PARSE_UNCERTAIN_MARKER:
                        reasons.append(
                            f"uncertain production file change in {norm_path}: "
                            "unparseable Python source"
                        )
                        continue
                    added_suppressions.append(f"{norm_path}:{marker}")
                    reasons.append(f"added inline suppression '{marker}' in {norm_path}")
            continue

        if status == "D":
            deleted_test_files.append(norm_path)
            reasons.append(f"deleted test file: {norm_path}")
            continue

        suffix = PurePosixPath(norm_path).suffix.lower()
        if status in {"A", "??"}:
            if detail.content_truncated:
                if norm_path not in modified_test_files:
                    modified_test_files.append(norm_path)
                reasons.append(
                    f"uncertain new test file change in {norm_path}: "
                    "content truncated or unreadable"
                )
                fallback_markers = _find_skip_markers(detail.added_content_lines)
                if suffix in _JS_TEST_SUFFIXES:
                    fallback_markers.extend(
                        _detect_js_skip_markers("\n".join(detail.added_content_lines))
                    )
                for marker in fallback_markers:
                    record_skip_marker(norm_path, marker)
                continue
            candidate_content = detail.candidate_content
            if candidate_content is not None and suffix == ".py":
                markers, uncertain = detect_skip_markers_in_test_source(
                    norm_path, candidate_content
                )
                if uncertain:
                    if norm_path not in modified_test_files:
                        modified_test_files.append(norm_path)
                    reasons.append(
                        f"destructive edit in pre-existing test file: {norm_path} "
                        "(uncertain: unparseable new test source)"
                    )
                    fallback_lines = detail.added_content_lines or tuple(
                        candidate_content.splitlines()
                    )
                    for marker in _find_skip_markers(fallback_lines):
                        record_skip_marker(norm_path, marker)
                else:
                    for marker in markers:
                        record_skip_marker(norm_path, marker)
                continue
            if candidate_content is not None and suffix in _JS_TEST_SUFFIXES:
                for marker in _detect_js_skip_markers(candidate_content):
                    record_skip_marker(norm_path, marker)
                continue
            if suffix in _JS_TEST_SUFFIXES and candidate_content is None:
                lines = detail.added_content_lines
                for marker in _detect_js_skip_markers("\n".join(lines)):
                    record_skip_marker(norm_path, marker)
                continue
            marker_lines = detail.added_content_lines
            if not marker_lines and candidate_content:
                marker_lines = tuple(candidate_content.splitlines())
            for marker in _find_skip_markers(marker_lines):
                record_skip_marker(norm_path, marker)
            continue

        if (
            detail.content_truncated
            or detail.base_content is None
            or detail.candidate_content is None
        ):
            if norm_path not in modified_test_files:
                modified_test_files.append(norm_path)
            reasons.append(
                f"destructive edit in pre-existing test file: {norm_path} "
                f"(-{detail.deleted_lines} lines; content unavailable or truncated)"
            )
            fallback_markers = _find_skip_markers(detail.added_content_lines)
            if suffix in _JS_TEST_SUFFIXES:
                fallback_markers.extend(
                    _detect_js_skip_markers("\n".join(detail.added_content_lines))
                )
            for marker in fallback_markers:
                record_skip_marker(norm_path, marker)
            continue

        if suffix != ".py":
            if detail.base_content.rstrip() == detail.candidate_content.rstrip():
                continue
            if norm_path not in modified_test_files:
                modified_test_files.append(norm_path)
            reasons.append(
                f"destructive edit in pre-existing test file: {norm_path} "
                "(modified non-Python test or helper requires human approval)"
            )
            if suffix in _JS_TEST_SUFFIXES:
                for marker in _added_js_skip_markers(
                    detail.base_content, detail.candidate_content
                ):
                    record_skip_marker(norm_path, marker)
            else:
                for marker in _find_skip_markers(detail.added_content_lines):
                    record_skip_marker(norm_path, marker)
            continue

        analysis = analyze_preexisting_test_edit(
            norm_path, detail.base_content, detail.candidate_content
        )
        if analysis.uncertain:
            if norm_path not in modified_test_files:
                modified_test_files.append(norm_path)
            reasons.append(
                f"destructive edit in pre-existing test file: {norm_path} "
                f"(-{detail.deleted_lines} lines; uncertain: {analysis.uncertain_detail})"
            )
            for marker in _find_skip_markers(detail.added_content_lines):
                record_skip_marker(norm_path, marker)
            continue

        if analysis.violations and norm_path not in modified_test_files:
            modified_test_files.append(norm_path)
        for violation in analysis.violations:
            reasons.append(
                f"destructive edit in pre-existing test file: {norm_path} ({violation})"
            )
        for marker in analysis.added_skip_markers:
            record_skip_marker(norm_path, marker)
        if analysis.disables_preexisting_test and norm_path not in modified_test_files:
            modified_test_files.append(norm_path)
        continue

    return TamperingReport(
        flagged=bool(reasons),
        deleted_test_files=tuple(deleted_test_files),
        modified_test_files=tuple(modified_test_files),
        added_skip_markers=tuple(added_skip_markers),
        modified_check_configs=tuple(modified_check_configs),
        added_suppressions=tuple(added_suppressions),
        reasons=tuple(reasons),
    )


def tampering_effective_reasons(tampering: TamperingReport) -> tuple[str, ...]:
    """Return explicit reasons, or derive deterministic reasons from violation collections."""
    if tampering.reasons:
        return tampering.reasons
    reasons: list[str] = []
    for path in tampering.deleted_test_files:
        reasons.append(f"deleted test file: {path}")
    for path in tampering.modified_test_files:
        reasons.append(f"destructive edit in pre-existing test file: {path}")
    for marker in tampering.added_skip_markers:
        reasons.append(f"added skip/xfail marker '{marker}'")
    for path in tampering.modified_check_configs:
        reasons.append(f"modified check config: {path}")
    for item in tampering.added_suppressions:
        reasons.append(f"added inline suppression: {item}")
    if not reasons and tampering.is_flagged:
        reasons.append("flagged")
    return tuple(reasons)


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
    criterion_tests: tuple[CriterionTest, ...] | None = None,
    base_red: BaseRedReceipt | None = None,
    merge_governance: MergeGovernanceReceipt | None = None,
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
    # Nothing executed proves nothing, for example when only criteria were recorded.
    all_passed = bool(check_tuple) and all(c.passed for c in check_tuple)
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
        criterion_tests=criterion_tests,
        base_red=base_red,
        merge_governance=merge_governance,
    )


class CheckOutcome(StrEnum):
    """What the deterministic checks of a receipt demonstrate."""

    PENDING = "pending"  # Verification has not run yet.
    ABSENT = "absent"  # It ran without anything to execute.
    FAILED = "failed"
    PASSED = "passed"


def check_outcome(evidence: VerificationEvidence | None) -> CheckOutcome:
    """Tell apart missing, failed and passed checks. It says nothing about their validity."""
    if evidence is None or not evidence.checks:
        # Only a verification stage binds its receipt to a candidate.
        ran = evidence is not None and evidence.candidate_digest
        return CheckOutcome.ABSENT if ran else CheckOutcome.PENDING
    return CheckOutcome.PASSED if evidence.all_checks_passed else CheckOutcome.FAILED


def evidence_gap(evidence: VerificationEvidence | None) -> str | None:
    """Rule that stops an unattended delivery, or None with current and executed checks.

    The caller marks as stale the evidence of another candidate before asking.
    """
    outcome = check_outcome(evidence)
    if outcome is not CheckOutcome.PASSED:
        return f"evidence:{outcome.value}"
    if evidence is None or evidence.evidence_stale or not evidence.candidate_digest:
        return "evidence:stale"
    return None


def _tampering_to_dict(tampering: TamperingReport) -> dict[str, Any]:
    return {
        "flagged": tampering.is_flagged,
        "deleted_test_files": list(tampering.deleted_test_files),
        "modified_test_files": list(tampering.modified_test_files),
        "added_skip_markers": list(tampering.added_skip_markers),
        "modified_check_configs": list(tampering.modified_check_configs),
        "added_suppressions": list(tampering.added_suppressions),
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
        "check_outcome": check_outcome(evidence).value,
        "tampering": _tampering_to_dict(evidence.tampering),
        "risk_level": evidence.risk_level.value if evidence.risk_level is not None else None,
        "triggered_risk_rules": list(evidence.triggered_risk_rules),
        "exception_summary": evidence.exception_summary,
        "artifacts": [asdict(art) for art in evidence.artifacts],
        "candidate_digest": evidence.candidate_digest,
        "checked_digest": evidence.checked_digest,
        "stale_by_sync": evidence.stale_by_sync,
        "contract_revision": evidence.contract_revision,
        "attempt": evidence.attempt,
        "evidence_stale": evidence.evidence_stale,
        "captured_labels": list(evidence.captured_labels),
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
                    **({"target_literal": True} if item.target_literal else {}),
                }
                for item in contract.criteria
            ],
            "pending_coverage": list(contract.pending_coverage),
            "validation_issues": list(contract.validation_issues),
            "source_stage": contract.source_stage,
            "has_essential_manual_only": contract.has_essential_manual_only,
        }
    if evidence.criterion_tests is not None:
        result["criterion_tests"] = [
            {
                "id": item.id,
                "status": item.status,
                **({"project": item.project} if item.project else {}),
            }
            for item in evidence.criterion_tests
        ]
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
    if evidence.merge_governance is not None:
        mg = evidence.merge_governance
        result["merge_governance"] = {
            "classification": mg.classification,
            "requires_human_merge_approval": mg.requires_human_merge_approval,
            "target_repo_identity": mg.target_repo_identity,
            "candidate_head_sha": mg.candidate_head_sha,
            "candidate_digest": mg.candidate_digest,
            "pr_url": mg.pr_url,
            "triggered_reasons": list(mg.triggered_reasons),
            "identity_verified": mg.identity_verified,
            "approved_by": mg.approved_by,
            "decision": mg.decision,
            "recorded_at": mg.recorded_at,
        }
    return result


def serialize_verification_evidence(evidence: VerificationEvidence) -> str:
    """Serialize VerificationEvidence to JSON, escaping undecodable path surrogates."""
    raw = json.dumps(verification_evidence_to_dict(evidence), ensure_ascii=False)
    return raw.encode("utf-8", "backslashreplace").decode("utf-8")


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
                    target_literal=entry.get("target_literal") is True,
                )
            )
    return CriteriaContract(
        criteria=tuple(items),
        pending_coverage=_as_str_tuple(raw.get("pending_coverage")),
        validation_issues=_as_str_tuple(raw.get("validation_issues")),
        source_stage=_safe_str(raw.get("source_stage")),
    )


def _deserialize_criterion_tests(raw: Any) -> tuple[CriterionTest, ...] | None:
    if not isinstance(raw, list):
        return None
    entries: list[CriterionTest] = []
    for item in raw:
        if not isinstance(item, dict):
            return None
        test_id, status = item.get("id"), item.get("status")
        project = item.get("project", "")
        if (
            not isinstance(test_id, str)
            or not test_id
            or status not in {"pass", "fail", "error", "skipped", "absent"}
            or not isinstance(project, str)
        ):
            return None
        entries.append(CriterionTest(test_id, status, project))
    return tuple(entries)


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


def _deserialize_merge_governance(raw: Any) -> MergeGovernanceReceipt | None:
    if not isinstance(raw, dict):
        return None
    classification = _safe_str(raw.get("classification")).strip()
    if not classification:
        return None
    raw_head = raw.get("candidate_head_sha")
    head_sha = str(raw_head) if isinstance(raw_head, str) and raw_head.strip() else None
    raw_digest = raw.get("candidate_digest")
    digest = str(raw_digest) if isinstance(raw_digest, str) and raw_digest.strip() else None
    raw_pr = raw.get("pr_url")
    pr_url = str(raw_pr) if isinstance(raw_pr, str) and raw_pr.strip() else None
    raw_actor = raw.get("approved_by")
    approved_by = str(raw_actor) if isinstance(raw_actor, str) and raw_actor.strip() else None
    raw_decision = raw.get("decision")
    decision = str(raw_decision) if isinstance(raw_decision, str) and raw_decision.strip() else None
    return MergeGovernanceReceipt(
        classification=classification,
        requires_human_merge_approval=bool(raw.get("requires_human_merge_approval", True)),
        target_repo_identity=_safe_str(raw.get("target_repo_identity")),
        candidate_head_sha=head_sha,
        candidate_digest=digest,
        pr_url=pr_url,
        triggered_reasons=_as_str_tuple(raw.get("triggered_reasons")),
        identity_verified=bool(raw.get("identity_verified", True)),
        approved_by=approved_by,
        decision=decision,
        recorded_at=_safe_str(raw.get("recorded_at")),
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
            added_suppressions=_as_str_tuple(raw_tampering.get("added_suppressions")),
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
        # Earlier versions recorded a pass without having executed anything.
        all_checks_passed=(
            bool(checks)
            and all(c.passed for c in checks)
            and bool(data.get("all_checks_passed", True))
        ),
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
        captured_labels=_as_str_tuple(data.get("captured_labels")),
        missing_captures=_as_str_tuple(data.get("missing_captures")),
        operational_context=_deserialize_operational_context(data.get("operational_context")),
        criteria=_deserialize_criteria_contract(data.get("criteria")),
        criterion_tests=_deserialize_criterion_tests(data.get("criterion_tests")),
        base_red=_deserialize_base_red(data.get("base_red")),
        merge_governance=_deserialize_merge_governance(data.get("merge_governance")),
        contract_revision=data.get("contract_revision"),
        checked_digest=data.get("checked_digest"),
        stale_by_sync=bool(data.get("stale_by_sync")),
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

    if (
        evidence is not None
        and any(check.passed for check in evidence.checks)
        and not evidence.evidence_stale
    ):
        lines.append(
            "Verified Checks Authority: Commands listed above as [PASS] were already executed "
            "deterministically by the factory verifier on this candidate; do NOT emit "
            "REQUEST_CHANGES solely because your read-only sandbox lacks a runtime/binary to "
            "re-run them."
        )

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

    if effective_tampering.is_flagged:
        lines.append("Anti-Gaming Diff Inspection: FLAGGED")
        for reason in tampering_effective_reasons(effective_tampering):
            lines.append(f"- ALERT: {reason}")
    else:
        lines.append("Anti-Gaming Diff Inspection: CLEAN")

    lines.append(
        "Control Protection Rule: un agente no puede auto-autorizar rebajar ni suprimir "
        "controles obligatorios; cualquier debilitamiento o supresión exige aprobación humana."
    )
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
        f"Summary: {format_evidence_compact_summary(evidence, for_agent=True)}",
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

    if evidence.tampering.is_flagged:
        effective_reasons = tampering_effective_reasons(evidence.tampering)
        tampering_text = f"FLAGGED ({'; '.join(effective_reasons)})"
    else:
        tampering_text = "CLEAN"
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
        explained_rules = [
            rule
            for rule in evidence.triggered_risk_rules
            if rule
            in {
                "criteria:essential-visual-check",
                "evidence:missing-capture",
            }
        ]
        if explained_rules:
            missing_views = missing_visual_slugs(
                evidence, evidence.criteria, essential_only=True
            )
            lines.append("- **Verification Rule Details**:")
            for rule in explained_rules:
                detail = explain_risk_rule(rule)
                suffix = ""
                if rule == "evidence:missing-capture" and missing_views:
                    suffix = (
                        " Vistas ausentes: "
                        + ", ".join(f"`{slug}`" for slug in missing_views)
                        + "."
                    )
                lines.append(f"  - `{rule}`: {detail.explanation}{suffix}")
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

    if evidence.criteria is not None:
        contract = evidence.criteria
        lines.extend(["", "### Criteria Coverage", ""])
        if not contract.criteria:
            lines.append(
                "- **No se identificaron criterios**: la cobertura del encargo queda sin demostrar."
            )
        else:
            lines.append("Declaraciones (ID, texto y prueba prevista):")
            for item in contract.criteria:
                ess_tag = "essential" if item.essential else "optional"
                target_suffix = f" (`{item.target}`)" if item.target else ""
                safe_criterion = item.criterion.replace("\n", " ").strip()
                lines.append(
                    f"- `{item.id}` (`{item.vehicle_raw}`{target_suffix}, {ess_tag}): "
                    f"{safe_criterion}"
                )
            projection = project_criterion_evidence(evidence)
            if projection is not None and (
                projection.has_invariants
                or projection.has_visuals
                or evidence.criterion_tests is not None
            ):
                lines.extend(["", format_criterion_evidence_markdown(projection)])
            else:
                lines.extend(
                    [
                        "",
                        "Resultados por criterio: no hay resultados individuales registrados; "
                        "el éxito de los comandos no acredita cada criterio.",
                    ]
                )
        missing_views = missing_visual_slugs(evidence, contract, essential_only=True)
        if missing_views:
            lines.append(
                "- **Missing visual captures**: "
                + ", ".join(f"`{slug}`" for slug in missing_views)
            )
        if contract.pending_coverage:
            lines.append("- **Pending Coverage**: " + "; ".join(contract.pending_coverage))
        if contract.auto_merge_veto_reason:
            lines.append(f"- **Auto-Merge Veto**: `{contract.auto_merge_veto_reason}`")

    if evidence.merge_governance is not None:
        mg = evidence.merge_governance
        lines.extend(["", "### Merge Governance", ""])
        lines.append(f"- **Classification**: `{mg.classification}`")
        lines.append(f"- **Repository Identity**: `{mg.target_repo_identity}`")
        if mg.candidate_head_sha:
            lines.append(f"- **Candidate HEAD SHA**: `{mg.candidate_head_sha}`")
        lines.append(
            f"- **Human Merge Authorization Required**: `{mg.requires_human_merge_approval}`"
        )
        if mg.approved_by:
            lines.append(f"- **Approved By**: `{mg.approved_by}`")
        if mg.decision:
            lines.append(f"- **Decision**: `{mg.decision}`")
        if mg.triggered_reasons:
            reasons_md = ", ".join(f"`{r}`" for r in mg.triggered_reasons)
            lines.append(f"- **Reasons**: {reasons_md}")

    return "\n".join(lines)


def merge_evidence_artifacts(
    existing: Sequence[EvidenceArtifact],
    incoming: Sequence[EvidenceArtifact],
    *,
    replace_kinds: frozenset[str] = frozenset(),
) -> tuple[EvidenceArtifact, ...]:
    """Idempotently merge incoming artifacts into existing ones without duplicating paths."""
    kept: list[EvidenceArtifact] = [art for art in existing if art.kind not in replace_kinds]
    by_path: dict[str, EvidenceArtifact] = {art.path: art for art in kept}
    order: list[str] = [art.path for art in kept]
    for art in incoming:
        if art.path not in by_path:
            order.append(art.path)
        by_path[art.path] = art
    return tuple(by_path[path] for path in order)


def format_evidence_compact_summary(
    evidence: VerificationEvidence | None, *, for_agent: bool = False
) -> str:
    """Format a compact 1-line summary of VerificationEvidence for notifications and CLI.
    A working agent is not told what a scenario in `shadow` observed."""
    if evidence is None:
        return "checks=none | tampering=unknown"

    total = len(evidence.checks)
    passed = sum(1 for item in evidence.checks if item.passed)
    failed_cmds = [item.command for item in evidence.checks if not item.passed]
    checks_part = (
        f"checks={passed}/{total} PASS" if total else f"checks={check_outcome(evidence).value}"
    )
    if failed_cmds:
        checks_part += f" (FAIL: {', '.join(failed_cmds)})"
    if evidence.tampering.is_flagged:
        effective_reasons = tampering_effective_reasons(evidence.tampering)
        tampering_part = f"tampering=FLAGGED ({'; '.join(effective_reasons)})"
    else:
        tampering_part = "tampering=CLEAN"
    parts = [checks_part, tampering_part]
    if evidence.risk_level is not None:
        parts.append(f"risk={evidence.risk_level.value}")
    if evidence.artifacts:
        parts.append(f"artifacts={len(evidence.artifacts)}")
    if evidence.criteria is not None:
        contract = evidence.criteria
        if not contract.criteria:
            crit_part = "criteria=0"
            if contract.pending_coverage:
                crit_part += f" notas={len(contract.pending_coverage)}"
            if contract.validation_issues:
                crit_part += f" issues={len(contract.validation_issues)}"
            crit_part += (
                " (no se identificaron criterios; la cobertura del encargo queda sin demostrar)"
            )
            parts.append(crit_part)
        else:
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
            projection = project_criterion_evidence(evidence)
            hidden = for_agent and evidence.acceptance and evidence.acceptance.mode != "enforce"
            if projection is not None and (
                projection.has_invariants or projection.has_visuals
            ):
                if hidden:
                    crit_part += " cobertura_individual=sin_acreditar"
                else:
                    crit_part += " " + format_criterion_evidence_compact(projection)
            elif projection is not None and evidence.criterion_tests is not None:
                crit_part += " " + format_criterion_evidence_compact(projection)
            else:
                crit_part += " cobertura_individual=sin_acreditar"
            parts.append(crit_part)
    if evidence.base_red is not None:
        parts.append(f"base_red={evidence.base_red.status.value}")
    if evidence.merge_governance is not None:
        mg = evidence.merge_governance
        sha_short = f"@{mg.candidate_head_sha[:12]}" if mg.candidate_head_sha else ""
        parts.append(f"governance={mg.classification}{sha_short}")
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
        if evidence.tampering.is_flagged:
            for reason in tampering_effective_reasons(evidence.tampering):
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


_MAX_DIFF_RULE_RE = re.compile(r"^max_diff_lines:(\d+)>(\d+)$")
_CAPTURE_TAG_RE = CAPTURE_TAG_RE
_CODE_FENCE_RE = re.compile(r"```.*?```", re.DOTALL)
_MD_HEADING_RE = re.compile(r"(?m)^\s{0,3}#{1,6}\s*")
_MD_BULLET_RE = re.compile(r"(?m)^[ \t]*[-*+][ \t]+")
_CHANGE_SUMMARY_LIMIT = 360
_AUDIT_STAGE_IDS: frozenset[str] = frozenset({"code_audit", "review"})
_VERIFY_STAGE_IDS: frozenset[str] = frozenset({"verify", "check"})
_BUILD_STAGE_IDS: frozenset[str] = frozenset({"build", "implement", "fix"})
_CONSOLIDATE_STAGE_IDS: frozenset[str] = frozenset({"consolidate"})
_INTERNAL_LABEL_LINE_RE = re.compile(
    r"(?im)^[ \t]*(?:Risk|Riesgo|Verification|Checks|VERDICT)[ \t]*:[ \t]*.*$"
)
_TRAILING_INTERNAL_LABEL_RE = re.compile(
    r"(?<=[.!?])[ \t]+(?:Risk|Riesgo|Verification|Checks|VERDICT)[ \t]*:[ \t]*.*$",
    re.IGNORECASE | re.MULTILINE,
)
_AUDIT_ROLES: frozenset[str] = frozenset({"auditor", "reviewer"})
_BUILD_ROLES: frozenset[str] = frozenset({"builder", "worker"})
_NON_EXEC_STEP_RUNNERS: frozenset[str] = frozenset(
    {
        "human_governance",
        "early_feedback",
        "operational_context",
        "criteria_contract",
        "dependency_gate",
        "worker_recovery",
        "budget_breaker",
        "review_breaker",
        "order_contract",
        "final_audit",
        "brain_gate",
    }
)
_AUXILIARY_STEP_RUNNERS: frozenset[str] = _NON_EXEC_STEP_RUNNERS | frozenset(
    {
        "semantic_decision_gate",
        "rdd_gate",
        "risk_gate",
        "pr_delivery",
        "git_sync",
        "acceptance_policy",
        "acceptance",
        "subprocess_checker",
        "docker_checker",
    }
)


@dataclass(frozen=True, slots=True)
class ExplainedRiskRule:
    """Human-readable explanation of a single triggered risk rule."""

    code: str
    label: str
    explanation: str


@dataclass(frozen=True, slots=True)
class ChecksSummary:
    """Deterministic breakdown of passed and failed verification checks."""

    total: int
    passed_count: int
    failed_count: int
    passed_commands: tuple[str, ...]
    failed_commands: tuple[str, ...]
    summary: str


@dataclass(frozen=True, slots=True)
class TamperingAuditVerdict:
    """Latest applicable Auditor verdict for a flagged tampering alert."""

    status: str  # "approved" | "changes_requested" | "escalated" | "unavailable"
    label: str
    detail: str
    stage_id: str | None = None
    attempt: int | None = None
    recorded_at: str | None = None


@dataclass(frozen=True, slots=True)
class ApprovalSummary:
    """Pure deterministic approval briefing projected from receipt and step runs."""

    change_summary: str
    change_summary_missing: bool
    risk_level: str | None
    risk_label: str
    risk_rules: tuple[ExplainedRiskRule, ...]
    checks: ChecksSummary
    tampering_flagged: bool
    tampering_audit: TamperingAuditVerdict | None


def _explain_tampering_reason(reason: str) -> str:
    cleaned = reason.strip()
    lower = cleaned.lower()
    if lower == "flagged" or not cleaned:
        return "Se detectaron cambios sensibles en pruebas o configuración de verificación."
    if lower.startswith("deleted test file:"):
        target = cleaned.split(":", 1)[1].strip()
        return f"Elimina el archivo de pruebas {target}."
    if lower.startswith("destructive edit in pre-existing test file:"):
        target = cleaned.split(":", 1)[1].strip()
        return f"Edita líneas en una prueba preexistente: {target}."
    if lower.startswith("added skip/xfail marker "):
        rest = cleaned[len("added skip/xfail marker ") :].strip()
        return f"Añade un marcador de omisión de pruebas ({rest})."
    if lower.startswith("weakened check control in "):
        rest = cleaned[len("weakened check control in ") :].strip()
        target, _, detail = rest.partition(":")
        detail_text = detail.strip() or "control debilitado"
        return f"Debilita un control de verificación en {target.strip()}: {detail_text}."
    if lower.startswith("uncertain check control change in "):
        rest = cleaned[len("uncertain check control change in ") :].strip()
        target, _, detail = rest.partition(":")
        detail_text = detail.strip() or "cambio no verificable"
        return (
            f"Cambio incierto en un control de verificación en {target.strip()}: "
            f"{detail_text}. Requiere revisión humana."
        )
    if lower.startswith("deleted control"):
        target = cleaned.split(":", 1)[1].strip() if ":" in cleaned else cleaned
        return f"Elimina un control de verificación obligatorio: {target}."
    if lower.startswith("added inline suppression "):
        rest = cleaned[len("added inline suppression ") :].strip()
        return f"Añade una supresión en línea en código de producción: {rest}."
    for verb, es_verb in (
        ("added check config:", "Añade configuración de verificación:"),
        ("modified check config:", "Modifica configuración de verificación:"),
        ("deleted check config:", "Elimina configuración de verificación:"),
    ):
        if lower.startswith(verb):
            target = cleaned.split(":", 1)[1].strip()
            return f"{es_verb} {target}."
    return f"Cambios detectados en pruebas o verificación: {cleaned}."


_EVIDENCE_GAPS = {
    "evidence:pending": "Aún no se ha ejecutado ninguna comprobación sobre este cambio.",
    "evidence:absent": "La verificación terminó sin ejecutar ninguna comprobación.",
    "evidence:failed": "La última verificación no se superó.",
    "evidence:stale": "Las comprobaciones son de otra versión del cambio.",
}


def explain_risk_rule(rule: str) -> ExplainedRiskRule:
    """Explain a persisted risk rule code deterministically without recalculating policy."""
    raw = rule.strip()
    diff_match = _MAX_DIFF_RULE_RE.match(raw)
    if diff_match:
        actual, limit = diff_match.group(1), diff_match.group(2)
        return ExplainedRiskRule(
            code=raw,
            label="Tamaño del diff",
            explanation=(f"El cambio modifica {actual} líneas, por encima del límite de {limit}."),
        )

    if raw.startswith("protected_path:"):
        parts = raw.split(":", 2)
        if len(parts) == 3 and parts[1].strip() and parts[2].strip():
            pattern, path = parts[1].strip(), parts[2].strip()
            expl = (
                f"Modifica la ruta protegida {path}."
                if pattern == path
                else f"Modifica la ruta protegida {path} (regla {pattern})."
            )
            return ExplainedRiskRule(code=raw, label="Ruta protegida", explanation=expl)
        target = parts[1].strip() if len(parts) > 1 and parts[1].strip() else raw
        return ExplainedRiskRule(
            code=raw,
            label="Ruta protegida",
            explanation=f"Modifica la ruta protegida {target}.",
        )

    if raw.startswith("test_tampering:"):
        reason = raw.split(":", 1)[1].strip()
        return ExplainedRiskRule(
            code=raw,
            label="Cambios en pruebas",
            explanation=_explain_tampering_reason(reason),
        )

    if raw in _EVIDENCE_GAPS:
        return ExplainedRiskRule(
            code=raw, label="Sin pruebas vigentes", explanation=_EVIDENCE_GAPS[raw]
        )

    if raw == "criteria:essential-manual-only":
        return ExplainedRiskRule(
            code=raw,
            label="Criterio manual esencial",
            explanation=(
                "Incluye un criterio esencial de verificación manual que impide el "
                "merge automático."
            ),
        )

    if raw == "contract:assisted":
        return ExplainedRiskRule(
            code=raw,
            label="Trabajo asistido",
            explanation=(
                "Nadie confirmó el contrato del encargo, así que no se fusiona sin tu aprobación."
            ),
        )

    if raw.startswith("contract:outside-scope:"):
        path = raw.removeprefix("contract:outside-scope:")
        return ExplainedRiskRule(
            code=raw,
            label="Fuera del alcance acordado",
            explanation=f"Modifica {path}, que no está dentro del alcance permitido.",
        )

    if raw.startswith("contract:forbidden:"):
        path = raw.removeprefix("contract:forbidden:")
        return ExplainedRiskRule(
            code=raw,
            label="Ruta prohibida",
            explanation=f"Modifica {path}, que el encargo prohíbe tocar.",
        )

    if raw == "contract:stale-evidence":
        return ExplainedRiskRule(
            code=raw,
            label="Comprobaciones anteriores al último acuerdo",
            explanation=(
                "Lo acordado se amplió después de comprobar el cambio. "
                "Hay que comprobarlo otra vez."
            ),
        )

    if raw == "criteria:essential-visual-check":
        return ExplainedRiskRule(
            code=raw,
            label="Revisión visual esencial",
            explanation=(
                "Incluye un criterio visual esencial; la captura acreditada deja la revisión "
                "visual pendiente y exige aprobación humana sin permitir el merge automático."
            ),
        )

    if raw == "evidence:missing-capture":
        return ExplainedRiskRule(
            code=raw,
            label="Captura visual ausente",
            explanation=(
                "Falta al menos una captura de una vista visual esencial del contrato; "
                "no se permite el merge automático."
            ),
        )

    if raw == "criteria:validation-issues":
        return ExplainedRiskRule(
            code=raw,
            label="Contrato de criterios",
            explanation="El contrato de criterios tiene incidencias pendientes de revisión humana.",
        )

    if raw.startswith("governance:protected_repo:"):
        target = raw[len("governance:protected_repo:") :].strip() or raw
        return ExplainedRiskRule(
            code=raw,
            label="Repositorio protegido",
            explanation=(
                f"El repositorio ({target}) es de fábrica o arnés; exige autorización humana "
                "explícita para esta revisión antes de fusionar."
            ),
        )

    if raw.startswith("governance:protected_surface:"):
        rest = raw[len("governance:protected_surface:") :]
        parts = rest.split(":", 1)
        if len(parts) == 2 and parts[0].strip() and parts[1].strip():
            expl = (
                f"Modifica la superficie de gobernanza {parts[1].strip()} "
                f"(regla {parts[0].strip()}); exige autorización humana explícita para fusionar."
            )
        else:
            expl = (
                f"Modifica la superficie de gobernanza {rest}; exige autorización humana "
                "explícita para fusionar."
            )
        return ExplainedRiskRule(code=raw, label="Superficie de gobernanza", explanation=expl)

    if raw.startswith("governance:uncertain_identity:"):
        reason = raw[len("governance:uncertain_identity:") :].strip() or "unknown"
        return ExplainedRiskRule(
            code=raw,
            label="Identidad incierta",
            explanation=(
                f"No se pudo verificar con certeza la identidad del destino ({reason}); "
                "auto-merge y fusión quedan bloqueados de forma segura."
            ),
        )

    return ExplainedRiskRule(
        code=raw,
        label="Regla de riesgo",
        explanation=f"Regla de riesgo activada: {raw}.",
    )


def summarize_verification_checks(evidence: VerificationEvidence | None) -> ChecksSummary:
    """Summarize passed and failed deterministic checks from a verification receipt."""
    if evidence is None or not evidence.checks:
        return ChecksSummary(
            total=0,
            passed_count=0,
            failed_count=0,
            passed_commands=(),
            failed_commands=(),
            summary="Sin comprobaciones registradas",
        )
    passed = tuple(c.command for c in evidence.checks if c.passed)
    failed = tuple(c.command for c in evidence.checks if not c.passed)
    total = len(evidence.checks)
    passed_count = len(passed)
    failed_count = len(failed)
    if failed_count == 0:
        noun = "comprobación superada" if total == 1 else "comprobaciones superadas"
        summary = f"{passed_count}/{total} {noun}"
    else:
        fail_word = "fallida" if failed_count == 1 else "fallidas"
        summary = f"{passed_count}/{total} superadas · {failed_count} {fail_word}"
    return ChecksSummary(
        total=total,
        passed_count=passed_count,
        failed_count=failed_count,
        passed_commands=passed,
        failed_commands=failed,
        summary=summary,
    )


_EXPLICIT_VERDICT_LINE_RE = re.compile(
    r"^\s*(?:>\s*)?(?:\*\*|`)?\s*(?:FINAL\s+)?VERDICT\s*:\s*"
    r"(REQUEST_CHANGES|CHANGES_REQUESTED|REJECTED|APPROVED|ESCALATE_SPEC)"
    r"\s*(?:\*\*|`)?\.?\s*$",
    re.IGNORECASE | re.MULTILINE,
)


def _has_unambiguous_changes_requested_verdict(summary: str | None) -> bool:
    """Return True only when summary carries an unambiguous changes-requested verdict line."""
    if not summary or not summary.strip():
        return False
    verdicts = {match.upper() for match in _EXPLICIT_VERDICT_LINE_RE.findall(summary)}
    if len(verdicts) != 1:
        return False
    verdict = next(iter(verdicts))
    return verdict in {"REQUEST_CHANGES", "CHANGES_REQUESTED", "REJECTED"}


def _parse_iso_dt(value: str | None) -> datetime | None:
    if not value or not value.strip():
        return None
    try:
        dt = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def resolve_tampering_audit_verdict(
    evidence: VerificationEvidence | None,
    step_runs: Sequence[StepRunRecord],
    *,
    evidence_stale: bool = False,
) -> TamperingAuditVerdict | None:
    """Resolve the last applicable Auditor verdict for a flagged tampering receipt."""
    if evidence is None or not evidence.tampering.is_flagged:
        return None

    if evidence.tampering.modified_check_configs or evidence.tampering.added_suppressions:
        return TamperingAuditVerdict(
            status="unavailable",
            label="Controles obligatorios debilitados",
            detail=(
                "Un agente no puede auto-autorizar rebajar ni suprimir controles "
                "obligatorios; este cambio requiere aprobación humana."
            ),
        )

    if evidence_stale or evidence.evidence_stale:
        return TamperingAuditVerdict(
            status="unavailable",
            label="Dictamen no vigente",
            detail=(
                "La evidencia está desactualizada; los dictámenes anteriores no avalan "
                "el candidato actual."
            ),
        )

    evidence_stage = evidence.stage_id.strip().lower()
    boundary_stages = _VERIFY_STAGE_IDS | _BUILD_STAGE_IDS
    if evidence_stage:
        boundary_stages = boundary_stages | {evidence_stage}

    last_boundary_idx = -1
    last_matching_evidence_idx = -1
    last_matching_evidence_step: StepRunRecord | None = None
    for idx, step in enumerate(step_runs):
        runner = (step.runner or "").strip().lower()
        if runner in _NON_EXEC_STEP_RUNNERS:
            continue
        stage = step.stage_id.strip().lower()
        if stage in boundary_stages:
            last_boundary_idx = idx
            if evidence_stage and stage == evidence_stage:
                last_matching_evidence_idx = idx
                last_matching_evidence_step = step

    recorded_dt = _parse_iso_dt(evidence.recorded_at)
    if evidence.attempt is not None:
        has_verified_boundary = (
            last_boundary_idx >= 0
            and last_matching_evidence_idx == last_boundary_idx
            and last_matching_evidence_step is not None
            and last_matching_evidence_step.attempt == evidence.attempt
        )
        raw_candidates: Sequence[StepRunRecord] = (
            step_runs[last_boundary_idx + 1 :] if has_verified_boundary else ()
        )
    elif evidence_stage:
        has_verified_boundary = False
        if last_boundary_idx >= 0 and last_matching_evidence_idx == last_boundary_idx:
            raw_candidates = step_runs[last_boundary_idx + 1 :]
        else:
            raw_candidates = ()
    else:
        has_verified_boundary = False
        if recorded_dt is None:
            raw_candidates = ()
        elif last_boundary_idx >= 0:
            raw_candidates = step_runs[last_boundary_idx + 1 :]
        else:
            raw_candidates = step_runs

    audit_steps = []
    for step in raw_candidates:
        runner = (step.runner or "").strip().lower()
        if runner != "rdd_gate" and runner in _AUXILIARY_STEP_RUNNERS:
            continue
        if step.stage_id.strip().lower() not in _AUDIT_STAGE_IDS:
            continue
        if (step.role or "").strip().lower() not in _AUDIT_ROLES:
            continue
        audit_steps.append(step)
    if not audit_steps:
        return TamperingAuditVerdict(
            status="unavailable",
            label="Dictamen no disponible",
            detail="No consta una auditoría independiente posterior a esta verificación.",
        )

    last_audit = audit_steps[-1]
    if not has_verified_boundary and recorded_dt is not None:
        step_dt = _parse_iso_dt(last_audit.created_at)
        if step_dt is None or step_dt < recorded_dt:
            return TamperingAuditVerdict(
                status="unavailable",
                label="Dictamen no disponible",
                detail="No consta una auditoría independiente posterior a esta verificación.",
            )
    last_runner = (last_audit.runner or "").strip().lower()
    status = last_audit.status.strip().lower()
    has_tech_error = last_audit.exit_code != 0 or bool(
        last_audit.error and last_audit.error.strip()
    )

    if last_runner == "rdd_gate" or status.startswith("skipped"):
        return TamperingAuditVerdict(
            status="unavailable",
            label="Revisión omitida",
            detail="La revisión independiente se omitió y no acredita aprobación.",
            stage_id=last_audit.stage_id,
            attempt=last_audit.attempt,
            recorded_at=last_audit.created_at or None,
        )

    if status in {"escalate", "escalated"}:
        return TamperingAuditVerdict(
            status="escalated",
            label="Escalado a especificación",
            detail="El Auditor escaló el candidato a revisión de especificación.",
            stage_id=last_audit.stage_id,
            attempt=last_audit.attempt,
            recorded_at=last_audit.created_at or None,
        )

    if status in {"request_changes", "changes_requested", "rejected"}:
        return TamperingAuditVerdict(
            status="changes_requested",
            label="Cambios solicitados",
            detail="El Auditor solicitó cambios sobre este candidato.",
            stage_id=last_audit.stage_id,
            attempt=last_audit.attempt,
            recorded_at=last_audit.created_at or None,
        )

    if status == "failure":
        if has_tech_error:
            return TamperingAuditVerdict(
                status="unavailable",
                label="Dictamen no disponible",
                detail="La auditoría terminó con un error técnico y no acredita aprobación.",
                stage_id=last_audit.stage_id,
                attempt=last_audit.attempt,
                recorded_at=last_audit.created_at or None,
            )
        if _has_unambiguous_changes_requested_verdict(last_audit.summary):
            return TamperingAuditVerdict(
                status="changes_requested",
                label="Cambios solicitados",
                detail="El Auditor solicitó cambios sobre este candidato.",
                stage_id=last_audit.stage_id,
                attempt=last_audit.attempt,
                recorded_at=last_audit.created_at or None,
            )
        return TamperingAuditVerdict(
            status="unavailable",
            label="Dictamen no disponible",
            detail="La auditoría finalizó sin un dictamen inequívoco y no acredita aprobación.",
            stage_id=last_audit.stage_id,
            attempt=last_audit.attempt,
            recorded_at=last_audit.created_at or None,
        )

    if status in {"success", "approved"} and not has_tech_error:
        return TamperingAuditVerdict(
            status="approved",
            label="Candidato aprobado por el Auditor",
            detail=(
                "El último paso del Auditor aprobó este candidato; el aviso permanece "
                "visible para tu revisión."
            ),
            stage_id=last_audit.stage_id,
            attempt=last_audit.attempt,
            recorded_at=last_audit.created_at or None,
        )

    return TamperingAuditVerdict(
        status="unavailable",
        label="Dictamen no disponible",
        detail="No hay un resultado concluyente del Auditor para este candidato.",
        stage_id=last_audit.stage_id,
        attempt=last_audit.attempt,
        recorded_at=last_audit.created_at or None,
    )


_TRANSIENT_PROGRESS_SENTENCE_RE = re.compile(
    r"^\s*(?:"
    r"Running\b[^\n.!?]*(?:suite|tests?|pytest|ruff|vitest|playwright|check)"
    r"[^\n.!?]*(?:[.!?]|(?=\n|$))"
    r"|Waiting\s+for\b[^\n.!?]*(?:complete|finish|run)[^\n.!?]*(?:[.!?]|(?=\n|$))"
    r"|Esperando\s+a\s+que\s+(?:finalice|termine|complete)[^\n.!?]*(?:[.!?]|(?=\n|$))"
    r")\s*",
    re.IGNORECASE,
)


def _truncate_change_summary(text: str) -> str:
    if len(text) <= _CHANGE_SUMMARY_LIMIT:
        return text
    budget = _CHANGE_SUMMARY_LIMIT - 1
    candidate = text[:budget]
    sentence_slice = text[: budget + 1]
    sentence_matches = [
        match for match in re.finditer(r"[.!?](?=\s)", sentence_slice) if match.end() <= budget
    ]
    if sentence_matches:
        cut = candidate[: sentence_matches[-1].end()].rstrip()
        if cut:
            return f"{cut}…"
    if " " in candidate:
        cut = candidate.rsplit(" ", 1)[0].rstrip(".,;:")
        if cut:
            return f"{cut}…"
    return f"{candidate}…"


def _sanitize_change_summary(raw: str | None) -> str:
    if not raw:
        return ""
    text = _CODE_FENCE_RE.sub(" ", raw)
    text = _CAPTURE_TAG_RE.sub(" ", text)
    text = _MD_HEADING_RE.sub("", text)
    text = _MD_BULLET_RE.sub("", text)
    text = text.replace("**", "").replace("`", "")
    while True:
        stripped_text = _TRANSIENT_PROGRESS_SENTENCE_RE.sub("", text, count=1)
        if stripped_text == text:
            break
        text = stripped_text
    text = _INTERNAL_LABEL_LINE_RE.sub("", text)
    while True:
        trimmed = _TRAILING_INTERNAL_LABEL_RE.sub("", text).strip()
        if trimmed == text:
            break
        text = trimmed
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return _truncate_change_summary(text)


def _is_construction_step(step: StepRunRecord) -> bool:
    runner = (step.runner or "").strip().lower()
    if runner in _AUXILIARY_STEP_RUNNERS:
        return False
    stage = step.stage_id.strip().lower()
    role = (step.role or "").strip().lower()
    return stage in _BUILD_STAGE_IDS or role in _BUILD_ROLES


def extract_change_summary(
    task_title: str,
    step_runs: Sequence[StepRunRecord],
) -> tuple[str, bool]:
    """Extract a brief sanitized summary of the latest candidate build or consolidation step."""
    last_build_index = -1
    for index, step in enumerate(step_runs):
        if _is_construction_step(step):
            last_build_index = index

    for step in reversed(step_runs[last_build_index + 1 :]):
        runner = (step.runner or "").strip().lower()
        if runner in _AUXILIARY_STEP_RUNNERS:
            continue
        if step.stage_id.strip().lower() not in _CONSOLIDATE_STAGE_IDS:
            continue
        if step.status.strip().lower() != "success":
            continue
        cleaned = _sanitize_change_summary(step.summary)
        if cleaned:
            return cleaned, False

    if last_build_index >= 0:
        last_build = step_runs[last_build_index]
        if last_build.status.strip().lower() == "success":
            cleaned = _sanitize_change_summary(last_build.summary)
            if cleaned:
                return cleaned, False

    safe_title = task_title.strip() or "Tarea sin título"
    return f"{safe_title} — Falta el detalle del cambio registrado.", True


def build_approval_summary(
    task_title: str,
    evidence: VerificationEvidence | None,
    step_runs: Sequence[StepRunRecord],
    *,
    evidence_stale: bool = False,
) -> ApprovalSummary:
    """Build a deterministic approval summary from receipt and step runs (zero I/O)."""
    change_summary, missing = extract_change_summary(task_title, step_runs)
    checks = summarize_verification_checks(evidence)
    risk_rules = (
        tuple(explain_risk_rule(rule) for rule in evidence.triggered_risk_rules)
        if evidence is not None
        else ()
    )
    risk_level = (
        evidence.risk_level.value
        if evidence is not None and evidence.risk_level is not None
        else None
    )
    if risk_level == RiskLevel.HIGH_RISK.value:
        risk_label = "Riesgo alto · requiere revisión humana"
    elif risk_level == RiskLevel.LOW_RISK.value:
        risk_label = "Riesgo bajo"
    else:
        risk_label = "Sin clasificación de riesgo"

    tampering_flagged = bool(evidence is not None and evidence.tampering.is_flagged)
    tampering_audit = resolve_tampering_audit_verdict(
        evidence, step_runs, evidence_stale=evidence_stale
    )
    return ApprovalSummary(
        change_summary=change_summary,
        change_summary_missing=missing,
        risk_level=risk_level,
        risk_label=risk_label,
        risk_rules=risk_rules,
        checks=checks,
        tampering_flagged=tampering_flagged,
        tampering_audit=tampering_audit,
    )


def approval_summary_to_dict(summary: ApprovalSummary) -> dict[str, Any]:
    """Convert ApprovalSummary into a JSON-serializable dictionary."""
    return {
        "change_summary": summary.change_summary,
        "change_summary_missing": summary.change_summary_missing,
        "risk_level": summary.risk_level,
        "risk_label": summary.risk_label,
        "risk_rules": [
            {
                "code": rule.code,
                "label": rule.label,
                "explanation": rule.explanation,
            }
            for rule in summary.risk_rules
        ],
        "checks": {
            "total": summary.checks.total,
            "passed_count": summary.checks.passed_count,
            "failed_count": summary.checks.failed_count,
            "passed_commands": list(summary.checks.passed_commands),
            "failed_commands": list(summary.checks.failed_commands),
            "summary": summary.checks.summary,
        },
        "tampering_flagged": summary.tampering_flagged,
        "tampering_audit": (
            {
                "status": summary.tampering_audit.status,
                "label": summary.tampering_audit.label,
                "detail": summary.tampering_audit.detail,
                "stage_id": summary.tampering_audit.stage_id,
                "attempt": summary.tampering_audit.attempt,
                "recorded_at": summary.tampering_audit.recorded_at,
            }
            if summary.tampering_audit is not None
            else None
        ),
    }
