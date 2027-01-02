"""Pure merge governance policy for self-improvements and governance surfaces (no I/O)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import PurePosixPath
from urllib.parse import urlparse

from compass_factory.core.models import (
    DEFAULT_PROTECTED_GOVERNANCE_SURFACES,
    GovernanceConfig,
    MergeAuthorization,
    MergeAuthorizationError,
    MergeGovernanceEvaluation,
    MergeGovernanceReceipt,
    RepoIdentity,
)

PROTECTED_PACKAGE_MARKERS: frozenset[str] = frozenset({"compass-factory", "compass-harness"})

_AGENT_ACTOR_TOKENS: frozenset[str] = frozenset(
    {
        "agent",
        "agents",
        "ai",
        "auto",
        "auto_merge",
        "automerge",
        "bot",
        "builder",
        "auditor",
        "spec_writer",
        "explorer",
        "reviewer",
        "consolidator",
        "refuter",
        "discovery",
        "worker",
        "orchestrator",
        "factory",
        "system",
        "llm",
        "codex",
        "claude",
        "opencode",
        "agy",
        "antigravity",
    }
)

_SCP_REMOTE_RE = re.compile(r"^(?:[A-Za-z0-9._-]+@)?([A-Za-z0-9.-]+\.[A-Za-z]{2,}):(.+)$")
_BARE_SLUG_RE = re.compile(
    r"^([A-Za-z0-9.-]+\.[A-Za-z]{2,})/([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+)$"
)
_HEX_SHA_RE = re.compile(r"^[0-9a-f]{7,64}$", re.IGNORECASE)
_PR_PATH_RE = re.compile(r"^(.*?)/(?:pull|pulls)/(\d+)(?:/.*)?$", re.IGNORECASE)
_MR_PATH_RE = re.compile(r"^(.*?)/-/merge_requests/(\d+)(?:/.*)?$", re.IGNORECASE)


def _normalize_rel_path(path: str) -> str:
    cleaned = path.replace("\\", "/").strip()
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned


def _normalize_local_path_token(raw: str) -> str:
    cleaned = raw.replace("\\", "/").strip()
    while len(cleaned) > 1 and cleaned.endswith("/"):
        cleaned = cleaned[:-1]
    if cleaned.endswith("/.git"):
        cleaned = cleaned[: -len("/.git")]
    return cleaned


def _strip_repo_suffix(path_part: str) -> str | None:
    cleaned = path_part.strip().strip("/")
    if not cleaned or any(ch.isspace() for ch in cleaned):
        return None
    segments = [seg for seg in cleaned.split("/") if seg]
    if len(segments) < 2 or any(seg in {".", ".."} for seg in segments):
        return None
    # Strip trailing PR/MR segments if present
    joined = "/".join(segments)
    pr_match = _PR_PATH_RE.match(joined)
    if pr_match:
        joined = pr_match.group(1)
    else:
        mr_match = _MR_PATH_RE.match(joined)
        if mr_match:
            joined = mr_match.group(1)
    if joined.lower().endswith(".git"):
        joined = joined[:-4]
    final_segments = [seg for seg in joined.strip("/").split("/") if seg]
    if len(final_segments) < 2 or any(seg in {".", ".."} for seg in final_segments):
        return None
    return "/".join(final_segments).lower()


def normalize_repo_remote(raw: str | None) -> str | None:
    """Normalize HTTPS/SSH/PR URLs or canonical slugs to lowercase host/owner/repo."""
    if not raw or not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    if not cleaned or any(ch.isspace() for ch in cleaned):
        return None
    if cleaned.startswith("file://") or cleaned.startswith("/") or cleaned.startswith("./"):
        return None
    if ".." in cleaned:
        return None

    # Handle URL schemes (https://, http://, ssh://, git://)
    if "://" in cleaned:
        parsed = urlparse(cleaned)
        scheme = parsed.scheme.lower()
        if scheme not in {"http", "https", "ssh", "git"}:
            return None
        if parsed.query or parsed.fragment:
            return None
        host = (parsed.hostname or "").strip().lower()
        if not host or "." not in host:
            return None
        repo_path = _strip_repo_suffix(parsed.path)
        if repo_path is None:
            return None
        return f"{host}/{repo_path}"

    # Handle SCP-style SSH remote: git@github.com:org/repo.git
    scp_match = _SCP_REMOTE_RE.match(cleaned)
    if scp_match:
        host = scp_match.group(1).strip().lower()
        repo_path = _strip_repo_suffix(scp_match.group(2))
        if repo_path is None:
            return None
        return f"{host}/{repo_path}"

    # Handle canonical slug: github.com/owner/repo
    slug_match = _BARE_SLUG_RE.match(cleaned)
    if slug_match:
        host = slug_match.group(1).strip().lower()
        repo_path = _strip_repo_suffix(slug_match.group(2))
        if repo_path is None:
            return None
        return f"{host}/{repo_path}"

    return None


def extract_pr_repo_slug(pr_url: str | None) -> str | None:
    """Extract normalized host/owner/repo from a Pull Request / Merge Request URL."""
    if not pr_url or not isinstance(pr_url, str):
        return None
    cleaned = pr_url.strip()
    if not cleaned or "://" not in cleaned:
        return None
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() not in {"http", "https"}:
        return None
    path_clean = parsed.path.strip("/")
    if not (_PR_PATH_RE.match(path_clean) or _MR_PATH_RE.match(path_clean)):
        return None
    return normalize_repo_remote(f"{parsed.scheme}://{parsed.netloc}/{path_clean}")


def normalize_package_marker(name: str | None) -> str:
    """Normalize a package marker name for protected repo comparison."""
    if not name:
        return ""
    return name.strip().lower().replace("_", "-")


def is_valid_human_actor(actor: str | None) -> bool:
    """Check the channel's operator label, never use it as authentication."""
    if not isinstance(actor, str):
        return False
    channel, _, principal = actor.strip().casefold().partition(":")
    if channel == "web":
        return principal == "operator"
    if channel == "mcp":
        return principal == "operator+hitl"
    if channel == "telegram":
        return bool(re.fullmatch(r"-?[1-9][0-9]*", principal))
    if channel != "cli" or not re.fullmatch(r"[a-z0-9_][a-z0-9_.@-]*", principal):
        return False
    return principal not in _AGENT_ACTOR_TOKENS and not (
        set(re.split(r"[_.@-]+", principal)) & _AGENT_ACTOR_TOKENS
    )


