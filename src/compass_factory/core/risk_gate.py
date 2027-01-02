"""Deterministic risk gate evaluating changed file paths and diff size."""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import PurePosixPath

from compass_factory.core.contract import ASSISTED
from compass_factory.core.criterion_evidence import contractual_visual_slugs
from compass_factory.core.models import (
    CriteriaContract,
    RddReviewPlan,
    RddReviewTier,
    RiskEvaluation,
    RiskLevel,
    RiskPolicyConfig,
    TamperingReport,
)

CANONICAL_4R_LENSES: tuple[str, ...] = ("risk", "resilience", "readability", "reliability")
_PASSIVE_DOC_EXTENSIONS: frozenset[str] = frozenset({".md", ".txt", ".rst", ".adoc"})
_ODD_RISK_ITEM_RE = re.compile(
    r"(?im)^\s*(?:[-*]\s*)?Risk:\s*item\s*([1-6])\s*(?:\(([^)\r\n]+)\)|:\s*([^\r\n]+))"
)


def parse_odd_risk_signal(text: str | None) -> tuple[int, str] | None:
    """Extract an ODD `Risk: item <1-6> (reason)` declaration, ignoring `Risk: none`."""
    if not text or not text.strip():
        return None
    matches = list(_ODD_RISK_ITEM_RE.finditer(text))
    if not matches:
        return None
    last = matches[-1]
    item_num = int(last.group(1))
    reason = (last.group(2) or last.group(3) or "").strip()
    return (item_num, reason or f"item {item_num}")


def _normalize_rel_path(path: str) -> str:
    """Normalize a repository-relative path using POSIX forward slashes."""
    cleaned = path.replace("\\", "/").strip()
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned


def _matches_protected_path(file_path: str, pattern: str) -> bool:
    """Return True if file_path matches an exact path, directory prefix, or basename."""
    norm_file = _normalize_rel_path(file_path)
    norm_pat = _normalize_rel_path(pattern)
    if not norm_file or not norm_pat:
        return False

    if norm_pat.endswith("/"):
        return norm_file.startswith(norm_pat)

    if "/" in norm_pat:
        return norm_file == norm_pat or norm_file.startswith(f"{norm_pat}/")

    return norm_file == norm_pat or PurePosixPath(norm_file).name == norm_pat


