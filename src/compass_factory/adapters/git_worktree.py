"""Git worktree adapter implementing WorktreeManagerPort."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import tempfile
import tomllib
from collections.abc import Iterator, Sequence
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

from compass_factory.adapters.file_digest import cached_digest
from compass_factory.adapters.runner_common import sanitize_subprocess_env
from compass_factory.core.acceptance_gate import digest_entries
from compass_factory.core.control_protection import (
    is_control_surface_path,
    is_production_code_path,
)
from compass_factory.core.incremental_review import ReviewDelta
from compass_factory.core.merge_governance import (
    PROTECTED_PACKAGE_MARKERS,
    extract_pr_repo_slug,
    normalize_package_marker,
    normalize_repo_remote,
)
from compass_factory.core.models import (
    FastForwardSyncResult,
    FastForwardSyncStatus,
    FileDiffDetail,
    GitSyncResult,
    MergeSyncResult,
    MergeSyncStatus,
    RecentCommitsResult,
    RepoIdentity,
    WorktreeInfo,
    WorktreeInspection,
    WorktreeSnapshot,
)
from compass_factory.core.verification import is_test_path
from compass_factory.ports.worktree_manager import WorktreeError, WorktreeSyncError

_SAFE_TASK_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_MAX_DIFF_CONTENT_BYTES = 512_000
_FACTORY_BRANCH_PREFIX = "refs/heads/factory/"
_GIT_COMMIT_IDENTITY = ("-c", "user.name=Compass Factory", "-c", "user.email=factory@localhost")
_SSH_SCP_REMOTE_RE = re.compile(r"^[^@/\s]+@([A-Za-z0-9.-]+):(.+)$")


def _derive_commit_url(remote_url: str, commit_sha: str) -> str | None:
    """Normalize a GitHub/GitLab HTTPS or SSH origin URL into a commit browse URL."""
    raw = remote_url.strip()
    if not raw:
        return None
    host = ""
    path_part = ""
    if "://" in raw:
        parsed = urlsplit(raw)
        if parsed.scheme.lower() not in {"https", "http", "ssh"}:
            return None
        host = (parsed.hostname or "").lower()
        path_part = parsed.path.lstrip("/")
    else:
        scp_match = _SSH_SCP_REMOTE_RE.match(raw)
        if not scp_match:
            return None
        host = scp_match.group(1).lower()
        path_part = scp_match.group(2).lstrip("/")

    clean_path = path_part.strip("/")
    if clean_path.endswith(".git"):
        clean_path = clean_path[:-4].rstrip("/")
    if not host or "/" not in clean_path or any(ch.isspace() for ch in clean_path):
        return None
    if "github" in host:
        return f"https://{host}/{clean_path}/commit/{commit_sha}"
    if "gitlab" in host:
        return f"https://{host}/{clean_path}/-/commit/{commit_sha}"
    return None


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


def _validate_git_ref_token(value: str, label: str) -> str:
    """Validate a Git remote, branch, or ref token against unsafe forms."""
    if (
        not value
        or "\x00" in value
        or any(ch.isspace() for ch in value)
        or ".." in value
        or value.startswith("-")
    ):
        raise WorktreeSyncError(
            f"Invalid Git {label}: {value!r} must be non-empty without "
            "NUL, whitespace, '..', or '-' prefix."
        )
    return value


def _validate_commit_ref(worktree_path: Path, ref: str) -> None:
    """Ensure a validated ref resolves to a commit object."""
    proc = _run_git(worktree_path, ["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"])
    if proc.returncode != 0 or not proc.stdout.strip():
        raise WorktreeSyncError(f"Invalid Git base_ref: {ref!r} does not resolve to a commit.")


def _validate_remote_and_branch(remote: str, default_branch: str | None) -> tuple[str, str | None]:
    """Validate remote and optional default_branch tokens."""
    clean_remote = _validate_git_ref_token(remote, "remote")
    clean_default = (
        _validate_git_ref_token(default_branch, "default_branch")
        if default_branch is not None
        else None
    )
    return clean_remote, clean_default


def _run_git(
    repo_path: Path,
    args: list[str],
    *,
    timeout_sec: int | None = None,
) -> subprocess.CompletedProcess[str]:
    """Execute a git command inside repo_path and return the completed process."""
    try:
        return subprocess.run(
            ["git", "-C", str(repo_path), *args],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout_sec,
        )
    except subprocess.TimeoutExpired as exc:
        raise WorktreeSyncError(
            f"Git command 'git {' '.join(args)}' timed out after {timeout_sec}s."
        ) from exc


def _run_git_bytes(
    repo_path: Path,
    args: list[str],
    *,
    timeout_sec: int | None = None,
) -> subprocess.CompletedProcess[bytes]:
    """Execute a git command returning raw bytes for safe content decoding."""
    try:
        return subprocess.run(
            ["git", "-C", str(repo_path), *args],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=timeout_sec,
        )
    except subprocess.TimeoutExpired as exc:
        raise WorktreeSyncError(
            f"Git command 'git {' '.join(args)}' timed out after {timeout_sec}s."
        ) from exc


def _run_git_bytes_bounded(
    repo_path: Path,
    args: list[str],
    *,
    limit: int,
    timeout_sec: int | None = None,
) -> tuple[int, bytes, bytes, bool]:
    """Run Git capturing at most limit stdout bytes; bool signals size overflow."""
    try:
        proc = subprocess.Popen(
            ["git", "-C", str(repo_path), *args],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    except OSError as exc:
        raise WorktreeError(f"Failed to execute git: {exc}") from exc
    try:
        raw = proc.stdout.read(limit + 1) if proc.stdout is not None else b""
        if len(raw) > limit:
            proc.kill()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
            return 1, b"", b"", True
        stderr = proc.stderr.read() if proc.stderr is not None else b""
        try:
            returncode = proc.wait(timeout=timeout_sec)
        except subprocess.TimeoutExpired as exc:
            proc.kill()
            proc.wait()
            raise WorktreeSyncError(
                f"Git command 'git {' '.join(args)}' timed out after {timeout_sec}s."
            ) from exc
        return returncode, raw, stderr, False
    finally:
        if proc.stdout is not None:
            proc.stdout.close()
        if proc.stderr is not None:
            proc.stderr.close()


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
    """Execute setup_cmd in cwd with sanitized env and process-group cleanup on timeout."""
    env = sanitize_subprocess_env(os.environ.copy(), isolate_gh_config=True)
    proc = subprocess.Popen(
        setup_cmd,
        shell=True,
        cwd=cwd,
        env=env,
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
    proc = _run_git_bytes(worktree_path, args)
    if proc.returncode != 0:
        detail = (
            proc.stderr.decode("utf-8", errors="replace").strip()
            or proc.stdout.decode("utf-8", errors="replace").strip()
        )
        raise WorktreeError(f"Git command {' '.join(args)} failed: {detail}")
    return [os.fsdecode(entry) for entry in proc.stdout.split(b"\0") if entry]


def _source_files(root: Path, names: list[str]) -> Iterator[tuple[str, Path, os.stat_result]]:
    """Read links as links and never descend through a replaced tracked directory."""
    checked = {root}
    for name in sorted(set(names)):
        path = root / name
        if path.parent not in checked:
            if path.parent.resolve() != path.parent:
                raise WorktreeError(f"Unexpected symlink in parent of {name}")
            checked.add(path.parent)
        try:
            info = path.lstat()
        except (FileNotFoundError, NotADirectoryError):
            continue  # Tracked deletion.
        if stat.S_ISLNK(info.st_mode) or stat.S_ISREG(info.st_mode):
            yield name, path, info


def _read_worktree_files(root: Path, names: list[str], symlinks: set[str]) -> dict[str, bytes]:
    files = {}
    for name, path, info in _source_files(root, names):
        if stat.S_ISLNK(info.st_mode):
            files[name] = os.fsencode(os.readlink(path))
            symlinks.add(name)
        else:
            files[name] = path.read_bytes()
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
    clean_base_ref = _validate_git_ref_token(base_ref, "base_ref")
    _validate_commit_ref(resolved_wt, clean_base_ref)

    diff_proc = _run_git_bytes(
        resolved_wt, ["diff", "--numstat", "-z", "--no-renames", clean_base_ref, "--"]
    )
    if diff_proc.returncode != 0:
        detail = (
            diff_proc.stderr.decode("utf-8", errors="replace").strip()
            or diff_proc.stdout.decode("utf-8", errors="replace").strip()
        )
        raise WorktreeError(f"Failed to inspect git diff against {clean_base_ref}: {detail}")

    changed: set[str] = set()
    added_lines = 0
    deleted_lines = 0

    for entry in diff_proc.stdout.split(b"\0"):
        if not entry:
            continue
        parts = entry.split(b"\t", 2)
        if len(parts) != 3:
            continue
        raw_add_bytes, raw_del_bytes, raw_path = parts
        rel_path = os.fsdecode(raw_path)
        raw_add = raw_add_bytes.decode("ascii", errors="ignore")
        raw_del = raw_del_bytes.decode("ascii", errors="ignore")
        changed.add(rel_path)
        if raw_add.isdigit():
            added_lines += int(raw_add)
        if raw_del.isdigit():
            deleted_lines += int(raw_del)

    untracked = _list_git_paths(resolved_wt, ["ls-files", "-z", "--others", "--exclude-standard"])
    for rel_path in untracked:
        target = resolved_wt / rel_path
        if not (target.is_file() or target.is_symlink()):
            continue
        changed.add(rel_path)
        # Git stores where a link points, not the content behind it.
        data = os.readlink(target).encode() if target.is_symlink() else target.read_bytes()
        if b"\x00" not in data and data:
            added_lines += len(data.splitlines())

    return tuple(sorted(changed)), added_lines, deleted_lines


def _extract_changed_lines_for_file(
    worktree_path: Path,
    base_ref: str,
    rel_path: str,
) -> tuple[tuple[str, ...], tuple[str, ...], bool]:
    """Extract bounded UTF-8 added/deleted lines for one tracked file diff."""
    returncode, raw, stderr_bytes, overflow = _run_git_bytes_bounded(
        worktree_path,
        [
            "-c",
            "core.quotePath=false",
            "--literal-pathspecs",
            "diff",
            "-U0",
            "--no-renames",
            base_ref,
            "--",
            rel_path,
        ],
        limit=_MAX_DIFF_CONTENT_BYTES,
    )
    if overflow:
        return (), (), True
    if returncode != 0:
        detail = (
            stderr_bytes.decode("utf-8", errors="replace").strip()
            or raw.decode("utf-8", errors="replace").strip()
        )
        raise WorktreeError(f"Failed to inspect changed lines for {rel_path}: {detail}")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return (), (), True

    added: list[str] = []
    deleted: list[str] = []
    in_hunk = False
    for line in text.splitlines():
        if line.startswith("diff --git "):
            in_hunk = False
            continue
        if line.startswith("@@ "):
            in_hunk = True
            continue
        if not in_hunk:
            continue
        if line.startswith("+"):
            added.append(line[1:])
        elif line.startswith("-"):
            deleted.append(line[1:])
    return tuple(added), tuple(deleted), False


def _extract_added_lines_for_file(
    worktree_path: Path,
    base_ref: str,
    rel_path: str,
) -> tuple[str, ...]:
    """Extract added '+' lines (without leading '+') for a single tracked file diff."""
    added, _deleted, _truncated = _extract_changed_lines_for_file(worktree_path, base_ref, rel_path)
    return added


def _needs_diff_content(rel_path: str) -> bool:
    return (
        is_control_surface_path(rel_path)
        or is_test_path(rel_path)
        or is_production_code_path(rel_path)
    )


def _decode_bounded_bytes(raw: bytes) -> tuple[str | None, bool]:
    if len(raw) > _MAX_DIFF_CONTENT_BYTES or b"\x00" in raw:
        return None, True
    try:
        return raw.decode("utf-8"), False
    except UnicodeDecodeError:
        return None, True


def _read_git_base_content(
    worktree_path: Path, base_ref: str, rel_path: str
) -> tuple[str | None, bool]:
    """Read a bounded UTF-8 base blob, flagging symlink/binary/oversize as truncated."""
    tree_proc = _run_git_bytes(
        worktree_path,
        [
            "-c",
            "core.quotePath=false",
            "--literal-pathspecs",
            "ls-tree",
            base_ref,
            "--",
            rel_path,
        ],
    )
    if tree_proc.returncode != 0:
        return None, True
    tree_line = tree_proc.stdout.strip()
    if not tree_line:
        return None, False
    if tree_line.split(None, 1)[0] == b"120000":
        return None, True
    size_proc = _run_git_bytes(worktree_path, ["cat-file", "-s", f"{base_ref}:{rel_path}"])
    if size_proc.returncode != 0:
        return None, True
    raw_size = size_proc.stdout.strip().decode("ascii", errors="ignore")
    if not raw_size.isdigit() or int(raw_size) > _MAX_DIFF_CONTENT_BYTES:
        return None, True
    blob_proc = _run_git_bytes(worktree_path, ["cat-file", "blob", f"{base_ref}:{rel_path}"])
    if blob_proc.returncode != 0:
        return None, True
    return _decode_bounded_bytes(blob_proc.stdout)


def _read_candidate_content(worktree_path: Path, rel_path: str) -> tuple[str | None, bool]:
    """Read a bounded candidate file inside worktree, fail-closed on symlinks/escape."""
    posix = PurePosixPath(rel_path)
    if not posix.parts or posix.is_absolute() or ".." in posix.parts:
        return None, True
    root = worktree_path.resolve()
    current = root
    info: os.stat_result | None = None
    for part in posix.parts:
        current = current / part
        try:
            info = current.lstat()
        except FileNotFoundError:
            return None, False
        except OSError:
            return None, True
        if stat.S_ISLNK(info.st_mode):
            return None, True
    if info is None or not stat.S_ISREG(info.st_mode):
        return None, True
    try:
        resolved = current.resolve(strict=True)
    except OSError:
        return None, True
    if resolved != root and root not in resolved.parents:
        return None, True
    if info.st_size > _MAX_DIFF_CONTENT_BYTES:
        return None, True
    try:
        raw = current.read_bytes()
    except OSError:
        return None, True
    return _decode_bounded_bytes(raw)


def inspect_worktree_diff_details(
    worktree_path: Path,
    base_ref: str = "HEAD",
) -> tuple[FileDiffDetail, ...]:
    """Inspect per-file diff statuses, line counts, and bounded base/candidate contents."""
    resolved_wt = _ensure_git_repo(worktree_path)
    clean_base_ref = _validate_git_ref_token(base_ref, "base_ref")
    _validate_commit_ref(resolved_wt, clean_base_ref)

    status_proc = _run_git_bytes(
        resolved_wt,
        [
            "-c",
            "core.quotePath=false",
            "diff",
            "--name-status",
            "-z",
            "--no-renames",
            clean_base_ref,
            "--",
        ],
    )
    if status_proc.returncode != 0:
        detail = status_proc.stderr.decode("utf-8", errors="replace").strip() or (
            status_proc.stdout.decode("utf-8", errors="replace").strip()
        )
        raise WorktreeError(
            f"Failed to inspect git diff --name-status against {clean_base_ref}: {detail}"
        )

    numstat_proc = _run_git_bytes(
        resolved_wt,
        [
            "-c",
            "core.quotePath=false",
            "diff",
            "--numstat",
            "-z",
            "--no-renames",
            clean_base_ref,
            "--",
        ],
    )
    if numstat_proc.returncode != 0:
        detail = numstat_proc.stderr.decode("utf-8", errors="replace").strip() or (
            numstat_proc.stdout.decode("utf-8", errors="replace").strip()
        )
        raise WorktreeError(
            f"Failed to inspect git diff --numstat against {clean_base_ref}: {detail}"
        )

    counts_by_path: dict[str, tuple[int, int]] = {}
    for entry in numstat_proc.stdout.split(b"\0"):
        if not entry:
            continue
        parts = entry.split(b"\t", 2)
        if len(parts) != 3:
            continue
        raw_add_bytes, raw_del_bytes, raw_path = parts
        rel_path = os.fsdecode(raw_path)
        raw_add = raw_add_bytes.decode("ascii", errors="ignore")
        raw_del = raw_del_bytes.decode("ascii", errors="ignore")
        add_count = int(raw_add) if raw_add.isdigit() else 0
        del_count = int(raw_del) if raw_del.isdigit() else 0
        counts_by_path[rel_path] = (add_count, del_count)

    details_by_path: dict[str, FileDiffDetail] = {}
    status_entries = status_proc.stdout.split(b"\0")
    if status_entries and status_entries[-1] == b"":
        status_entries.pop()
    for index in range(0, len(status_entries), 2):
        if index + 1 >= len(status_entries):
            raise WorktreeError(f"Malformed git diff --name-status output against {clean_base_ref}")
        raw_status = status_entries[index].decode("ascii", errors="replace")
        rel_path = os.fsdecode(status_entries[index + 1])
        status_code = raw_status.strip()[:1].upper() or "M"
        add_count, del_count = counts_by_path.get(rel_path, (0, 0))
        added_content: tuple[str, ...] = ()
        deleted_content: tuple[str, ...] = ()
        base_content: str | None = None
        candidate_content: str | None = None
        content_truncated = False
        if _needs_diff_content(rel_path):
            base_content, base_truncated = _read_git_base_content(
                resolved_wt, clean_base_ref, rel_path
            )
            content_truncated = base_truncated
            if status_code != "D":
                candidate_content, candidate_truncated = _read_candidate_content(
                    resolved_wt, rel_path
                )
                content_truncated = content_truncated or candidate_truncated
            if not content_truncated:
                added_content, deleted_content, diff_truncated = _extract_changed_lines_for_file(
                    resolved_wt, clean_base_ref, rel_path
                )
                if diff_truncated:
                    content_truncated = True
                    added_content = ()
                    deleted_content = ()
        details_by_path[rel_path] = FileDiffDetail(
            path=rel_path,
            status=status_code,
            added_lines=add_count,
            deleted_lines=del_count,
            added_content_lines=added_content,
            deleted_content_lines=deleted_content,
            base_content=base_content,
            candidate_content=candidate_content,
            content_truncated=content_truncated,
        )

    untracked = _list_git_paths(resolved_wt, ["ls-files", "-z", "--others", "--exclude-standard"])
    for rel_path in untracked:
        target = resolved_wt / rel_path
        if not (target.is_file() or target.is_symlink()):
            continue
        if _needs_diff_content(rel_path):
            candidate_content, content_truncated = _read_candidate_content(resolved_wt, rel_path)
            text_lines = (
                tuple(candidate_content.splitlines())
                if candidate_content is not None and not content_truncated
                else ()
            )
            details_by_path[rel_path] = FileDiffDetail(
                path=rel_path,
                status="??",
                added_lines=len(text_lines),
                deleted_lines=0,
                added_content_lines=text_lines,
                deleted_content_lines=(),
                base_content=None,
                candidate_content=candidate_content,
                content_truncated=content_truncated,
            )
            continue
        data = os.readlink(target).encode() if target.is_symlink() else target.read_bytes()
        if b"\x00" in data:
            add_count = 0
            added_content = ()
        else:
            text_lines = tuple(data.decode("utf-8", errors="replace").splitlines()) if data else ()
            add_count = len(text_lines)
            added_content = ()
        details_by_path[rel_path] = FileDiffDetail(
            path=rel_path,
            status="??",
            added_lines=add_count,
            deleted_lines=0,
            added_content_lines=added_content,
        )

    return tuple(details_by_path[path] for path in sorted(details_by_path))


_DIFF_TRUNCATED_MARKER = "\n... [diff truncated]\n"


def _format_untracked_unified_diff(rel_path: str, raw_bytes: bytes) -> str:
    """Render an untracked text file as a standard unified diff hunk."""
    text = raw_bytes.decode("utf-8", errors="replace")
    lines = text.splitlines()
    header = [
        f"diff --git a/{rel_path} b/{rel_path}",
        "new file mode 100644",
        "--- /dev/null",
        f"+++ b/{rel_path}",
    ]
    if not lines:
        header.append("@@ -0,0 +0,0 @@")
    else:
        header.append(f"@@ -0,0 +1,{len(lines)} @@")
        header.extend(f"+{line}" for line in lines)
    return "\n".join(header)


def capture_worktree_unified_diff(
    worktree_path: Path,
    base_ref: str = "HEAD",
    max_bytes: int = 512_000,
) -> str:
    """Capture a bounded no-color unified diff (tracked + untracked text) vs base_ref."""
    resolved_wt = _ensure_git_repo(worktree_path)
    clean_base_ref = _validate_git_ref_token(base_ref, "base_ref")
    _validate_commit_ref(resolved_wt, clean_base_ref)
    if max_bytes <= 0:
        raise WorktreeError("'max_bytes' must be > 0.")

    diff_proc = _run_git(
        resolved_wt,
        [
            "-c",
            "core.quotePath=false",
            "diff",
            "--no-color",
            "--no-ext-diff",
            clean_base_ref,
            "--",
        ],
    )
    if diff_proc.returncode != 0:
        detail = diff_proc.stderr.strip() or diff_proc.stdout.strip()
        raise WorktreeError(f"Failed to capture unified diff against {clean_base_ref}: {detail}")

    sections: list[str] = []
    if diff_proc.stdout:
        sections.append(diff_proc.stdout.rstrip("\n"))

    untracked = _list_git_paths(resolved_wt, ["ls-files", "-z", "--others", "--exclude-standard"])
    for rel_path in sorted(untracked):
        target = resolved_wt / rel_path
        if target.is_symlink() or not target.is_file():
            continue
        raw_bytes = target.read_bytes()
        if b"\x00" in raw_bytes:
            continue
        sections.append(_format_untracked_unified_diff(rel_path, raw_bytes))

    combined = ("\n".join(sections) + "\n") if sections else ""
    encoded = combined.encode("utf-8")
    if len(encoded) <= max_bytes:
        return combined

    marker_bytes = _DIFF_TRUNCATED_MARKER.encode("utf-8")
    if max_bytes <= len(marker_bytes):
        return marker_bytes[:max_bytes].decode("utf-8", errors="ignore")
    budget = max_bytes - len(marker_bytes)
    prefix = encoded[:budget].decode("utf-8", errors="ignore")
    return f"{prefix}{_DIFF_TRUNCATED_MARKER}"


def capture_worktree_test_diff(
    worktree_path: Path,
    base_ref: str = "HEAD",
    max_bytes: int = 32_768,
) -> str:
    """Capture a bounded no-color unified diff restricted to test files vs base_ref."""
    resolved_wt = _ensure_git_repo(worktree_path)
    clean_base_ref = _validate_git_ref_token(base_ref, "base_ref")
    _validate_commit_ref(resolved_wt, clean_base_ref)
    if max_bytes <= 0:
        raise WorktreeError("'max_bytes' must be > 0.")

    name_proc = _run_git(
        resolved_wt,
        [
            "-c",
            "core.quotePath=false",
            "diff",
            "--name-only",
            "--no-renames",
            clean_base_ref,
            "--",
        ],
    )
    if name_proc.returncode != 0:
        detail = name_proc.stderr.strip() or name_proc.stdout.strip()
        raise WorktreeError(f"Failed to list changed files against {clean_base_ref}: {detail}")

    tracked_test_paths = sorted(
        {
            line.strip()
            for line in name_proc.stdout.splitlines()
            if line.strip() and is_test_path(line.strip())
        }
    )

    sections: list[str] = []
    if tracked_test_paths:
        diff_proc = _run_git(
            resolved_wt,
            [
                "-c",
                "core.quotePath=false",
                "--literal-pathspecs",
                "diff",
                "--no-color",
                "--no-ext-diff",
                clean_base_ref,
                "--",
                *tracked_test_paths,
            ],
        )
        if diff_proc.returncode != 0:
            detail = diff_proc.stderr.strip() or diff_proc.stdout.strip()
            raise WorktreeError(
                f"Failed to capture test unified diff against {clean_base_ref}: {detail}"
            )
        if diff_proc.stdout:
            sections.append(diff_proc.stdout.rstrip("\n"))

    untracked = _list_git_paths(resolved_wt, ["ls-files", "-z", "--others", "--exclude-standard"])
    for rel_path in sorted(untracked):
        if not is_test_path(rel_path):
            continue
        target = resolved_wt / rel_path
        if target.is_symlink() or not target.is_file():
            continue
        raw_bytes = target.read_bytes()
        if b"\x00" in raw_bytes:
            continue
        sections.append(_format_untracked_unified_diff(rel_path, raw_bytes))

    combined = ("\n".join(sections) + "\n") if sections else ""
    encoded = combined.encode("utf-8")
    if len(encoded) <= max_bytes:
        return combined

    marker_bytes = _DIFF_TRUNCATED_MARKER.encode("utf-8")
    if max_bytes <= len(marker_bytes):
        return marker_bytes[:max_bytes].decode("utf-8", errors="ignore")
    budget = max_bytes - len(marker_bytes)
    prefix = encoded[:budget].decode("utf-8", errors="ignore")
    return f"{prefix}{_DIFF_TRUNCATED_MARKER}"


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
    symlinks: set[str] = set()
    return WorktreeSnapshot(
        head_sha=head_proc.stdout.strip(),
        tracked_files=_read_worktree_files(resolved_wt, tracked_paths, symlinks),
        untracked_files=_read_worktree_files(resolved_wt, untracked_paths, symlinks),
        symlinks=frozenset(symlinks),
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
    symlinks: set[str] = set()
    current_files = _read_worktree_files(
        resolved_wt,
        [*current_tracked_paths, *current_untracked_paths],
        symlinks,
    )

    violations: set[str] = set()

    for rel_path, expected_bytes in expected_files.items():
        link_changed = (rel_path in symlinks) != (rel_path in snapshot.symlinks)
        if link_changed or current_files.get(rel_path) != expected_bytes:
            violations.add(rel_path)
            target = resolved_wt / rel_path
            if target.parent.resolve() != target.parent:
                raise WorktreeError(f"Unexpected symlink in parent of {rel_path}")
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.is_symlink() or rel_path in snapshot.symlinks:
                target.unlink(missing_ok=True)
            if rel_path in snapshot.symlinks:
                target.symlink_to(os.fsdecode(expected_bytes))
            else:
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


def _stage_worktree_changes(
    resolved_wt: Path, error_cls: type[WorktreeError] = WorktreeError
) -> None:
    """Stage all changes in resolved_wt while keeping bootstrap symlinks untracked."""
    add_proc = _run_git(resolved_wt, ["add", "-A"])
    if add_proc.returncode != 0:
        detail = add_proc.stderr.strip() or add_proc.stdout.strip()
        raise error_cls(f"Failed to stage worktree changes: {detail}")

    for bootstrap_link in (".venv", "node_modules"):
        if (resolved_wt / bootstrap_link).is_symlink():
            _run_git(resolved_wt, ["reset", "-q", "HEAD", "--", bootstrap_link])


def _has_remote(repo_path: Path, remote: str) -> bool:
    """Return True when the named Git remote is configured on repo_path."""
    proc = _run_git(repo_path, ["remote"])
    if proc.returncode != 0:
        return False
    return remote in {line.strip() for line in proc.stdout.splitlines() if line.strip()}


def _fetch_remote(repo_path: Path, remote: str, timeout_sec: int) -> None:
    """Run `git fetch <remote> --prune` or raise WorktreeSyncError on failure."""
    proc = _run_git(repo_path, ["fetch", remote, "--prune"], timeout_sec=timeout_sec)
    if proc.returncode != 0:
        detail = proc.stderr.strip() or proc.stdout.strip() or "git fetch failed"
        raise WorktreeSyncError(f"Failed to fetch from remote '{remote}': {detail}")


def _remote_ref_exists(repo_path: Path, remote: str, branch: str) -> bool:
    """Return True when refs/remotes/<remote>/<branch> exists."""
    proc = _run_git(
        repo_path,
        ["show-ref", "--verify", "--quiet", f"refs/remotes/{remote}/{branch}"],
    )
    return proc.returncode == 0


def _detect_remote_default_branch(
    repo_path: Path,
    remote: str,
    default_branch: str | None,
) -> str | None:
    """Detect the remote default branch via explicit value, remote HEAD, main, master, or HEAD."""
    if default_branch is not None:
        return _validate_git_ref_token(default_branch, "default_branch")

    head_sym = _run_git(repo_path, ["symbolic-ref", "--quiet", f"refs/remotes/{remote}/HEAD"])
    if head_sym.returncode == 0:
        ref = head_sym.stdout.strip()
        prefix = f"refs/remotes/{remote}/"
        if ref.startswith(prefix):
            candidate = ref.removeprefix(prefix)
            if candidate:
                return candidate

    for candidate in ("main", "master"):
        if _remote_ref_exists(repo_path, remote, candidate):
            return candidate

    current_sym = _run_git(repo_path, ["symbolic-ref", "--quiet", "--short", "HEAD"])
    if current_sym.returncode == 0:
        current = current_sym.stdout.strip()
        if current and _remote_ref_exists(repo_path, remote, current):
            return current

    return None


def _resolve_commit_sha(repo_path: Path, ref: str) -> str:
    """Resolve ref to a commit SHA or raise WorktreeSyncError."""
    proc = _run_git(repo_path, ["rev-parse", "--verify", f"{ref}^{{commit}}"])
    if proc.returncode != 0:
        detail = proc.stderr.strip() or proc.stdout.strip() or f"invalid ref {ref!r}"
        raise WorktreeSyncError(f"Unable to resolve Git ref {ref!r}: {detail}")
    return proc.stdout.strip()


def _find_conflict_markers(worktree_path: Path, rel_paths: set[str]) -> str | None:
    """Scan rel_paths line-by-line for Git merge conflict markers."""
    for rel_path in sorted(rel_paths):
        target = worktree_path / rel_path
        if not target.is_file():
            continue
        text = target.read_text(encoding="utf-8", errors="replace")
        for line in text.splitlines():
            if (
                line.startswith("<<<<<<< ")
                or line.startswith(">>>>>>> ")
                or line.strip() == "======="
            ):
                return rel_path
    return None


def commit_worktree_changes(worktree_path: Path, message: str) -> str | None:
    """Stage and commit all pending worktree changes, returning the commit SHA or None."""
    resolved_wt = _ensure_git_repo(worktree_path)
    status_proc = _run_git(resolved_wt, ["status", "--porcelain"])
    if status_proc.returncode != 0:
        detail = status_proc.stderr.strip() or status_proc.stdout.strip()
        raise WorktreeError(f"Failed to check git status: {detail}")
    if not status_proc.stdout.strip():
        return None

    _stage_worktree_changes(resolved_wt, error_cls=WorktreeError)

    staged_proc = _run_git(resolved_wt, ["diff", "--cached", "--quiet"])
    if staged_proc.returncode == 0:
        return None

    commit_proc = _run_git(
        resolved_wt,
        [*_GIT_COMMIT_IDENTITY, "commit", "-m", message],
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

    def inspect_diff_details(
        self,
        worktree_path: Path,
        base_ref: str = "HEAD",
    ) -> tuple[FileDiffDetail, ...]:
        """Inspect per-file diff statuses, line counts, and added content lines for test files."""
        return inspect_worktree_diff_details(worktree_path=worktree_path, base_ref=base_ref)

    def candidate_digest(self, worktree_path: Path) -> str:
        names = _list_git_paths(
            worktree_path, ["ls-files", "-z", "--cached", "--others", "--exclude-standard"]
        )
        entries = []
        for name, path, info in _source_files(worktree_path.resolve(), names):
            link = stat.S_ISLNK(info.st_mode)
            digest = (
                hashlib.sha256(os.fsencode(os.readlink(path))).digest()
                if link
                else cached_digest(path, info)
            )
            entries.append((name, digest, link))
        return digest_entries(entries)

    def committed_content(
        self, worktree_path: Path, paths: Sequence[str], *, base_ref: str = "HEAD"
    ) -> dict[str, str]:
        _validate_git_ref_token(base_ref, "base_ref")
        found = dict.fromkeys(paths, "")
        names = [*found]
        for start in range(0, len(names), 500):  # A command line has a maximum length.
            some = names[start : start + 500]
            for entry in _list_git_paths(
                worktree_path, ["--literal-pathspecs", "ls-tree", "-z", base_ref, "--", *some]
            ):
                identity, _, path = entry.partition("\t")
                found[path] = identity
        return found

    def snapshot_tree(self, worktree_path: Path) -> str:
        """Store the current files as a Git tree, without touching the index or any branch."""
        resolved_wt = _ensure_git_repo(worktree_path)
        located = ["rev-parse", "--path-format=absolute", "--git-path", "index"]
        found = _run_git(resolved_wt, located)
        with tempfile.TemporaryDirectory(prefix="factory-tree-") as folder:
            index = Path(folder) / "index"
            if found.returncode == 0 and Path(found.stdout.strip()).is_file():
                # Starting from the real index keeps files that are tracked and also ignored.
                # Its date tells Git which files it cannot trust to be unchanged.
                shutil.copy2(found.stdout.strip(), index)
            for args in (["add", "-A"], ["write-tree"]):
                done = subprocess.run(
                    ["git", "-C", str(resolved_wt), *args],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    env={**os.environ, "GIT_INDEX_FILE": str(index)},
                )
                if done.returncode != 0:
                    raise WorktreeError(f"Failed to record the candidate: {done.stderr.strip()}")
        return done.stdout.strip()

    def tree_delta(
        self,
        worktree_path: Path,
        old: str,
        new: str,
        *,
        synced: tuple[str, str] | None = None,
    ) -> ReviewDelta:
        """Compare two recorded trees, without the files that only the main branch changed."""
        resolved_wt = _ensure_git_repo(worktree_path)
        options = [
            "--no-color",
            "--no-ext-diff",
            "--no-textconv",
            "--no-renames",
            "--ignore-submodules=none",
        ]

        def diff(*args: str) -> str:
            command = ["-c", "core.quotePath=false", "diff", *options, *args, "--"]
            done = _run_git(resolved_wt, command)
            if done.returncode != 0:
                raise WorktreeError(f"Failed to compare candidates: {done.stderr.strip()}")
            return done.stdout

        for tree in (old, new):
            _validate_git_ref_token(tree, "tree")
        rows = [row.split("\t", 2) for row in diff("--numstat", "-z", old, new).split("\0") if row]
        for ref in synced or ():
            _validate_git_ref_token(ref, "base")
        if synced and all(
            _run_git(resolved_wt, ["rev-parse", "-q", "--verify", ref]).returncode == 0
            for ref in synced
        ):
            # A file is the candidate's own if it differs from the main branch on either side.
            # One that only matches it now lost a change that had been reviewed.
            own = {
                name
                for base, tree in zip(synced, (old, new), strict=True)
                for name in diff("--name-only", "-z", base, tree).split("\0")
            }
            rows = [row for row in rows if row[2] in own]
        return ReviewDelta(
            files=tuple(sorted(row[2] for row in rows)),
            lines=sum(int(n) for row in rows for n in row[:2] if n != "-"),
            patch=diff(old, new) if rows else "",
        )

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

    def resolve_base_ref(
        self,
        repo_path: Path,
        requested_base_ref: str | None = None,
        remote: str = "origin",
        default_branch: str | None = None,
        fetch: bool = True,
        timeout_sec: int = 120,
    ) -> GitSyncResult:
        """Fetch remote (if configured) and resolve the effective base SHA for a new worktree."""
        resolved_repo = _ensure_git_repo(repo_path)
        clean_remote, clean_default = _validate_remote_and_branch(remote, default_branch)
        clean_requested = (
            _validate_git_ref_token(requested_base_ref, "base_ref")
            if requested_base_ref is not None
            else None
        )

        if not _has_remote(resolved_repo, clean_remote):
            target = (
                clean_requested
                if clean_requested is not None and clean_requested.upper() != "AUTO"
                else "HEAD"
            )
            sha = _resolve_commit_sha(resolved_repo, target)
            return GitSyncResult(
                remote=clean_remote,
                target_ref=target,
                resolved_sha=sha,
                fetched=False,
                default_branch=clean_default,
            )

        fetched = False
        if fetch:
            _fetch_remote(resolved_repo, clean_remote, timeout_sec)
            fetched = True

        detected_branch = _detect_remote_default_branch(resolved_repo, clean_remote, clean_default)
        if clean_requested is not None and clean_requested.upper() != "AUTO":
            target = clean_requested
        elif detected_branch is not None and _remote_ref_exists(
            resolved_repo, clean_remote, detected_branch
        ):
            target = f"{clean_remote}/{detected_branch}"
        else:
            target = "HEAD"

        sha = _resolve_commit_sha(resolved_repo, target)
        return GitSyncResult(
            remote=clean_remote,
            target_ref=target,
            resolved_sha=sha,
            fetched=fetched,
            default_branch=detected_branch,
        )

    def merge_remote_default(
        self,
        worktree_path: Path,
        remote: str = "origin",
        default_branch: str | None = None,
        fetch: bool = True,
        timeout_sec: int = 120,
    ) -> MergeSyncResult:
        """Merge remote default branch into the worktree using `git merge --no-edit`."""
        resolved_wt = _ensure_git_repo(worktree_path)
        clean_remote, clean_default = _validate_remote_and_branch(remote, default_branch)

        if not _has_remote(resolved_wt, clean_remote):
            return MergeSyncResult(
                status=MergeSyncStatus.SKIPPED_NO_REMOTE,
                target_ref=f"{clean_remote}/{clean_default or 'HEAD'}",
                detail=f"Remote '{clean_remote}' is not configured.",
            )

        if fetch:
            _fetch_remote(resolved_wt, clean_remote, timeout_sec)

        detected_branch = _detect_remote_default_branch(resolved_wt, clean_remote, clean_default)
        if detected_branch is None or not _remote_ref_exists(
            resolved_wt, clean_remote, detected_branch
        ):
            return MergeSyncResult(
                status=MergeSyncStatus.SKIPPED_NO_REMOTE,
                target_ref=f"{clean_remote}/{clean_default or 'HEAD'}",
                detail=f"No remote branch found for remote '{clean_remote}'.",
            )

        target_ref = f"{clean_remote}/{detected_branch}"
        # Read before any agent touches the merge: it is the base of what the task itself changes.
        target_sha = _resolve_commit_sha(resolved_wt, target_ref)
        ancestor_proc = _run_git(resolved_wt, ["merge-base", "--is-ancestor", target_ref, "HEAD"])
        if ancestor_proc.returncode == 0:
            return MergeSyncResult(
                status=MergeSyncStatus.UP_TO_DATE, target_ref=target_ref, target_sha=target_sha
            )

        merge_proc = _run_git(
            resolved_wt,
            [*_GIT_COMMIT_IDENTITY, "merge", "--no-edit", target_ref],
            timeout_sec=timeout_sec,
        )
        if merge_proc.returncode == 0:
            sha = _resolve_commit_sha(resolved_wt, "HEAD")
            return MergeSyncResult(
                status=MergeSyncStatus.MERGED,
                target_ref=target_ref,
                target_sha=target_sha,
                commit_sha=sha,
            )

        unmerged_proc = _run_git(resolved_wt, ["diff", "--name-only", "--diff-filter=U"])
        conflicted = tuple(
            sorted(line.strip() for line in unmerged_proc.stdout.splitlines() if line.strip())
        )
        if conflicted:
            detail = merge_proc.stderr.strip() or merge_proc.stdout.strip()
            return MergeSyncResult(
                status=MergeSyncStatus.CONFLICT,
                target_ref=target_ref,
                target_sha=target_sha,
                conflicted_files=conflicted,
                detail=detail,
            )

        self.abort_merge(resolved_wt)
        detail = merge_proc.stderr.strip() or merge_proc.stdout.strip() or "git merge failed"
        raise WorktreeSyncError(f"Failed to merge {target_ref}: {detail}")

    def sync_repo_fast_forward(
        self,
        repo_path: Path,
        remote: str = "origin",
        default_branch: str | None = None,
        fetch: bool = True,
        timeout_sec: int = 120,
    ) -> FastForwardSyncResult:
        """Safely fetch and fast-forward a clean local repo against `<remote>/<default_branch>`."""
        resolved_repo = _ensure_git_repo(repo_path)
        clean_remote, clean_default = _validate_remote_and_branch(remote, default_branch)

        if not _has_remote(resolved_repo, clean_remote):
            return FastForwardSyncResult(
                status=FastForwardSyncStatus.SKIPPED_NO_REMOTE,
                remote=clean_remote,
                target_ref=f"{clean_remote}/{clean_default or 'HEAD'}",
                detail=f"Remote '{clean_remote}' is not configured.",
            )

        if self.is_worktree_dirty(resolved_repo):
            return FastForwardSyncResult(
                status=FastForwardSyncStatus.SKIPPED_DIRTY,
                remote=clean_remote,
                target_ref=f"{clean_remote}/{clean_default or 'HEAD'}",
                detail="Local working tree has uncommitted or untracked changes.",
            )

        fetched = False
        if fetch:
            _fetch_remote(resolved_repo, clean_remote, timeout_sec)
            fetched = True

        detected_branch = _detect_remote_default_branch(resolved_repo, clean_remote, clean_default)
        if detected_branch is None or not _remote_ref_exists(
            resolved_repo, clean_remote, detected_branch
        ):
            return FastForwardSyncResult(
                status=FastForwardSyncStatus.SKIPPED_NO_REMOTE,
                remote=clean_remote,
                target_ref=f"{clean_remote}/{clean_default or 'HEAD'}",
                fetched=fetched,
                detail=f"No remote branch found for remote '{clean_remote}'.",
            )

        target_ref = f"{clean_remote}/{detected_branch}"
        head_sym = _run_git(resolved_repo, ["symbolic-ref", "--quiet", "--short", "HEAD"])
        current_branch = head_sym.stdout.strip() if head_sym.returncode == 0 else None
        if current_branch != detected_branch:
            return FastForwardSyncResult(
                status=FastForwardSyncStatus.SKIPPED_BRANCH_MISMATCH,
                remote=clean_remote,
                target_ref=target_ref,
                fetched=fetched,
                detail=(
                    f"Current branch '{current_branch or 'DETACHED'}' does not match "
                    f"target branch '{detected_branch}'."
                ),
            )

        head_proc = _run_git(resolved_repo, ["rev-parse", "--verify", "--quiet", "HEAD"])
        if head_proc.returncode != 0:
            return FastForwardSyncResult(
                status=FastForwardSyncStatus.SKIPPED_NON_FAST_FORWARD,
                remote=clean_remote,
                target_ref=target_ref,
                fetched=fetched,
                detail="Repository has no HEAD commit yet.",
            )
        previous_sha = head_proc.stdout.strip()

        ancestor_proc = _run_git(resolved_repo, ["merge-base", "--is-ancestor", target_ref, "HEAD"])
        if ancestor_proc.returncode == 0:
            return FastForwardSyncResult(
                status=FastForwardSyncStatus.UP_TO_DATE,
                remote=clean_remote,
                target_ref=target_ref,
                previous_sha=previous_sha,
                resolved_sha=previous_sha,
                fetched=fetched,
            )

        ff_proc = _run_git(
            resolved_repo,
            ["merge", "--ff-only", target_ref],
            timeout_sec=timeout_sec,
        )
        if ff_proc.returncode == 0:
            new_sha = _resolve_commit_sha(resolved_repo, "HEAD")
            return FastForwardSyncResult(
                status=FastForwardSyncStatus.FAST_FORWARDED,
                remote=clean_remote,
                target_ref=target_ref,
                previous_sha=previous_sha,
                resolved_sha=new_sha,
                fetched=fetched,
            )

        detail = ff_proc.stderr.strip() or ff_proc.stdout.strip() or "fast-forward not possible"
        return FastForwardSyncResult(
            status=FastForwardSyncStatus.SKIPPED_NON_FAST_FORWARD,
            remote=clean_remote,
            target_ref=target_ref,
            previous_sha=previous_sha,
            resolved_sha=previous_sha,
            fetched=fetched,
            detail=detail,
        )

    def list_recent_commits(
        self,
        repo_path: Path,
        *,
        ref: str | None = None,
        remote: str = "origin",
        default_branch: str | None = None,
        limit: int = 8,
    ) -> RecentCommitsResult:
        """Read a bounded read-only git log summary for ref or remote default branch."""
        if limit <= 0:
            raise WorktreeError("'limit' must be > 0.")
        bounded_limit = min(limit, 20)
        resolved_repo = _ensure_git_repo(repo_path)

        if ref is not None:
            target_ref = _validate_git_ref_token(ref, "ref")
        else:
            clean_remote, clean_default = _validate_remote_and_branch(remote, default_branch)
            target_ref = "HEAD"
            if _has_remote(resolved_repo, clean_remote):
                detected = _detect_remote_default_branch(resolved_repo, clean_remote, clean_default)
                if detected is not None and _remote_ref_exists(
                    resolved_repo, clean_remote, detected
                ):
                    target_ref = f"{clean_remote}/{detected}"

        verify_proc = _run_git(
            resolved_repo,
            ["rev-parse", "--verify", "--quiet", f"{target_ref}^{{commit}}"],
        )
        if verify_proc.returncode != 0:
            return RecentCommitsResult(target_ref=target_ref, commits=())

        log_proc = _run_git(
            resolved_repo,
            [
                "log",
                f"-n{bounded_limit}",
                "--date=short",
                "--pretty=format:%h %ad %s",
                target_ref,
            ],
        )
        if log_proc.returncode != 0:
            return RecentCommitsResult(target_ref=target_ref, commits=())

        commits: list[str] = []
        for raw_line in log_proc.stdout.splitlines():
            cleaned = " ".join(raw_line.split())
            if not cleaned:
                continue
            if len(cleaned) > 140:
                cleaned = f"{cleaned[:137].rstrip()}..."
            commits.append(cleaned)
        return RecentCommitsResult(target_ref=target_ref, commits=tuple(commits))

    def complete_merge(
        self,
        worktree_path: Path,
        conflicted_files: tuple[str, ...] = (),
        message: str | None = None,
    ) -> str:
        """Verify zero unmerged files/conflict markers, stage, and commit an active merge."""
        resolved_wt = _ensure_git_repo(worktree_path)
        unmerged_proc = _run_git(resolved_wt, ["diff", "--name-only", "--diff-filter=U"])
        unmerged = [line.strip() for line in unmerged_proc.stdout.splitlines() if line.strip()]
        if unmerged:
            raise WorktreeSyncError(
                f"Cannot complete merge; unmerged paths remain: {', '.join(sorted(unmerged))}"
            )

        candidates = set(conflicted_files)
        status_proc = _run_git(resolved_wt, ["status", "--porcelain"])
        if status_proc.returncode == 0:
            for line in status_proc.stdout.splitlines():
                if len(line) > 3:
                    path_part = line[3:].strip()
                    if " -> " in path_part:
                        path_part = path_part.split(" -> ", 1)[1].strip()
                    if path_part:
                        candidates.add(path_part)
        cached_proc = _run_git(resolved_wt, ["diff", "--name-only", "--cached"])
        if cached_proc.returncode == 0:
            for line in cached_proc.stdout.splitlines():
                if line.strip():
                    candidates.add(line.strip())

        marker_file = _find_conflict_markers(resolved_wt, candidates)
        if marker_file is not None:
            raise WorktreeSyncError(
                f"Cannot complete merge; conflict markers remain in '{marker_file}'."
            )

        _stage_worktree_changes(resolved_wt, error_cls=WorktreeSyncError)
        commit_args = [*_GIT_COMMIT_IDENTITY, "commit"]
        if message:
            commit_args.extend(["-m", message])
        else:
            commit_args.append("--no-edit")

        commit_proc = _run_git(resolved_wt, commit_args)
        if commit_proc.returncode != 0:
            detail = commit_proc.stderr.strip() or commit_proc.stdout.strip()
            raise WorktreeSyncError(f"Failed to commit resolved merge: {detail}")

        return _resolve_commit_sha(resolved_wt, "HEAD")

    def abort_merge(self, worktree_path: Path) -> None:
        """Abort an active merge in the worktree (no-op if no merge is active)."""
        resolved_wt = _ensure_git_repo(worktree_path)
        merge_head = _run_git(resolved_wt, ["rev-parse", "--verify", "--quiet", "MERGE_HEAD"])
        if merge_head.returncode == 0:
            _run_git(resolved_wt, ["merge", "--abort"])

    def is_worktree_dirty(self, worktree_path: Path) -> bool:
        """Return True when the worktree has uncommitted tracked or untracked changes."""
        resolved_wt = _ensure_git_repo(worktree_path)
        proc = _run_git(resolved_wt, ["status", "--porcelain"])
        if proc.returncode != 0:
            detail = proc.stderr.strip() or proc.stdout.strip()
            raise WorktreeSyncError(f"Failed to check worktree status: {detail}")
        return bool(proc.stdout.strip())

    def prune_metadata(self, repo_path: Path) -> None:
        """Prune stale Git worktree administrative metadata (`git worktree prune`)."""
        resolved_repo = _ensure_git_repo(repo_path)
        proc = _run_git(resolved_repo, ["worktree", "prune"])
        if proc.returncode != 0:
            detail = proc.stderr.strip() or proc.stdout.strip()
            raise WorktreeSyncError(f"Failed to prune worktree metadata: {detail}")

    def capture_unified_diff(
        self,
        worktree_path: Path,
        base_ref: str = "HEAD",
        max_bytes: int = 512_000,
    ) -> str:
        """Capture a bounded no-color unified diff (tracked + untracked text) vs base_ref."""
        return capture_worktree_unified_diff(
            worktree_path=worktree_path,
            base_ref=base_ref,
            max_bytes=max_bytes,
        )

    def capture_test_diff(
        self,
        worktree_path: Path,
        base_ref: str = "HEAD",
        max_bytes: int = 32_768,
    ) -> str:
        """Capture a bounded no-color unified diff restricted to test files vs base_ref."""
        return capture_worktree_test_diff(
            worktree_path=worktree_path,
            base_ref=base_ref,
            max_bytes=max_bytes,
        )

    def prepare_base_red_checkout(
        self,
        worktree_path: Path,
        base_ref: str,
        test_files: Sequence[str],
    ) -> Path:
        """Create an isolated detached checkout of base_ref and overlay only test_files."""
        resolved_wt = _ensure_git_repo(worktree_path)
        clean_base_ref = _validate_git_ref_token(base_ref, "base_ref")
        resolved_sha = _resolve_commit_sha(resolved_wt, clean_base_ref)

        base_dir = self._worktree_base_dir.resolve()
        base_dir.mkdir(parents=True, exist_ok=True)
        temp_parent = Path(tempfile.mkdtemp(prefix=".basered-", dir=base_dir))
        checkout_path = temp_parent / "checkout"

        add_proc = _run_git(
            resolved_wt,
            ["worktree", "add", "--detach", str(checkout_path), resolved_sha],
        )
        if add_proc.returncode != 0:
            shutil.rmtree(temp_parent, ignore_errors=True)
            detail = add_proc.stderr.strip() or add_proc.stdout.strip()
            raise WorktreeError(f"Failed to create Base-Red detached checkout: {detail}")

        try:
            for bootstrap_link in (".venv", "node_modules"):
                src_link = resolved_wt / bootstrap_link
                dst_link = checkout_path / bootstrap_link
                if src_link.exists() and not dst_link.exists():
                    target_path = src_link.resolve()
                    dst_link.symlink_to(target_path)

            resolved_checkout = checkout_path.resolve()
            for raw_rel in test_files:
                rel_path = raw_rel.strip().replace("\\", "/")
                if not rel_path or rel_path.startswith("/") or ".." in Path(rel_path).parts:
                    continue
                if not is_test_path(rel_path):
                    continue
                src_file = (resolved_wt / rel_path).resolve()
                try:
                    src_file.relative_to(resolved_wt)
                except ValueError:
                    continue
                if src_file.is_symlink() or not src_file.is_file():
                    continue
                dst_file = (resolved_checkout / rel_path).resolve()
                try:
                    dst_file.relative_to(resolved_checkout)
                except ValueError:
                    continue
                dst_file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_file, dst_file)
        except Exception:
            self.cleanup_base_red_checkout(resolved_wt, checkout_path)
            raise

        return checkout_path

    def base_checkout_is_isolated(self, worktree_path: Path) -> bool:
        """False if the dependencies shared with a base checkout load the candidate's sources."""
        root = worktree_path.resolve()
        for site in root.glob(".venv/lib/python*/site-packages"):
            # Editable installations record where the sources are.
            for record in (*site.glob("*.pth"), *site.glob("__editable__*")):
                if record.is_file() and str(root) in record.read_text("utf-8", "replace"):
                    return False
        modules = root / "node_modules"
        for package in (*modules.glob("*"), *modules.glob("@*/*")):
            if package.is_symlink():
                target = package.resolve()
                if target.is_relative_to(root) and not target.is_relative_to(modules.resolve()):
                    return False
        return True

    def cleanup_base_red_checkout(
        self,
        worktree_path: Path,
        checkout_path: Path,
    ) -> None:
        """Remove an ephemeral Base-Red detached checkout and prune Git metadata."""
        resolved_wt = worktree_path.resolve()
        resolved_checkout = checkout_path.resolve()
        if resolved_wt.is_dir():
            _run_git(resolved_wt, ["worktree", "remove", "--force", str(resolved_checkout)])
        if resolved_checkout.exists():
            shutil.rmtree(resolved_checkout, ignore_errors=True)
        parent = resolved_checkout.parent
        if parent.name.startswith(".basered-") and parent.exists():
            shutil.rmtree(parent, ignore_errors=True)
        if resolved_wt.is_dir():
            _run_git(resolved_wt, ["worktree", "prune"])

    def inspect_worktree_state(
        self,
        repo_path: Path,
        worktree_path: Path | None,
        branch_name: str | None,
        base_ref: str | None = None,
    ) -> WorktreeInspection:
        """Inspect worktree availability, branch/repo correspondence, base ref, and changes."""
        issues: list[str] = []
        try:
            resolved_repo = _ensure_git_repo(repo_path)
        except WorktreeError as exc:
            return WorktreeInspection(
                worktree_exists=False,
                branch_exists=False,
                branch_matches=False,
                repo_matches=False,
                has_merge_conflict=False,
                base_ref_resolvable=False,
                issues=(str(exc),),
            )

        clean_branch = branch_name.strip() if branch_name and branch_name.strip() else None
        branch_exists = False
        has_remote_branch = False
        if clean_branch:
            ref_proc = _run_git(
                resolved_repo,
                ["show-ref", "--verify", "--quiet", f"refs/heads/{clean_branch}"],
            )
            branch_exists = ref_proc.returncode == 0
            rem_proc = _run_git(
                resolved_repo,
                ["show-ref", "--verify", "--quiet", f"refs/remotes/origin/{clean_branch}"],
            )
            has_remote_branch = rem_proc.returncode == 0

        resolved_base_ref: str | None = None
        base_ref_resolvable = True
        if base_ref and base_ref.strip():
            clean_base = base_ref.strip()
            base_proc = _run_git(
                resolved_repo, ["rev-parse", "--verify", f"{clean_base}^{{commit}}"]
            )
            if base_proc.returncode == 0:
                resolved_base_ref = base_proc.stdout.strip()
            else:
                base_ref_resolvable = False
                issues.append(f"La revisión base '{clean_base}' no se resuelve en el repositorio.")

        wt_exists = False
        if worktree_path is not None and worktree_path.is_dir():
            wt_check = _run_git(worktree_path, ["rev-parse", "--is-inside-work-tree"])
            wt_exists = wt_check.returncode == 0 and wt_check.stdout.strip().lower() == "true"

        if not wt_exists:
            changed_files: tuple[str, ...] = ()
            spec_files: tuple[str, ...] = ()
            has_commit_ahead = False
            if branch_exists and clean_branch:
                diff_base = resolved_base_ref or "HEAD"
                ahead_proc = _run_git(
                    resolved_repo, ["rev-list", "--count", f"{diff_base}..{clean_branch}"]
                )
                if ahead_proc.returncode == 0 and ahead_proc.stdout.strip().isdigit():
                    has_commit_ahead = int(ahead_proc.stdout.strip()) > 0
                names_proc = _run_git(
                    resolved_repo,
                    [
                        "-c",
                        "core.quotePath=false",
                        "diff",
                        "--name-only",
                        f"{diff_base}..{clean_branch}",
                        "--",
                    ],
                )
                if names_proc.returncode == 0:
                    changed_files = tuple(
                        sorted(
                            line.strip() for line in names_proc.stdout.splitlines() if line.strip()
                        )
                    )
            issues.append(
                f"Worktree ausente en disco ({worktree_path or 'sin ruta'})."
                + (
                    f" La rama '{clean_branch}' sigue disponible para reacoplar sin perder commits."
                    if branch_exists
                    else (
                        " Tampoco existe la rama local; solo puede recrearse un worktree "
                        "nuevo si se confirma explícitamente."
                    )
                )
            )
            return WorktreeInspection(
                worktree_exists=False,
                branch_exists=branch_exists,
                branch_matches=False,
                repo_matches=True,
                has_merge_conflict=False,
                base_ref_resolvable=base_ref_resolvable,
                current_branch=None,
                resolved_base_ref=resolved_base_ref,
                has_commit_ahead=has_commit_ahead,
                has_remote_branch=has_remote_branch,
                changed_files=changed_files,
                untracked_files=(),
                added_lines=0,
                deleted_lines=0,
                spec_files=spec_files,
                issues=tuple(issues),
            )

        assert worktree_path is not None
        resolved_wt = worktree_path.resolve()
        branch_proc = _run_git(resolved_wt, ["rev-parse", "--abbrev-ref", "HEAD"])
        current_branch = branch_proc.stdout.strip() if branch_proc.returncode == 0 else None
        branch_matches = clean_branch is None or current_branch == clean_branch
        if not branch_matches:
            issues.append(
                f"El worktree apunta a la rama '{current_branch or 'desconocida'}' "
                f"en lugar de '{clean_branch}'."
            )

        repo_common = _run_git(resolved_repo, ["rev-parse", "--git-common-dir"])
        wt_common = _run_git(resolved_wt, ["rev-parse", "--git-common-dir"])
        repo_matches = True
        if repo_common.returncode == 0 and wt_common.returncode == 0:
            repo_git_dir = (resolved_repo / repo_common.stdout.strip()).resolve()
            wt_git_dir = (resolved_wt / wt_common.stdout.strip()).resolve()
            repo_matches = repo_git_dir == wt_git_dir
            if not repo_matches:
                issues.append("El worktree no pertenece al repositorio registrado en la tarea.")

        merge_head = _run_git(resolved_wt, ["rev-parse", "--verify", "--quiet", "MERGE_HEAD"])
        unmerged = _run_git(resolved_wt, ["diff", "--name-only", "--diff-filter=U"])
        has_merge_conflict = merge_head.returncode == 0 or bool(unmerged.stdout.strip())
        if has_merge_conflict:
            issues.append("El worktree tiene un merge conflictivo sin resolver ni abortar.")

        diff_base = resolved_base_ref
        if diff_base is None:
            for candidate in ("main", "master"):
                mb = _run_git(resolved_wt, ["merge-base", "HEAD", candidate])
                if mb.returncode == 0 and mb.stdout.strip():
                    diff_base = mb.stdout.strip()
                    break
        diff_base = diff_base or "HEAD"

        has_commit_ahead = False
        ahead_proc = _run_git(resolved_wt, ["rev-list", "--count", f"{diff_base}..HEAD"])
        if ahead_proc.returncode == 0 and ahead_proc.stdout.strip().isdigit():
            has_commit_ahead = int(ahead_proc.stdout.strip()) > 0

        try:
            changed_files, added_lines, deleted_lines = inspect_worktree_diff(
                resolved_wt, base_ref=diff_base
            )
        except WorktreeError:
            changed_files, added_lines, deleted_lines = (), 0, 0

        try:
            untracked_files = tuple(
                sorted(
                    _list_git_paths(
                        resolved_wt, ["ls-files", "-z", "--others", "--exclude-standard"]
                    )
                )
            )
        except WorktreeError:
            untracked_files = ()

        tracked_specs = _list_git_paths(
            resolved_wt,
            ["ls-files", "-z", "--", "specs/", "odd/tasks/"],
        )
        spec_files = tuple(
            sorted(
                {
                    p
                    for p in (*changed_files, *untracked_files, *tracked_specs)
                    if p.startswith("specs/")
                    or p.startswith("odd/tasks/")
                    or p.rsplit("/", 1)[-1].lower() in {"spec.md", "plan.md", "tasks.md"}
                }
            )
        )

        return WorktreeInspection(
            worktree_exists=True,
            branch_exists=branch_exists or bool(current_branch),
            branch_matches=branch_matches,
            repo_matches=repo_matches,
            has_merge_conflict=has_merge_conflict,
            base_ref_resolvable=base_ref_resolvable,
            current_branch=current_branch,
            resolved_base_ref=resolved_base_ref,
            has_commit_ahead=has_commit_ahead,
            has_remote_branch=has_remote_branch,
            changed_files=changed_files,
            untracked_files=untracked_files,
            added_lines=added_lines,
            deleted_lines=deleted_lines,
            spec_files=spec_files,
            issues=tuple(issues),
        )

    def reattach_worktree(
        self,
        repo_path: Path,
        task_id: str,
        branch_name: str,
        worktree_path: Path | None = None,
    ) -> WorktreeInfo:
        """Attach a worktree to an existing task branch without overwriting prior commits."""
        resolved_repo = _ensure_git_repo(repo_path)
        safe_task_id = _sanitize_task_id(task_id)
        clean_branch = _validate_git_ref_token(branch_name, "branch_name")

        ref_proc = _run_git(
            resolved_repo,
            ["show-ref", "--verify", "--quiet", f"refs/heads/{clean_branch}"],
        )
        if ref_proc.returncode != 0:
            raise WorktreeError(
                f"Cannot reattach worktree: branch '{clean_branch}' does not exist."
            )

        _run_git(resolved_repo, ["worktree", "prune"])
        base_dir = self._worktree_base_dir.resolve()
        base_dir.mkdir(parents=True, exist_ok=True)
        target_path = (
            worktree_path.resolve()
            if worktree_path is not None
            else (base_dir / safe_task_id).resolve()
        )
        if target_path.exists():
            raise WorktreeError(f"Target worktree path already exists: {target_path}")

        add_proc = _run_git(
            resolved_repo,
            ["worktree", "add", str(target_path), clean_branch],
        )
        if add_proc.returncode != 0:
            detail = add_proc.stderr.strip() or add_proc.stdout.strip()
            raise WorktreeError(f"Failed to reattach git worktree: {detail}")

        sha_proc = _run_git(target_path, ["rev-parse", "HEAD"])
        head_sha = sha_proc.stdout.strip() if sha_proc.returncode == 0 else "HEAD"
        return WorktreeInfo(
            task_id=safe_task_id,
            repo_path=resolved_repo,
            worktree_path=target_path,
            branch_name=clean_branch,
            base_ref=head_sha,
            setup_executed=False,
        )

    def resolve_commit_ref(
        self,
        repo_path: Path,
        commit_ref: str,
    ) -> tuple[str, str | None]:
        """Verify commit_ref resolves to a Git commit SHA and optional browse URL."""
        resolved_repo = _ensure_git_repo(repo_path)
        cleaned = _validate_git_ref_token(commit_ref.strip(), "commit_ref")
        proc = _run_git(resolved_repo, ["rev-parse", "--verify", f"{cleaned}^{{commit}}"])
        if proc.returncode != 0:
            detail = proc.stderr.strip() or proc.stdout.strip() or f"invalid ref {cleaned!r}"
            raise WorktreeError(f"Unable to resolve Git commit {commit_ref!r}: {detail}")
        full_sha = proc.stdout.strip()
        remote_proc = _run_git(resolved_repo, ["remote", "get-url", "origin"])
        commit_url = (
            _derive_commit_url(remote_proc.stdout, full_sha)
            if remote_proc.returncode == 0
            else None
        )
        return full_sha, commit_url

    def inspect_repo_identity(
        self,
        repo_path: Path,
        worktree_path: Path | None = None,
        remote: str = "origin",
        existing_pr_url: str | None = None,
    ) -> RepoIdentity:
        """Resolve canonical repository/worktree identity and markers without mutating Git."""
        issues: list[str] = []
        raw_repo_str = str(repo_path)
        try:
            resolved_repo = repo_path.resolve()
        except OSError:
            return RepoIdentity(
                repo_path=raw_repo_str,
                worktree_path=str(worktree_path) if worktree_path else None,
                remote_name=remote,
                pr_url_remote=extract_pr_repo_slug(existing_pr_url),
                identity_issues=("unresolvable_repo_path",),
            )

        if not resolved_repo.is_dir():
            return RepoIdentity(
                repo_path=str(resolved_repo),
                worktree_path=str(worktree_path) if worktree_path else None,
                remote_name=remote,
                pr_url_remote=extract_pr_repo_slug(existing_pr_url),
                identity_issues=("repo_path_missing",),
            )

        git_common_dir = _resolve_git_common_dir_path(resolved_repo)
        if git_common_dir is None:
            issues.append("missing_git_common_dir")

        worktree_common_dir: str | None = None
        resolved_wt: Path | None = None
        if worktree_path is not None:
            try:
                resolved_wt = worktree_path.resolve()
            except OSError:
                issues.append("unresolvable_worktree_path")
            else:
                if not resolved_wt.is_dir():
                    issues.append("worktree_path_missing")
                else:
                    wt_common = _resolve_git_common_dir_path(resolved_wt)
                    if wt_common is None:
                        issues.append("missing_worktree_common_dir")
                    else:
                        worktree_common_dir = wt_common
                        if git_common_dir and wt_common != git_common_dir:
                            issues.append("worktree_repo_mismatch")

        remote_url: str | None = None
        normalized_remote: str | None = None
        if git_common_dir is not None:
            fetch_proc = _run_git(resolved_repo, ["remote", "get-url", "--all", remote])
            push_proc = _run_git(resolved_repo, ["remote", "get-url", "--push", "--all", remote])
            fetch_urls = (
                [line.strip() for line in fetch_proc.stdout.splitlines() if line.strip()]
                if fetch_proc.returncode == 0
                else []
            )
            push_urls = (
                [line.strip() for line in push_proc.stdout.splitlines() if line.strip()]
                if push_proc.returncode == 0
                else []
            )
            combined_urls = list(dict.fromkeys([*fetch_urls, *push_urls]))
            if combined_urls:
                norm_set = {normalize_repo_remote(u) for u in combined_urls}
                fetch_norms = {normalize_repo_remote(u) for u in fetch_urls}
                push_norms = {normalize_repo_remote(u) for u in push_urls}
                if len(norm_set) > 1:
                    remote_url = "; ".join(combined_urls)
                    normalized_remote = None
                    issues.append("ambiguous_remote_url")
                    if fetch_norms and push_norms and fetch_norms != push_norms:
                        issues.append("push_remote_mismatch")
                elif None in norm_set:
                    remote_url = (
                        combined_urls[0] if len(combined_urls) == 1 else "; ".join(combined_urls)
                    )
                    normalized_remote = None
                    issues.append("unnormalizable_remote")
                else:
                    remote_url = combined_urls[0]
                    normalized_remote = next(iter(norm_set))

        pr_url_remote = extract_pr_repo_slug(existing_pr_url)
        if pr_url_remote and normalized_remote and pr_url_remote != normalized_remote:
            issues.append("pr_url_remote_mismatch")

        head_target = (
            resolved_wt if (resolved_wt is not None and resolved_wt.is_dir()) else resolved_repo
        )
        head_sha: str | None = None
        is_dirty = False
        if _resolve_git_common_dir_path(head_target) is not None:
            sha_proc = _run_git(head_target, ["rev-parse", "HEAD"])
            if sha_proc.returncode == 0:
                candidate_sha = sha_proc.stdout.strip()
                if candidate_sha:
                    head_sha = candidate_sha
            status_proc = _run_git(head_target, ["status", "--porcelain"])
            if status_proc.returncode == 0:
                is_dirty = bool(status_proc.stdout.strip())

        markers = _detect_package_markers(head_target)
        if not markers and resolved_repo != head_target:
            markers = _detect_package_markers(resolved_repo)

        runtime_common = _detect_runtime_repo_common_dir()
        runtime_match = bool(
            runtime_common is not None
            and git_common_dir is not None
            and runtime_common == git_common_dir
        )

        return RepoIdentity(
            repo_path=str(resolved_repo),
            worktree_path=str(resolved_wt) if resolved_wt is not None else None,
            git_common_dir=git_common_dir,
            worktree_common_dir=worktree_common_dir,
            remote_name=remote,
            remote_url=remote_url,
            normalized_remote=normalized_remote,
            pr_url_remote=pr_url_remote,
            head_sha=head_sha,
            is_dirty=is_dirty,
            package_markers=markers,
            runtime_repo_match=runtime_match,
            identity_issues=tuple(dict.fromkeys(issues)),
        )

    def resolve_protected_repo_paths(self, entries: Sequence[str]) -> tuple[str, ...]:
        """Resolve local protected_repos entries following symlinks and Git common dirs."""
        return resolve_protected_repo_paths(entries)


