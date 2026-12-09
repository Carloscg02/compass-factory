"""TDD tests for Spec 13 T2: SubprocessChecker extra_env, Git unified diff, and artifact merge."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.core.models import EvidenceArtifact, VerificationCommands, VerificationEvidence


def _init_git_repo(repo_path: Path) -> None:
    repo_path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.name", "Test User"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )
    (repo_path / "app.py").write_text("print('v1')\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "Initial commit"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )


def test_subprocess_checker_injects_extra_env_compass_artifacts_dir(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    staging = tmp_path / "staging"
    staging.mkdir()

    script = (
        f'"{sys.executable}" -c "'
        "import os, pathlib; "
        "d = pathlib.Path(os.environ['COMPASS_ARTIFACTS_DIR']); "
        "(d / 'proof.png').write_bytes(b'PNG_BYTES'); "
        "print('wrote artifact')"
        '"'
    )
    checker = SubprocessChecker()
    report = checker.run_commands(
        ws,
        commands=("e2e_cmd",),
        command_config=VerificationCommands(e2e_cmd=script),
        timeout_sec=30,
        extra_env={"COMPASS_ARTIFACTS_DIR": str(staging)},
    )

    assert report.passed is True
    assert (staging / "proof.png").read_bytes() == b"PNG_BYTES"


def test_git_worktree_capture_unified_diff_includes_tracked_untracked_and_truncates(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)

    wt_mgr = GitWorktreeManager(tmp_path / "worktrees")
    wt = wt_mgr.create_worktree(repo, "diff-task", base_ref="main")

    # Modify tracked file, add untracked text file, add untracked binary file
    (wt.worktree_path / "app.py").write_text("print('v2')\n", encoding="utf-8")
    (wt.worktree_path / "new_feature.py").write_text(
        "def hi():\n    return 'ok'\n", encoding="utf-8"
    )
    (wt.worktree_path / "blob.bin").write_bytes(b"\x00\x01\x02binary")

    full_diff = wt_mgr.capture_unified_diff(wt.worktree_path, base_ref="main", max_bytes=100_000)
    assert "diff --git a/app.py b/app.py" in full_diff
    assert "+print('v2')" in full_diff
    assert "diff --git a/new_feature.py b/new_feature.py" in full_diff
    assert "+def hi():" in full_diff
    assert "blob.bin" not in full_diff
    assert "\x1b[" not in full_diff

    truncated = wt_mgr.capture_unified_diff(wt.worktree_path, base_ref="main", max_bytes=90)
    assert len(truncated.encode("utf-8")) <= 90
    assert "... [diff truncated]" in truncated


def test_merge_evidence_artifacts_and_pr_markdown_formatting() -> None:
    from compass_factory.core.verification import (
        format_evidence_compact_summary,
        format_pr_evidence_markdown,
        merge_evidence_artifacts,
    )

    shot1 = EvidenceArtifact("login.png", "screenshot", "image/png", 120)
    shot2 = EvidenceArtifact("retry.png", "screenshot", "image/png", 200)
    vid1 = EvidenceArtifact("flow.mp4", "video", "video/mp4", 500)
    diff1 = EvidenceArtifact("diff.patch", "diff", "text/x-diff", 300)
    diff2 = EvidenceArtifact("diff.patch", "diff", "text/x-diff", 350)

    # Merging diff preserves media
    merged_gate = merge_evidence_artifacts(
        (shot1, vid1), (diff1,), replace_kinds=frozenset({"diff"})
    )
    assert merged_gate == (shot1, vid1, diff1)

    # Re-evaluating diff replaces old diff without duplicating
    merged_re_gate = merge_evidence_artifacts(
        merged_gate, (diff2,), replace_kinds=frozenset({"diff"})
    )
    assert merged_re_gate == (shot1, vid1, diff2)

    # Re-running check replaces screenshots/videos while keeping diff.patch if present
    merged_retry = merge_evidence_artifacts(
        merged_re_gate,
        (shot2,),
        replace_kinds=frozenset({"screenshot", "video"}),
    )
    assert merged_retry == (diff2, shot2)

    ev = VerificationEvidence(stage_id="risk_gate", artifacts=merged_retry)
    md = format_pr_evidence_markdown(ev)
    assert "`diff.patch`" in md
    assert "`retry.png`" in md
    assert "artifacts=2" in format_evidence_compact_summary(ev)