def evaluate_risk(
    changed_files: Sequence[str],
    added_lines: int,
    deleted_lines: int,
    policy: RiskPolicyConfig,
    tampering: TamperingReport | None = None,
    criteria: CriteriaContract | None = None,
    contract_rules: Sequence[str] = (),
    declared_high_risk: tuple[int, str] | None = None,
    evidence_gap: str | None = None,
    missing_captures: Sequence[str] = (),
) -> RiskEvaluation:
    """Classify a changeset as LOW_RISK or HIGH_RISK without I/O."""
    normalized_files = tuple(
        sorted({_normalize_rel_path(path) for path in changed_files if _normalize_rel_path(path)})
    )
    safe_added = max(0, added_lines)
    safe_deleted = max(0, deleted_lines)
    total_diff_lines = safe_added + safe_deleted

    risk_triggered: list[str] = []
    if declared_high_risk is not None:
        item, reason = declared_high_risk
        risk_triggered.append(f"odd_high_risk:item_{item}:{reason.strip() or f'item {item}'}")
    for file_path in normalized_files:
        for pattern in policy.protected_paths:
            if _matches_protected_path(file_path, pattern):
                risk_triggered.append(f"protected_path:{pattern}:{file_path}")

    if total_diff_lines > policy.max_diff_lines:
        risk_triggered.append(f"max_diff_lines:{total_diff_lines}>{policy.max_diff_lines}")

    if tampering is not None and tampering.flagged:
        if tampering.reasons:
            for reason in tampering.reasons:
                risk_triggered.append(f"test_tampering:{reason}")
        else:
            risk_triggered.append("test_tampering:flagged")

    criteria_rules: list[str] = []
    if criteria is not None:
        if criteria.has_essential_manual_only:
            criteria_rules.append("criteria:essential-manual-only")
        if criteria.has_essential_visual_check:
            criteria_rules.append("criteria:essential-visual-check")
        if criteria.validation_issues:
            criteria_rules.append("criteria:validation-issues")
    if evidence_gap is not None:
        # Missing proof does not make the change dangerous, but a person has to accept it.
        criteria_rules.append(evidence_gap)
    if evidence_gap is None and criteria is not None and missing_captures:
        essential_views = set(contractual_visual_slugs(criteria, essential_only=True))
        if essential_views and any(slug in essential_views for slug in missing_captures):
            if "evidence:missing-capture" not in criteria_rules:
                criteria_rules.append("evidence:missing-capture")
    for rule in contract_rules:
        # Assisted work only loses the automatic merge. Leaving the agreed scope stops the task.
        (criteria_rules if rule == ASSISTED else risk_triggered).append(rule)
    all_triggered = [*risk_triggered, *criteria_rules]

    if risk_triggered:
        return RiskEvaluation(
            level=RiskLevel.HIGH_RISK,
            requires_human_approval=True,
            auto_merge_allowed=False,
            changed_files=normalized_files,
            added_lines=safe_added,
            deleted_lines=safe_deleted,
            total_diff_lines=total_diff_lines,
            triggered_rules=tuple(all_triggered),
        )

    if criteria_rules:
        return RiskEvaluation(
            level=RiskLevel.LOW_RISK,
            requires_human_approval=True,
            auto_merge_allowed=False,
            changed_files=normalized_files,
            added_lines=safe_added,
            deleted_lines=safe_deleted,
            total_diff_lines=total_diff_lines,
            triggered_rules=tuple(criteria_rules),
        )

    return RiskEvaluation(
        level=RiskLevel.LOW_RISK,
        requires_human_approval=not policy.auto_merge_low_risk,
        auto_merge_allowed=policy.auto_merge_low_risk,
        changed_files=normalized_files,
        added_lines=safe_added,
        deleted_lines=safe_deleted,
        total_diff_lines=total_diff_lines,
        triggered_rules=(),
    )


def evaluate_rdd_review_plan(
    changed_files: Sequence[str],
    added_lines: int,
    deleted_lines: int,
    policy: RiskPolicyConfig,
    tampering: TamperingReport | None = None,
    declared_high_risk: tuple[int, str] | None = None,
) -> RddReviewPlan:
    """Derive proportional 4R RDD review tier and lenses from a candidate diff."""
    evaluation = evaluate_risk(
        changed_files,
        added_lines,
        deleted_lines,
        policy,
        tampering=tampering,
        declared_high_risk=declared_high_risk,
    )

    # Evaluate HIGH_RISK before doc-extension passive bypass so protected docs (e.g. AGENTS.md)
    # never skip independent review.
    if evaluation.level == RiskLevel.HIGH_RISK:
        rules_desc = ", ".join(evaluation.triggered_rules)
        return RddReviewPlan(
            tier=RddReviewTier.HIGH,
            lenses=CANONICAL_4R_LENSES,
            skip_reviewer=False,
            risk_evaluation=evaluation,
            reason=f"High-risk diff ({rules_desc}); running full 4R RDD review.",
        )

    if not evaluation.changed_files or all(
        PurePosixPath(path).suffix.lower() in _PASSIVE_DOC_EXTENSIONS
        for path in evaluation.changed_files
    ):
        reason = (
            "Empty diff; PASSIVE tier skips RDD reviewer."
            if not evaluation.changed_files
            else "Non-protected docs-only diff; PASSIVE tier skips RDD reviewer."
        )
        return RddReviewPlan(
            tier=RddReviewTier.PASSIVE,
            lenses=(),
            skip_reviewer=True,
            risk_evaluation=evaluation,
            reason=reason,
        )

    return RddReviewPlan(
        tier=RddReviewTier.MEDIUM,
        lenses=("reliability",),
        skip_reviewer=False,
        risk_evaluation=evaluation,
        reason="Bounded non-protected code diff; MEDIUM tier runs reliability lens.",
    )