def effective_protected_surfaces(governance: GovernanceConfig) -> tuple[str, ...]:
    """Return immutable default governance surfaces unioned with configured additions."""
    merged: list[str] = []
    seen: set[str] = set()
    for raw in (*DEFAULT_PROTECTED_GOVERNANCE_SURFACES, *governance.protected_surfaces):
        norm = _normalize_rel_path(raw)
        if norm and norm not in seen:
            seen.add(norm)
            merged.append(norm)
    return tuple(merged)


def match_protected_surface(
    file_path: str,
    patterns: Sequence[str] = DEFAULT_PROTECTED_GOVERNANCE_SURFACES,
) -> str | None:
    """Return the first protected governance surface pattern matching file_path, or None."""
    norm_file = _normalize_rel_path(file_path)
    if not norm_file:
        return None
    for raw_pattern in patterns:
        norm_pat = _normalize_rel_path(raw_pattern)
        if not norm_pat:
            continue
        if norm_pat.endswith("/"):
            if norm_file.startswith(norm_pat):
                return norm_pat
            continue
        if "/" in norm_pat:
            if norm_file == norm_pat or norm_file.startswith(f"{norm_pat}/"):
                return norm_pat
            continue
        if norm_file == norm_pat or PurePosixPath(norm_file).name == norm_pat:
            return norm_pat
    return None


def _has_remote_policy_entries(governance: GovernanceConfig) -> bool:
    return any(normalize_repo_remote(entry) is not None for entry in governance.protected_repos)


