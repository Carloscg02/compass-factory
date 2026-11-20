"""Deterministic risk gate evaluating changed file paths and diff size."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import PurePosixPath

from compass_factory.core.models import RiskEvaluation, RiskLevel, RiskPolicyConfig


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
) -> RiskEvaluation:
    """Classify a changeset as LOW_RISK or HIGH_RISK without I/O."""
    normalized_files = tuple(
        sorted({_normalize_rel_path(path) for path in changed_files if _normalize_rel_path(path)})
    )
    safe_added = max(0, added_lines)
    safe_deleted = max(0, deleted_lines)
    total_diff_lines = safe_added + safe_deleted

    triggered: list[str] = []
    for file_path in normalized_files:
        for pattern in policy.protected_paths:
            if _matches_protected_path(file_path, pattern):
                triggered.append(f"protected_path:{pattern}:{file_path}")

    if total_diff_lines > policy.max_diff_lines:
        triggered.append(f"max_diff_lines:{total_diff_lines}>{policy.max_diff_lines}")

    if triggered:
        return RiskEvaluation(
            level=RiskLevel.HIGH_RISK,
            requires_human_approval=True,
            auto_merge_allowed=False,
            changed_files=normalized_files,
            added_lines=safe_added,
            deleted_lines=safe_deleted,
            total_diff_lines=total_diff_lines,
            triggered_rules=tuple(triggered),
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
