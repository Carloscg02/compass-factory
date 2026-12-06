"""GitHub CLI (`gh`) adapter implementing IssueTrackerPort using stdlib only."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from compass_factory.core.models import GitHubIssue
from compass_factory.ports.issue_tracker import IssueTrackerError

_ISSUE_JSON_FIELDS = "number,title,body,url,labels,state,author"


def _validate_label(label: str) -> str:
    if isinstance(label, bool) or not isinstance(label, str):
        raise IssueTrackerError("Issue label must be a non-empty string.")
    stripped = label.strip()
    if not stripped or stripped.startswith("-"):
        raise IssueTrackerError(
            f"Invalid issue label '{label}': must be non-empty and not start with '-'."
        )
    return stripped


def _validate_issue_number(issue_number: int) -> int:
    if isinstance(issue_number, bool) or not isinstance(issue_number, int) or issue_number <= 0:
        raise IssueTrackerError(f"Issue number must be a positive integer, got {issue_number!r}.")
    return issue_number


def _normalize_labels(raw_labels: Any) -> tuple[str, ...]:
    if not isinstance(raw_labels, list):
        return ()
    names: list[str] = []
    for item in raw_labels:
        if isinstance(item, dict):
            name = str(item.get("name") or "").strip()
        elif isinstance(item, str):
            name = item.strip()
        else:
            name = ""
        if name:
            names.append(name)
    return tuple(names)


def _normalize_author(raw_author: Any) -> str | None:
    if isinstance(raw_author, dict):
        login = str(raw_author.get("login") or raw_author.get("name") or "").strip()
        return login or None
    if isinstance(raw_author, str):
        stripped = raw_author.strip()
        return stripped or None
    return None


def _parse_issue_item(raw: Any) -> GitHubIssue:
    if not isinstance(raw, dict):
        raise IssueTrackerError("Invalid issue entry in `gh issue list` output: expected object.")
    raw_number = raw.get("number")
    if isinstance(raw_number, bool) or not isinstance(raw_number, int) or raw_number <= 0:
        raise IssueTrackerError(f"Invalid issue number in `gh issue list`: {raw_number!r}.")
    return GitHubIssue(
        number=raw_number,
        title=str(raw.get("title") or ""),
        body=str(raw.get("body") or ""),
        url=str(raw.get("url") or ""),
        labels=_normalize_labels(raw.get("labels")),
        state=str(raw.get("state") or "OPEN"),
        author=_normalize_author(raw.get("author")),
    )


class GhIssueTracker:
    """IssueTrackerPort adapter invoking `gh issue` commands via stdlib subprocess."""

    def __init__(self, gh_binary: str = "gh", timeout_sec: int = 60) -> None:
        self._gh_binary = gh_binary
        self._timeout_sec = timeout_sec

    def _run_checked(self, cmd: list[str], *, cwd: Path) -> str:
        try:
            proc = subprocess.run(
                cmd,
                cwd=cwd,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=self._timeout_sec,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise IssueTrackerError(f"Command failed ({' '.join(cmd)}): {exc}") from exc

        if proc.returncode != 0:
            detail = proc.stderr.strip() or proc.stdout.strip() or f"exit code {proc.returncode}"
            raise IssueTrackerError(f"Command failed ({' '.join(cmd)}): {detail}")
        return proc.stdout

    def list_open_issues(
        self,
        repo_path: Path,
        *,
        label: str,
        limit: int = 50,
    ) -> list[GitHubIssue]:
        """List open issues matching `label`, sorted by issue number ascending."""
        validated_label = _validate_label(label)
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise IssueTrackerError(f"Issue list limit must be >= 1, got {limit!r}.")

        cmd = [
            self._gh_binary,
            "issue",
            "list",
            "--state",
            "open",
            "--label",
            validated_label,
            "--limit",
            str(limit),
            "--json",
            _ISSUE_JSON_FIELDS,
        ]
        stdout = self._run_checked(cmd, cwd=repo_path)
        stripped = stdout.strip()
        if not stripped:
            return []
        try:
            payload = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise IssueTrackerError(f"Invalid JSON from `gh issue list`: {exc}") from exc

        if not isinstance(payload, list):
            raise IssueTrackerError("Expected JSON array from `gh issue list`.")

        issues = [_parse_issue_item(item) for item in payload]
        issues.sort(key=lambda item: item.number)
        return issues

    def update_labels(
        self,
        repo_path: Path,
        issue_number: int,
        *,
        add_labels: Sequence[str] = (),
        remove_labels: Sequence[str] = (),
    ) -> None:
        """Add and/or remove labels on an issue via `gh issue edit`."""
        valid_number = _validate_issue_number(issue_number)
        validated_add = [_validate_label(lbl) for lbl in add_labels]
        validated_remove = [_validate_label(lbl) for lbl in remove_labels]
        if not validated_add and not validated_remove:
            return

        cmd = [self._gh_binary, "issue", "edit", str(valid_number)]
        for lbl in validated_add:
            cmd.extend(["--add-label", lbl])
        for lbl in validated_remove:
            cmd.extend(["--remove-label", lbl])
        self._run_checked(cmd, cwd=repo_path)

    def add_comment(
        self,
        repo_path: Path,
        issue_number: int,
        body: str,
    ) -> None:
        """Post a comment on an issue via `gh issue comment`."""
        valid_number = _validate_issue_number(issue_number)
        if not isinstance(body, str) or not body.strip():
            raise IssueTrackerError("Issue comment body must be a non-empty string.")
        cmd = [self._gh_binary, "issue", "comment", str(valid_number), "--body", body]
        self._run_checked(cmd, cwd=repo_path)