def _resolve_git_common_dir_path(target_dir: Path) -> str | None:
    """Resolve canonical git common dir for target_dir."""
    proc = _run_git(target_dir, ["rev-parse", "--git-common-dir"])
    if proc.returncode != 0:
        return None
    raw = proc.stdout.strip()
    if not raw:
        return None
    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = target_dir / candidate
    try:
        return str(candidate.resolve())
    except OSError:
        return str(candidate)


def _detect_package_markers(repo_dir: Path) -> tuple[str, ...]:
    """Read package name markers from pyproject.toml or package.json without executing code."""
    markers: list[str] = []
    pyproject = repo_dir / "pyproject.toml"
    if pyproject.is_file():
        try:
            data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError):
            data = {}
        project_tbl = data.get("project") if isinstance(data, dict) else None
        if isinstance(project_tbl, dict):
            raw_name = project_tbl.get("name")
            norm_name = normalize_package_marker(raw_name if isinstance(raw_name, str) else None)
            if norm_name in PROTECTED_PACKAGE_MARKERS and norm_name not in markers:
                markers.append(norm_name)

    package_json = repo_dir / "package.json"
    if package_json.is_file():
        try:
            data = json.loads(package_json.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            data = {}
        if isinstance(data, dict):
            raw_name = data.get("name")
            if isinstance(raw_name, str):
                short = raw_name.rsplit("/", 1)[-1]
                norm_name = normalize_package_marker(short)
                if norm_name in PROTECTED_PACKAGE_MARKERS and norm_name not in markers:
                    markers.append(norm_name)
    return tuple(markers)


def _detect_runtime_repo_common_dir() -> str | None:
    """Return canonical git common dir of the running compass_factory package if in a repo."""
    try:
        pkg_root = Path(__file__).resolve().parents[2]
    except (IndexError, OSError):
        return None
    if not pkg_root.is_dir():
        return None
    return _resolve_git_common_dir_path(pkg_root)


def _collect_repo_remote_slugs(repo_dir: Path) -> tuple[str, ...]:
    """Return normalized fetch/push remote slugs configured on a local protected repo."""
    if _resolve_git_common_dir_path(repo_dir) is None:
        return ()
    remotes_proc = _run_git(repo_dir, ["remote"])
    if remotes_proc.returncode != 0:
        return ()
    slugs: list[str] = []
    seen: set[str] = set()
    for remote_name in remotes_proc.stdout.splitlines():
        name = remote_name.strip()
        if not name:
            continue
        for args in (
            ["remote", "get-url", "--all", name],
            ["remote", "get-url", "--push", "--all", name],
        ):
            proc = _run_git(repo_dir, args)
            if proc.returncode != 0:
                continue
            for raw_url in proc.stdout.splitlines():
                slug = normalize_repo_remote(raw_url.strip())
                if slug and slug not in seen:
                    seen.add(slug)
                    slugs.append(slug)
    return tuple(slugs)


def resolve_protected_repo_paths(entries: Sequence[str]) -> tuple[str, ...]:
    """Resolve local path entries in governance.protected_repos (paths, common dirs, remotes)."""
    resolved: list[str] = []
    seen: set[str] = set()
    for raw in entries:
        cleaned = raw.strip()
        if not cleaned or normalize_repo_remote(cleaned) is not None:
            continue
        candidate = Path(cleaned)
        try:
            real_path = candidate.resolve()
        except OSError:
            real_path = candidate
        for token in (
            str(real_path),
            _resolve_git_common_dir_path(real_path),
            *_collect_repo_remote_slugs(real_path),
        ):
            if token and token not in seen:
                seen.add(token)
                resolved.append(token)
    return tuple(resolved)