def _match_protected_repos(
    governance: GovernanceConfig,
    repo_identity: RepoIdentity | None,
    *,
    runtime_common_dir: str | None = None,
    resolved_protected_paths: Sequence[str] = (),
) -> tuple[str, ...]:
    if repo_identity is None:
        return ()

    matched: list[str] = []
    seen: set[str] = set()

    def _add(label: str) -> None:
        if label and label not in seen:
            seen.add(label)
            matched.append(label)

    for marker in repo_identity.package_markers:
        norm_marker = normalize_package_marker(marker)
        if norm_marker in PROTECTED_PACKAGE_MARKERS:
            _add(f"marker:{norm_marker}")

    if repo_identity.runtime_repo_match:
        _add("runtime_repo")

    common_norm = (
        _normalize_local_path_token(repo_identity.git_common_dir)
        if repo_identity.git_common_dir
        else ""
    )
    wt_common_norm = (
        _normalize_local_path_token(repo_identity.worktree_common_dir)
        if repo_identity.worktree_common_dir
        else ""
    )
    repo_norm = _normalize_local_path_token(repo_identity.repo_path)
    local_candidates = {c for c in (common_norm, wt_common_norm, repo_norm) if c}

    if runtime_common_dir:
        runtime_norm = _normalize_local_path_token(runtime_common_dir)
        if runtime_norm and runtime_norm in local_candidates:
            _add(f"runtime:{runtime_norm}")

    for entry in (*resolved_protected_paths, *governance.protected_repos):
        remote_slug = normalize_repo_remote(entry)
        if remote_slug is not None:
            if repo_identity.normalized_remote and repo_identity.normalized_remote == remote_slug:
                _add(remote_slug)
        else:
            entry_norm = _normalize_local_path_token(entry)
            if entry_norm and entry_norm in local_candidates:
                _add(entry_norm)

    return tuple(matched)


def _evaluate_identity_uncertainty(
    governance: GovernanceConfig,
    repo_identity: RepoIdentity | None,
    *,
    pr_url: str | None = None,
    require_remote_identity: bool = False,
    for_merge: bool = False,
    diff_inspection_failed: bool = False,
) -> tuple[str, ...]:
    reasons: list[str] = []
    if diff_inspection_failed:
        reasons.append("diff_inspection_failed")

    strict_identity = (
        governance.require_verified_repo_identity or for_merge or require_remote_identity
    )
    has_remote_policy = _has_remote_policy_entries(governance)

    if repo_identity is None:
        if strict_identity or has_remote_policy:
            reasons.append("missing_repo_identity")
        return tuple(dict.fromkeys(reasons))

    # Structural contradictions, ambiguities, and unnormalizable remotes ALWAYS fail closed,
    # even when require_verified_repo_identity is disabled during automatic evaluation.
    for issue in repo_identity.identity_issues:
        clean = issue.strip()
        if not clean:
            continue
        reasons.append(clean)

    if not repo_identity.git_common_dir:
        reasons.append("missing_git_common_dir")

    if (
        repo_identity.worktree_common_dir
        and repo_identity.git_common_dir
        and _normalize_local_path_token(repo_identity.worktree_common_dir)
        != _normalize_local_path_token(repo_identity.git_common_dir)
    ):
        reasons.append("worktree_repo_mismatch")

    if repo_identity.remote_url and not repo_identity.normalized_remote:
        reasons.append("unnormalizable_remote")

    effective_pr_slug = extract_pr_repo_slug(pr_url) if pr_url else None
    if effective_pr_slug is not None and repo_identity.normalized_remote is not None:
        if effective_pr_slug != repo_identity.normalized_remote:
            reasons.append("pr_url_remote_mismatch")
    elif (
        repo_identity.pr_url_remote
        and repo_identity.normalized_remote
        and repo_identity.pr_url_remote != repo_identity.normalized_remote
    ):
        reasons.append("pr_url_remote_mismatch")

    if has_remote_policy and not repo_identity.normalized_remote:
        reasons.append("missing_remote_for_remote_policy")
    elif require_remote_identity and not repo_identity.normalized_remote:
        reasons.append("missing_remote_identity")

    if for_merge:
        if not repo_identity.head_sha:
            reasons.append("missing_head_sha")
        if repo_identity.is_dirty:
            reasons.append("dirty_worktree")

    # Deduplicate while preserving order
    return tuple(dict.fromkeys(reasons))


