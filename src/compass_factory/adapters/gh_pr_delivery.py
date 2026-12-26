"""GitHub CLI (gh) + safe git push implementation of PrDeliveryPort."""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path

from compass_factory.core.merge_governance import (
    extract_pr_repo_slug,
    is_valid_human_actor,
    normalize_repo_remote,
    revisions_match,
)
from compass_factory.core.models import (
    DeliveryConfig,
    MergeAuthorization,
    PrDeliveryResult,
)
from compass_factory.ports.pr_delivery import PrDeliveryError

_FACTORY_BRANCH_PREFIX = "factory/"
_ACCEPTANCE_COMMENT_MARKER = "<!-- compass-factory-acceptance -->"
_AUTO_MERGE_FALLBACK_PATTERNS: tuple[str, ...] = (
    "not mergeable",
    "required status",
    "status check",
    "base branch policy",
    "branch protection",
    "auto-merge",
    "--auto",
)


def _acceptance_section(body: str) -> str:
    """Extract the acceptance receipt rendered by format_pr_evidence_markdown."""
    header = "\n### Acceptance\n"
    _, found, content = body.replace("\r\n", "\n").rpartition(header)
    fingerprint_label = "\n- **Suite fingerprint**: "
    feedback, fingerprint_found, metadata = content.partition(fingerprint_label)
    if not found or not fingerprint_found:
        return ""
    fingerprint, _, remaining = metadata.partition("\n")
    candidate, _, _ = remaining.partition("\n")
    section = f"{header.strip()}\n{feedback}{fingerprint_label}{fingerprint}"
    if candidate.startswith("- **Evaluated candidate**: "):
        section = f"{section}\n{candidate}"
    return section


def _validate_factory_branch(branch_name: str) -> None:
    """Enforce that only safe factory/* branches can ever be pushed remotely."""
    if not branch_name.startswith(_FACTORY_BRANCH_PREFIX):
        raise PrDeliveryError(
            f"Refusing to push non-factory branch '{branch_name}'. "
            "Branch must start with 'factory/'."
        )
    if len(branch_name) <= len(_FACTORY_BRANCH_PREFIX):
        raise PrDeliveryError("Refusing to push empty factory branch name.")
    if any(ch.isspace() for ch in branch_name) or ".." in branch_name:
        raise PrDeliveryError(f"Unsafe branch name '{branch_name}' rejected.")


def _validate_pr_url_matches_repo(pr_url: str, expected_repo_remote: str | None) -> None:
    """Fail closed when a PR URL does not belong to the verified repository remote."""
    if not expected_repo_remote:
        return
    expected_slug = normalize_repo_remote(expected_repo_remote)
    if expected_slug is None:
        raise PrDeliveryError(
            f"Refusing delivery: expected repository remote '{expected_repo_remote}' "
            "could not be normalized.",
            reason_code="unnormalizable_remote",
            status_code=409,
        )
    pr_slug = extract_pr_repo_slug(pr_url)
    if pr_slug is None or pr_slug != expected_slug:
        raise PrDeliveryError(
            f"Refusing delivery: PR '{pr_url}' ({pr_slug or 'unparseable'}) does not "
            f"match verified repository '{expected_slug}'.",
            reason_code="pr_url_remote_mismatch",
            status_code=409,
        )


