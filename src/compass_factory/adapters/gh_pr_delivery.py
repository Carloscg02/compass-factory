"""GitHub CLI (gh) + safe git push implementation of PrDeliveryPort."""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path

from compass_factory.core.models import DeliveryConfig, PrDeliveryResult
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
    ) -> tuple[str, bool, str] | None:
        proc = self._run_cmd(
            ["gh", "pr", "view", ref_or_url, "--json", "url,isDraft,state"],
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
        return str(payload["url"]), bool(payload.get("isDraft", False)), state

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
    ) -> tuple[bool, str]:
        base_flags = [f"--{delivery_config.merge_method}"]
        if delivery_config.delete_branch_on_merge:
            base_flags.append("--delete-branch")
        direct_cmd = ["gh", "pr", "merge", pr_url, *base_flags]
        try:
            self._run_checked(direct_cmd, cwd=worktree_path)
            return True, "pr_merged"
        except PrDeliveryError as exc:
            msg_lower = str(exc).lower()
            if "already merged" in msg_lower or "is already merged" in msg_lower:
                return True, "already_merged"
            if "conflict" in msg_lower or not any(
                pattern in msg_lower for pattern in _AUTO_MERGE_FALLBACK_PATTERNS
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
    ) -> PrDeliveryResult:
        """Push branch safely and create, promote, or merge the Pull Request."""
        _validate_factory_branch(branch_name)
        self._push_branch(worktree_path, delivery_config.remote, branch_name)

        pr_url = existing_pr_url
        is_draft = False
        pr_state = "OPEN"
        existed = existing_pr_url is not None

        if pr_url is None:
            viewed = self._view_existing_pr(worktree_path, branch_name)
            if viewed is not None:
                pr_url, is_draft, pr_state = viewed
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