def evaluate_merge_governance(
    changed_files: Sequence[str],
    governance: GovernanceConfig,
    *,
    repo_identity: RepoIdentity | None = None,
    pr_url: str | None = None,
    require_remote_identity: bool = False,
    for_merge: bool = False,
    runtime_common_dir: str | None = None,
    resolved_protected_paths: Sequence[str] = (),
    diff_inspection_failed: bool = False,
) -> MergeGovernanceEvaluation:
    """Deterministically evaluate whether a changeset/repo requires explicit human merge."""
    matched_repos = _match_protected_repos(
        governance,
        repo_identity,
        runtime_common_dir=runtime_common_dir,
        resolved_protected_paths=resolved_protected_paths,
    )

    surfaces = effective_protected_surfaces(governance)
    matched_surfaces: list[str] = []
    surface_reasons: list[str] = []
    for raw_file in sorted(
        {_normalize_rel_path(f) for f in changed_files if _normalize_rel_path(f)}
    ):
        pattern = match_protected_surface(raw_file, surfaces)
        if pattern is not None:
            matched_surfaces.append(raw_file)
            surface_reasons.append(f"governance:protected_surface:{pattern}:{raw_file}")

    uncertainty_reasons = _evaluate_identity_uncertainty(
        governance,
        repo_identity,
        pr_url=pr_url,
        require_remote_identity=require_remote_identity,
        for_merge=for_merge,
        diff_inspection_failed=diff_inspection_failed,
    )

    triggered: list[str] = []
    for repo_match in matched_repos:
        triggered.append(f"governance:protected_repo:{repo_match}")
    triggered.extend(surface_reasons)
    for reason in uncertainty_reasons:
        triggered.append(f"governance:uncertain_identity:{reason}")

    target_id = repo_identity.canonical_id if repo_identity is not None else "unknown"
    identity_verified = len(uncertainty_reasons) == 0

    if matched_repos:
        classification = "protected_repo"
        protected = True
    elif matched_surfaces:
        classification = "protected_surface"
        protected = True
    elif uncertainty_reasons:
        classification = "uncertain_identity"
        protected = False
    else:
        classification = "unprotected"
        protected = False

    requires_explicit = bool(matched_repos or matched_surfaces or uncertainty_reasons)
    return MergeGovernanceEvaluation(
        classification=classification,
        protected=protected,
        identity_verified=identity_verified,
        requires_explicit_merge_approval=requires_explicit,
        auto_merge_allowed=not requires_explicit,
        target_repo_identity=target_id,
        triggered_reasons=tuple(triggered),
        matched_surfaces=tuple(matched_surfaces),
        matched_repos=matched_repos,
        uncertainty_reasons=uncertainty_reasons,
    )


def build_merge_governance_receipt(
    evaluation: MergeGovernanceEvaluation,
    *,
    candidate_head_sha: str | None = None,
    candidate_digest: str | None = None,
    pr_url: str | None = None,
    approved_by: str | None = None,
    decision: str | None = None,
    recorded_at: str | None = None,
) -> MergeGovernanceReceipt:
    """Build a persistable MergeGovernanceReceipt from an evaluation result."""
    return MergeGovernanceReceipt(
        classification=evaluation.classification,
        requires_human_merge_approval=evaluation.requires_explicit_merge_approval,
        target_repo_identity=evaluation.target_repo_identity,
        candidate_head_sha=candidate_head_sha,
        candidate_digest=candidate_digest,
        pr_url=pr_url,
        triggered_reasons=evaluation.triggered_reasons,
        identity_verified=evaluation.identity_verified,
        approved_by=approved_by,
        decision=decision,
        recorded_at=recorded_at or datetime.now(UTC).isoformat(),
    )


def revisions_match(
    expected: str | None,
    actual: str | None,
    *,
    allow_prefix: bool = False,
) -> bool:
    """Compare Git commit SHAs (full exact match by default, or 12-character Telegram prefix)."""
    if not expected or not actual:
        return False
    exp = expected.strip().lower()
    act = actual.strip().lower()
    if not _HEX_SHA_RE.fullmatch(act) or len(act) not in {40, 64}:
        return False
    if exp == act:
        return True
    if allow_prefix and len(exp) == 12 and act.startswith(exp):
        return True
    return False