class GhPrDelivery:
    """Safe remote delivery adapter using `git push` (no --force) and `gh pr`."""

    def __init__(self, timeout_sec: int = 120) -> None:
        self._timeout_sec = timeout_sec

    def _run_cmd(
        self,
        cmd: list[str],
        *,
        cwd: Path | None = None,
    ) -> subprocess.CompletedProcess[str]:
        try:
            return subprocess.run(
                cmd,
                cwd=cwd,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=self._timeout_sec,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise PrDeliveryError(f"Command failed ({' '.join(cmd)}): {exc}") from exc

    def _run_checked(self, cmd: list[str], *, cwd: Path | None = None) -> str:
        proc = self._run_cmd(cmd, cwd=cwd)
        if proc.returncode != 0:
            detail = proc.stderr.strip() or proc.stdout.strip() or f"exit code {proc.returncode}"
            raise PrDeliveryError(f"Command failed ({' '.join(cmd)}): {detail}")
        return proc.stdout.strip()

    def _push_branch(self, worktree_path: Path, remote: str, branch_name: str) -> None:
        cmd = ["git", "-C", str(worktree_path), "push", "-u", remote, branch_name]
        self._run_checked(cmd)

    def _view_existing_pr(
        self, worktree_path: Path, ref_or_url: str
    ) -> tuple[str, bool, str, str | None] | None:
        proc = self._run_cmd(
            ["gh", "pr", "view", ref_or_url, "--json", "url,isDraft,state,headRefOid"],
            cwd=worktree_path,
        )
        if proc.returncode != 0:
            return None
        try:
            payload = json.loads(proc.stdout)
        except json.JSONDecodeError as exc:
            raise PrDeliveryError(f"Invalid JSON from `gh pr view`: {exc}") from exc
        if not isinstance(payload, dict) or not payload.get("url"):
            return None
        state = str(payload.get("state", "OPEN") or "OPEN").upper()
        raw_oid = payload.get("headRefOid")
        head_ref_oid = (
            str(raw_oid).strip() if isinstance(raw_oid, str) and raw_oid.strip() else None
        )
        return str(payload["url"]), bool(payload.get("isDraft", False)), state, head_ref_oid

    def state(self, repo: Path, branch: str) -> tuple[str, str] | None:
        """The PR of a branch and whether it is OPEN, MERGED or CLOSED."""
        found = self._view_existing_pr(repo, branch)
        return (found[0], found[2]) if found else None

    def _create_pr(
        self,
        *,
        worktree_path: Path,
        branch_name: str,
        title: str,
        body: str,
        delivery_config: DeliveryConfig,
        draft: bool,
    ) -> str:
        cmd = [
            "gh",
            "pr",
            "create",
            "--head",
            branch_name,
            "--title",
            title,
            "--body",
            body,
        ]
        if delivery_config.base_branch:
            cmd.extend(["--base", delivery_config.base_branch])
        if draft:
            cmd.append("--draft")
        stdout = self._run_checked(cmd, cwd=worktree_path)
        lines = [line.strip() for line in stdout.splitlines() if line.strip()]
        if not lines:
            raise PrDeliveryError("`gh pr create` succeeded without returning a PR URL.")
        return lines[-1]

    def _publish_acceptance_update(self, worktree_path: Path, pr_url: str, section: str) -> None:
        raw = self._run_checked(
            ["gh", "pr", "view", pr_url, "--json", "body,comments"], cwd=worktree_path
        )
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise PrDeliveryError(f"Invalid JSON from `gh pr view`: {exc}") from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("comments"), list):
            raise PrDeliveryError("Missing comments in `gh pr view` response.")

        latest_section = _acceptance_section(payload.get("body") or "")
        for comment in reversed(payload["comments"]):
            comment_body = comment.get("body") or ""
            if comment_body.startswith(_ACCEPTANCE_COMMENT_MARKER):
                latest_section = _acceptance_section(comment_body)
                break
        if latest_section == section:
            return

        date = datetime.now(UTC).date().isoformat()
        comment = f"{_ACCEPTANCE_COMMENT_MARKER}\nAcceptance evidence · {date} UTC\n\n{section}"
        self._run_checked(["gh", "pr", "comment", pr_url, "--body", comment], cwd=worktree_path)

    def _merge_pr(
        self,
        *,
        worktree_path: Path,
        pr_url: str,
        delivery_config: DeliveryConfig,
        approved_head: str | None = None,
    ) -> tuple[bool, str]:
        base_flags = [f"--{delivery_config.merge_method}"]
        if delivery_config.delete_branch_on_merge:
            base_flags.append("--delete-branch")
        if approved_head:
            base_flags.extend(["--match-head-commit", approved_head])

        direct_cmd = ["gh", "pr", "merge", pr_url, *base_flags]
        try:
            self._run_checked(direct_cmd, cwd=worktree_path)
            return True, "pr_merged"
        except PrDeliveryError as exc:
            msg_lower = str(exc).lower()
            if "already merged" in msg_lower or "is already merged" in msg_lower:
                return True, "already_merged"
            if (
                approved_head
                or "conflict" in msg_lower
                or not any(pattern in msg_lower for pattern in _AUTO_MERGE_FALLBACK_PATTERNS)
            ):
                raise
            auto_cmd = ["gh", "pr", "merge", pr_url, "--auto", *base_flags]
            self._run_checked(auto_cmd, cwd=worktree_path)
            return False, "pr_auto_merge_enabled"

    def deliver_pr(
        self,
        *,
        worktree_path: Path,
        branch_name: str,
        title: str,
        body: str,
        delivery_config: DeliveryConfig,
        draft: bool,
        auto_merge: bool,
        existing_pr_url: str | None = None,
        merge_authorization: MergeAuthorization | None = None,
        require_explicit_merge_authorization: bool = False,
        expected_repo_remote: str | None = None,
    ) -> PrDeliveryResult:
        """Push branch safely and create, promote, or merge the Pull Request."""
        _validate_factory_branch(branch_name)
        if existing_pr_url is not None:
            _validate_pr_url_matches_repo(existing_pr_url, expected_repo_remote)

        # The gate already published this PR. Never push a replacement HEAD
        # while validating an operator's approval of a concrete remote revision.
        if require_explicit_merge_authorization and auto_merge and not draft:
            auth = merge_authorization
            if auth is None or not is_valid_human_actor(auth.approved_by):
                raise PrDeliveryError(
                    "Refusing merge: MergeAuthorization from a human operator is required.",
                    reason_code="missing_authorization" if auth is None else "invalid_human_actor",
                    status_code=403,
                )
            if (
                not existing_pr_url
                or not auth.pr_url
                or (auth.pr_url.rstrip("/") != existing_pr_url.rstrip("/"))
            ):
                raise PrDeliveryError(
                    "Refusing merge: existing PR must match the authorized PR.",
                    reason_code="pr_url_mismatch",
                    status_code=409,
                )
            viewed = self._view_existing_pr(worktree_path, existing_pr_url)
            if not viewed or viewed[0].rstrip("/") != existing_pr_url.rstrip("/"):
                raise PrDeliveryError(
                    "Refusing merge: unable to verify the authorized PR and remote headRefOid.",
                    reason_code="remote_revision_unverified",
                    status_code=409,
                )
            pr_url, is_draft, state, head = viewed
            if not revisions_match(auth.head_sha, head):
                raise PrDeliveryError(
                    "Refusing merge: remote headRefOid does not match the authorized revision.",
                    reason_code="remote_revision_mismatch",
                    status_code=409,
                )
            if state == "MERGED":
                action = "already_merged"
            elif state == "OPEN":
                if is_draft:
                    self._run_checked(["gh", "pr", "ready", pr_url], cwd=worktree_path)
                _, action = self._merge_pr(
                    worktree_path=worktree_path,
                    pr_url=pr_url,
                    delivery_config=delivery_config,
                    approved_head=auth.head_sha,
                )
            else:
                raise PrDeliveryError("Refusing merge: PR is closed.", status_code=409)
            return PrDeliveryResult(
                branch_name=branch_name,
                pr_url=pr_url,
                draft=False,
                merged=True,
                action=action,
            )

        self._push_branch(worktree_path, delivery_config.remote, branch_name)

        pr_url = existing_pr_url
        is_draft = False
        pr_state = "OPEN"
        existed = existing_pr_url is not None

        if pr_url is None:
            viewed = self._view_existing_pr(worktree_path, branch_name)
            if viewed is not None:
                pr_url, is_draft, pr_state, _ = viewed
                _validate_pr_url_matches_repo(pr_url, expected_repo_remote)
                existed = True

        if existed and pr_url is not None and pr_state == "MERGED":
            return PrDeliveryResult(
                branch_name=branch_name,
                pr_url=pr_url,
                draft=False,
                merged=True,
                action="already_merged",
            )

        if not existed or pr_url is None:
            pr_url = self._create_pr(
                worktree_path=worktree_path,
                branch_name=branch_name,
                title=title,
                body=body,
                delivery_config=delivery_config,
                draft=draft,
            )
            _validate_pr_url_matches_repo(pr_url, expected_repo_remote)
            current_draft = draft
            action = "draft_created" if draft else "pr_created"
        else:
            section = _acceptance_section(body)
            if section and "Acceptance (enforce) ·" in section:
                self._publish_acceptance_update(worktree_path, pr_url, section)
            if (is_draft or existing_pr_url is not None) and not draft:
                self._run_checked(["gh", "pr", "ready", pr_url], cwd=worktree_path)
                current_draft = False
                action = "pr_ready"
            else:
                current_draft = is_draft if existing_pr_url is None else draft
                action = "pr_updated"

        if auto_merge and not draft and not current_draft:
            merged, merge_action = self._merge_pr(
                worktree_path=worktree_path,
                pr_url=pr_url,
                delivery_config=delivery_config,
            )
            return PrDeliveryResult(
                branch_name=branch_name,
                pr_url=pr_url,
                draft=False,
                merged=merged,
                action=merge_action,
            )

        return PrDeliveryResult(
            branch_name=branch_name,
            pr_url=pr_url,
            draft=current_draft,
            merged=False,
            action=action,
        )
