"""Git worktree adapter implementing WorktreeManagerPort."""

from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
from pathlib import Path

from compass_factory.core.models import WorktreeInfo, WorktreeSnapshot

_SAFE_TASK_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_FACTORY_BRANCH_PREFIX = "refs/heads/factory/"


class WorktreeError(RuntimeError):
    """Raised when Git worktree validation, creation, or removal fails."""


class WorktreeSetupError(WorktreeError):
    """Raised when worktree_setup_cmd fails or times out after rollback."""


def _sanitize_task_id(task_id: str) -> str:
    """Validate and return a filesystem-safe task identifier."""
    stripped = task_id.strip()
    if (
        not stripped
        or stripped != task_id
        or stripped in {".", ".."}
        or ".." in stripped
        or not _SAFE_TASK_ID_RE.fullmatch(stripped)
    ):
        raise WorktreeError(f"Invalid task_id for worktree: {task_id!r}")
    return stripped


def _run_git(repo_path: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    """Execute a git command inside repo_path and return the completed process."""
    return subprocess.run(
        ["git", "-C", str(repo_path), *args],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
    )


def _ensure_git_repo(repo_path: Path) -> Path:
    """Validate that repo_path exists and is inside a Git working tree."""
    resolved = repo_path.resolve()
    if not resolved.is_dir():
        raise WorktreeError(f"Repository path does not exist or is not a directory: {repo_path}")
    result = _run_git(resolved, ["rev-parse", "--is-inside-work-tree"])
    if result.returncode != 0 or result.stdout.strip().lower() != "true":
        detail = result.stderr.strip() or result.stdout.strip() or "not a git repository"
        raise WorktreeError(f"Invalid Git repository {repo_path}: {detail}")
    return resolved


def _run_setup_command(setup_cmd: str, cwd: Path, timeout_sec: int) -> None:
    """Execute setup_cmd in cwd with process-group cleanup on timeout."""
    proc = subprocess.Popen(
        setup_cmd,
        shell=True,
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        stdout, stderr = proc.communicate(timeout=timeout_sec)
    except subprocess.TimeoutExpired as exc:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.communicate()
        raise WorktreeSetupError(
            f"worktree_setup_cmd timed out after {timeout_sec}s: {setup_cmd}"
        ) from exc

    if proc.returncode != 0:
        detail = stderr.strip() or stdout.strip() or f"exit code {proc.returncode}"
        raise WorktreeSetupError(
            f"worktree_setup_cmd failed with exit code {proc.returncode}: {detail}"
        )


def _parse_porcelain_worktrees(porcelain: str) -> list[dict[str, str]]:
    """Parse `git worktree list --porcelain` into entry dictionaries."""
    entries: list[dict[str, str]] = []
    current: dict[str, str] = {}
    for line in porcelain.splitlines():
        if not line.strip():
            if current:
                entries.append(current)
                current = {}
            continue
        key, _, value = line.partition(" ")
        current[key] = value.strip()
    if current:
        entries.append(current)
    return entries


def _list_git_paths(worktree_path: Path, args: list[str]) -> list[str]:
    """Run a git path-listing command using -z and return relative POSIX paths."""
    proc = _run_git(worktree_path, args)
    if proc.returncode != 0:
        detail = proc.stderr.strip() or proc.stdout.strip()
        raise WorktreeError(f"Git command {' '.join(args)} failed: {detail}")
    return [entry for entry in proc.stdout.split("\0") if entry]


def _read_worktree_files(worktree_path: Path, rel_paths: list[str]) -> dict[str, bytes]:
    """Read existing regular files from worktree_path into a rel_path -> bytes mapping."""
    files: dict[str, bytes] = {}
    for rel_path in rel_paths:
        target = worktree_path / rel_path
        if target.is_file():
            files[rel_path] = target.read_bytes()
    return files


def _cleanup_empty_parents(worktree_path: Path, rel_path: str) -> None:
    """Remove empty parent directories created inside worktree_path."""
    resolved_root = worktree_path.resolve()
    parent = (worktree_path / rel_path).parent
    while parent.resolve() != resolved_root and resolved_root in parent.resolve().parents:
        try:
            parent.rmdir()
        except OSError:
            break
        parent = parent.parent


def inspect_worktree_diff(
    worktree_path: Path,
    base_ref: str = "HEAD",
) -> tuple[tuple[str, ...], int, int]:
    """Inspect tracked diff against base_ref plus untracked non-ignored files."""
    resolved_wt = _ensure_git_repo(worktree_path)

    diff_proc = _run_git(resolved_wt, ["diff", "--numstat", "--no-renames", base_ref])
    if diff_proc.returncode != 0:
        detail = diff_proc.stderr.strip() or diff_proc.stdout.strip()
        raise WorktreeError(f"Failed to inspect git diff against {base_ref}: {detail}")

    changed: set[str] = set()
    added_lines = 0
    deleted_lines = 0

    for line in diff_proc.stdout.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t", 2)
        if len(parts) != 3:
            continue
        raw_add, raw_del, rel_path = parts
        changed.add(rel_path)
        if raw_add.isdigit():
            added_lines += int(raw_add)
        if raw_del.isdigit():
            deleted_lines += int(raw_del)

    untracked = _list_git_paths(resolved_wt, ["ls-files", "-z", "--others", "--exclude-standard"])
    for rel_path in untracked:
        target = resolved_wt / rel_path
        if not target.is_file():
            continue
        changed.add(rel_path)
        data = target.read_bytes()
        if b"\x00" not in data and data:
            added_lines += len(data.splitlines())

    return tuple(sorted(changed)), added_lines, deleted_lines


def capture_worktree_snapshot(worktree_path: Path) -> WorktreeSnapshot:
    """Capture tracked and untracked file contents prior to a read-only stage."""
    resolved_wt = _ensure_git_repo(worktree_path)
    head_proc = _run_git(resolved_wt, ["rev-parse", "HEAD"])
    if head_proc.returncode != 0:
        detail = head_proc.stderr.strip() or head_proc.stdout.strip()
        raise WorktreeError(f"Failed to resolve HEAD in worktree: {detail}")

    tracked_paths = _list_git_paths(resolved_wt, ["ls-files", "-z"])
    untracked_paths = _list_git_paths(
        resolved_wt,
        ["ls-files", "-z", "--others", "--exclude-standard"],
    )
    return WorktreeSnapshot(
        head_sha=head_proc.stdout.strip(),
        tracked_files=_read_worktree_files(resolved_wt, tracked_paths),
        untracked_files=_read_worktree_files(resolved_wt, untracked_paths),
    )


def restore_worktree_snapshot(
    worktree_path: Path,
    snapshot: WorktreeSnapshot,
) -> tuple[str, ...]:
    """Compare current worktree contents against snapshot, restore violations, and report paths."""
    resolved_wt = _ensure_git_repo(worktree_path)
    expected_files: dict[str, bytes] = {**snapshot.tracked_files, **snapshot.untracked_files}

    current_tracked_paths = _list_git_paths(resolved_wt, ["ls-files", "-z"])
    current_untracked_paths = _list_git_paths(
        resolved_wt,
        ["ls-files", "-z", "--others", "--exclude-standard"],
    )
    current_files = _read_worktree_files(
        resolved_wt,
        [*current_tracked_paths, *current_untracked_paths],
    )

    violations: set[str] = set()

    for rel_path, expected_bytes in expected_files.items():
        if rel_path not in current_files or current_files[rel_path] != expected_bytes:
            violations.add(rel_path)
            target = resolved_wt / rel_path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(expected_bytes)

    tracked_set = set(snapshot.tracked_files)
    current_tracked_set = set(current_tracked_paths)
    for rel_path in current_files:
        if rel_path not in expected_files:
            violations.add(rel_path)
            if rel_path in current_tracked_set and rel_path not in tracked_set:
                _run_git(resolved_wt, ["reset", "-q", "HEAD", "--", rel_path])
            (resolved_wt / rel_path).unlink(missing_ok=True)
            _cleanup_empty_parents(resolved_wt, rel_path)

    return tuple(sorted(violations))


def commit_worktree_changes(worktree_path: Path, message: str) -> str | None:
    """Stage and commit all pending worktree changes, returning the commit SHA or None."""
    resolved_wt = _ensure_git_repo(worktree_path)
    status_proc = _run_git(resolved_wt, ["status", "--porcelain"])
    if status_proc.returncode != 0:
        detail = status_proc.stderr.strip() or status_proc.stdout.strip()
        raise WorktreeError(f"Failed to check git status: {detail}")
    if not status_proc.stdout.strip():
        return None

    add_proc = _run_git(resolved_wt, ["add", "-A"])
    if add_proc.returncode != 0:
        detail = add_proc.stderr.strip() or add_proc.stdout.strip()
        raise WorktreeError(f"Failed to stage worktree changes: {detail}")

    for bootstrap_link in (".venv", "node_modules"):
        if (resolved_wt / bootstrap_link).is_symlink():
            _run_git(resolved_wt, ["reset", "-q", "HEAD", "--", bootstrap_link])

    staged_proc = _run_git(resolved_wt, ["diff", "--cached", "--quiet"])
    if staged_proc.returncode == 0:
        return None

    commit_proc = _run_git(
        resolved_wt,
        [
            "-c",
            "user.name=Compass Factory",
            "-c",
            "user.email=factory@localhost",
            "commit",
            "-m",
            message,
        ],
    )
    if commit_proc.returncode != 0:
        detail = commit_proc.stderr.strip() or commit_proc.stdout.strip()
        raise WorktreeError(f"Failed to commit worktree changes: {detail}")

    rev_proc = _run_git(resolved_wt, ["rev-parse", "HEAD"])
    if rev_proc.returncode != 0:
        detail = rev_proc.stderr.strip() or rev_proc.stdout.strip()
        raise WorktreeError(f"Failed to read commit SHA: {detail}")
    return rev_proc.stdout.strip()


class GitWorktreeManager:
    """WorktreeManagerPort implementation backed by local `git worktree`."""

    def __init__(self, worktree_base_dir: Path) -> None:
        self._worktree_base_dir = worktree_base_dir

    def create_worktree(
        self,
        repo_path: Path,
        task_id: str,
        base_ref: str = "HEAD",
        setup_cmd: str = "N/A",
        setup_timeout_sec: int = 300,
    ) -> WorktreeInfo:
        """Create an isolated git worktree on branch `factory/<task_id>`."""
        resolved_repo = _ensure_git_repo(repo_path)
        safe_task_id = _sanitize_task_id(task_id)

        base_dir = self._worktree_base_dir.resolve()
        base_dir.mkdir(parents=True, exist_ok=True)
        worktree_path = (base_dir / safe_task_id).resolve()
        if worktree_path.exists():
            raise WorktreeError(f"Target worktree path already exists: {worktree_path}")

        rev_proc = _run_git(resolved_repo, ["rev-parse", "--verify", f"{base_ref}^{{commit}}"])
        if rev_proc.returncode != 0:
            detail = rev_proc.stderr.strip() or f"invalid base_ref {base_ref!r}"
            raise WorktreeError(f"Unable to resolve base_ref {base_ref!r}: {detail}")
        resolved_sha = rev_proc.stdout.strip()

        branch_name = f"factory/{safe_task_id}"
        add_proc = _run_git(
            resolved_repo,
            ["worktree", "add", "-b", branch_name, str(worktree_path), resolved_sha],
        )
        if add_proc.returncode != 0:
            detail = add_proc.stderr.strip() or add_proc.stdout.strip()
            raise WorktreeError(f"Failed to create git worktree: {detail}")

        normalized_setup = setup_cmd.strip()
        setup_executed = False
        if normalized_setup and normalized_setup.upper() != "N/A":
            try:
                _run_setup_command(
                    normalized_setup, cwd=worktree_path, timeout_sec=setup_timeout_sec
                )
            except WorktreeSetupError:
                self._rollback_worktree(resolved_repo, worktree_path, branch_name)
                raise
            setup_executed = True

        return WorktreeInfo(
            task_id=safe_task_id,
            repo_path=resolved_repo,
            worktree_path=worktree_path,
            branch_name=branch_name,
            base_ref=resolved_sha,
            setup_executed=setup_executed,
        )

    def _rollback_worktree(self, repo_path: Path, worktree_path: Path, branch_name: str) -> None:
        """Best-effort rollback deleting a newly created worktree and branch."""
        _run_git(repo_path, ["worktree", "remove", "--force", str(worktree_path)])
        if worktree_path.exists():
            shutil.rmtree(worktree_path, ignore_errors=True)
        _run_git(repo_path, ["worktree", "prune"])
        _run_git(repo_path, ["branch", "-D", branch_name])

    def remove_worktree(
        self,
        repo_path: Path,
        worktree_path: Path,
        delete_branch: bool = False,
    ) -> None:
        """Remove a worktree directory and optionally delete its factory branch."""
        resolved_repo = _ensure_git_repo(repo_path)
        resolved_wt = worktree_path.resolve()

        branch_name: str | None = None
        if delete_branch:
            porcelain = _run_git(resolved_repo, ["worktree", "list", "--porcelain"])
            if porcelain.returncode == 0:
                for entry in _parse_porcelain_worktrees(porcelain.stdout):
                    entry_path = entry.get("worktree")
                    if entry_path and Path(entry_path).resolve() == resolved_wt:
                        raw_branch = entry.get("branch", "")
                        if raw_branch.startswith("refs/heads/"):
                            branch_name = raw_branch.removeprefix("refs/heads/")
                        break

        remove_proc = _run_git(resolved_repo, ["worktree", "remove", "--force", str(resolved_wt)])
        if remove_proc.returncode != 0 and resolved_wt.exists():
            detail = remove_proc.stderr.strip() or remove_proc.stdout.strip()
            raise WorktreeError(f"Failed to remove worktree {resolved_wt}: {detail}")
        _run_git(resolved_repo, ["worktree", "prune"])

        if delete_branch and branch_name:
            branch_proc = _run_git(resolved_repo, ["branch", "-D", branch_name])
            if branch_proc.returncode != 0:
                detail = branch_proc.stderr.strip() or branch_proc.stdout.strip()
                raise WorktreeError(f"Failed to delete branch {branch_name}: {detail}")

    def list_worktrees(self, repo_path: Path) -> list[WorktreeInfo]:
        """List active factory/* worktrees reported by git worktree list."""
        resolved_repo = _ensure_git_repo(repo_path)
        proc = _run_git(resolved_repo, ["worktree", "list", "--porcelain"])
        if proc.returncode != 0:
            detail = proc.stderr.strip() or proc.stdout.strip()
            raise WorktreeError(f"Failed to list worktrees: {detail}")

        results: list[WorktreeInfo] = []
        for entry in _parse_porcelain_worktrees(proc.stdout):
            raw_branch = entry.get("branch", "")
            if not raw_branch.startswith(_FACTORY_BRANCH_PREFIX):
                continue
            wt_str = entry.get("worktree")
            if not wt_str:
                continue
            branch_name = raw_branch.removeprefix("refs/heads/")
            task_id = raw_branch.removeprefix(_FACTORY_BRANCH_PREFIX)
            head_sha = entry.get("HEAD", "")
            results.append(
                WorktreeInfo(
                    task_id=task_id,
                    repo_path=resolved_repo,
                    worktree_path=Path(wt_str).resolve(),
                    branch_name=branch_name,
                    base_ref=head_sha,
                    setup_executed=False,
                )
            )
        return results

    def inspect_diff(
        self,
        worktree_path: Path,
        base_ref: str = "HEAD",
    ) -> tuple[tuple[str, ...], int, int]:
        """Inspect tracked diff against base_ref plus untracked non-ignored files."""
        return inspect_worktree_diff(worktree_path=worktree_path, base_ref=base_ref)

    def capture_snapshot(self, worktree_path: Path) -> WorktreeSnapshot:
        """Capture tracked and untracked file contents prior to a read-only stage."""
        return capture_worktree_snapshot(worktree_path=worktree_path)

    def restore_snapshot(
        self,
        worktree_path: Path,
        snapshot: WorktreeSnapshot,
    ) -> tuple[str, ...]:
        """Restore worktree files to snapshot state and return violated relative paths."""
        return restore_worktree_snapshot(worktree_path=worktree_path, snapshot=snapshot)

    def commit_changes(self, worktree_path: Path, message: str) -> str | None:
        """Stage and commit all pending worktree changes, returning commit SHA or None."""
        return commit_worktree_changes(worktree_path=worktree_path, message=message)