def validate_merge_authorization(
    authorization: MergeAuthorization | None,
    *,
    current_head_sha: str | None,
    current_pr_url: str | None = None,
    current_candidate_digest: str | None = None,
    current_repo_identity: str | None = None,
    allow_sha_prefix: bool = False,
) -> None:
    """Verify explicit human merge authorization against current PR and revision state."""
    if authorization is None:
        raise MergeAuthorizationError(
            "Explicit human merge authorization is required for this target.",
            status_code=403,
            reason_code="missing_authorization",
        )
    if not is_valid_human_actor(authorization.approved_by):
        raise MergeAuthorizationError(
            f"Actor '{authorization.approved_by}' is not authorized to approve a merge.",
            status_code=403,
            reason_code="invalid_human_actor",
        )
    if not authorization.head_sha or not current_head_sha:
        raise MergeAuthorizationError(
            "Missing candidate HEAD SHA for merge authorization verification.",
            status_code=409,
            reason_code="missing_head_sha",
        )
    if not revisions_match(
        authorization.head_sha,
        current_head_sha,
        allow_prefix=allow_sha_prefix,
    ):
        raise MergeAuthorizationError(
            f"Merge authorization invalidated: authorized revision '{authorization.head_sha}' "
            f"does not match current revision '{current_head_sha}'.",
            status_code=409,
            reason_code="revision_mismatch",
        )
    if (
        not authorization.pr_url
        or not current_pr_url
        or authorization.pr_url.strip().rstrip("/") != current_pr_url.strip().rstrip("/")
    ):
        raise MergeAuthorizationError(
            f"Merge authorization invalidated: authorized PR '{authorization.pr_url}' "
            f"does not match current PR '{current_pr_url}'.",
            status_code=409,
            reason_code="pr_url_mismatch",
        )
    if (
        authorization.candidate_digest
        and authorization.candidate_digest.strip() != (current_candidate_digest or "").strip()
    ):
        raise MergeAuthorizationError(
            "Merge authorization invalidated: candidate digest changed after approval.",
            status_code=409,
            reason_code="candidate_digest_mismatch",
        )
    if (
        authorization.repo_identity
        and authorization.repo_identity.strip() != (current_repo_identity or "").strip()
    ):
        raise MergeAuthorizationError(
            f"Merge authorization invalidated: repo identity '{authorization.repo_identity}' "
            f"does not match '{current_repo_identity}'.",
            status_code=409,
            reason_code="repo_identity_mismatch",
        )


def authorize_reviewed_merge(
    *,
    reviewed: MergeGovernanceReceipt | None,
    actor: str | None,
    expected_revision: str | None,
    expected_pr_url: str | None,
    allow_revision_prefix: bool,
    evaluation: MergeGovernanceEvaluation,
    head_sha: str | None,
    digest: str | None,
    pr_url: str | None,
    note: str,
) -> MergeAuthorization:
    """Bind the operator's request to the gate snapshot, never to a replacement HEAD."""
    if not is_valid_human_actor(actor):
        raise MergeAuthorizationError(
            "Explicit human operator identity required to merge protected target.",
            status_code=403,
            reason_code="invalid_human_actor",
        )
    if not evaluation.identity_verified or not reviewed or not reviewed.identity_verified:
        raise MergeAuthorizationError(
            "Cannot verify the repository and reviewed candidate.", reason_code="uncertain_identity"
        )
    if not revisions_match(
        expected_revision, reviewed.candidate_head_sha, allow_prefix=allow_revision_prefix
    ):
        raise MergeAuthorizationError(
            "Expected revision is missing or differs from the reviewed candidate.",
            reason_code="revision_mismatch",
        )
    if not reviewed.pr_url or (
        expected_pr_url is not None
        and expected_pr_url.strip().rstrip("/") != reviewed.pr_url.strip().rstrip("/")
    ):
        raise MergeAuthorizationError(
            "PR is missing or differs from the reviewed PR.", reason_code="pr_url_mismatch"
        )
    authorization = MergeAuthorization(
        approved_by=actor or "",
        head_sha=reviewed.candidate_head_sha or "",
        pr_url=reviewed.pr_url,
        repo_identity=reviewed.target_repo_identity,
        candidate_digest=reviewed.candidate_digest,
        note=note,
        approved_at=datetime.now(UTC).isoformat(),
    )
    validate_merge_authorization(
        authorization,
        current_head_sha=head_sha,
        current_pr_url=pr_url,
        current_candidate_digest=digest,
        current_repo_identity=evaluation.target_repo_identity,
    )
    return authorization
