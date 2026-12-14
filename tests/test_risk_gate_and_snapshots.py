"""TDD tests for RiskGate and GitWorktreeManager diff, snapshot/restore, and commit."""

from __future__ import annotations

import subprocess
from pathlib import Path

from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.core.models import RiskEvaluation, RiskLevel, RiskPolicyConfig
from compass_factory.core.risk_gate import evaluate_risk


def _init_git_repo(repo_path: Path) -> str:
    """Create a real Git repository with one commit and return its HEAD SHA."""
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
    (repo_path / "README.md").write_text("line 1\nline 2\n", encoding="utf-8")
    (repo_path / "app.py").write_text("def greet() -> str:\n    return 'hi'\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "Initial commit"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )
    return subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repo_path,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def test_evaluate_risk_classifies_low_and_high_risk_deterministically() -> None:
    policy_manual = RiskPolicyConfig(
        auto_merge_low_risk=False,
        protected_paths=("AGENTS.md", "pyproject.toml", ".github/", ".env"),
        max_diff_lines=400,
    )
    low_eval = evaluate_risk(
        changed_files=("src/app.py", "tests/test_app.py"),
        added_lines=40,
        deleted_lines=10,
        policy=policy_manual,
    )
    assert isinstance(low_eval, RiskEvaluation)
    assert low_eval.level == RiskLevel.LOW_RISK
    assert low_eval.requires_human_approval is True
    assert low_eval.auto_merge_allowed is False
    assert low_eval.total_diff_lines == 50
    assert low_eval.triggered_rules == ()

    policy_auto = RiskPolicyConfig(
        auto_merge_low_risk=True,
        protected_paths=("AGENTS.md", ".github/", ".env"),
        max_diff_lines=100,
    )
    auto_eval = evaluate_risk(
        changed_files=("src/app.py",),
        added_lines=60,
        deleted_lines=40,
        policy=policy_auto,
    )
    assert auto_eval.level == RiskLevel.LOW_RISK
    assert auto_eval.requires_human_approval is False
    assert auto_eval.auto_merge_allowed is True

    # Exact path, directory prefix, and basename (.env) must trigger HIGH_RISK
    for sensitive in ("AGENTS.md", ".github/workflows/ci.yml", "config/.env"):
        high_path = evaluate_risk(
            changed_files=("src/app.py", sensitive),
            added_lines=5,
            deleted_lines=2,
            policy=policy_auto,
        )
        assert high_path.level == RiskLevel.HIGH_RISK
        assert high_path.requires_human_approval is True
        assert high_path.auto_merge_allowed is False
        assert high_path.triggered_rules

    # Exceeding max_diff_lines must trigger HIGH_RISK even with auto_merge_low_risk=True
    high_diff = evaluate_risk(
        changed_files=("src/app.py",),
        added_lines=80,
        deleted_lines=21,
        policy=policy_auto,
    )
    assert high_diff.level == RiskLevel.HIGH_RISK
    assert high_diff.requires_human_approval is True
    assert high_diff.auto_merge_allowed is False
    assert high_diff.total_diff_lines == 101
    assert any("max_diff_lines" in rule for rule in high_diff.triggered_rules)


def test_inspect_diff_counts_tracked_modifications_and_untracked_files(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    manager = GitWorktreeManager(worktree_base_dir=tmp_path / "worktrees")
    wt = manager.create_worktree(repo_path=repo, task_id="diff-task")

    # Modify tracked file (replace 1 line, add 2 lines) and add untracked file (3 lines)
    (wt.worktree_path / "README.md").write_text(
        "line 1\nline 2 updated\nline 3\n",
        encoding="utf-8",
    )
    (wt.worktree_path / "new_module.py").write_text(
        "a = 1\nb = 2\nc = a + b\n",
        encoding="utf-8",
    )

    changed_files, added_lines, deleted_lines = manager.inspect_diff(wt.worktree_path)
    assert changed_files == ("README.md", "new_module.py")
    assert added_lines == 5
    assert deleted_lines == 1


def test_capture_and_restore_snapshot_reverts_read_only_violations(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    manager = GitWorktreeManager(worktree_base_dir=tmp_path / "worktrees")
    wt = manager.create_worktree(repo_path=repo, task_id="snapshot-task")

    # Simulate legitimate changes made by Builder prior to read-only audit
    (wt.worktree_path / "app.py").write_text(
        "def greet() -> str:\n    return 'hello world'\n",
        encoding="utf-8",
    )
    (wt.worktree_path / "feature.py").write_text("VALUE = 42\n", encoding="utf-8")

    snapshot = manager.capture_snapshot(wt.worktree_path)

    # Clean check: no violations when nothing changed
    assert manager.restore_snapshot(wt.worktree_path, snapshot) == ()

    # Rogue read-only agent modifies tracked, modifies untracked, deletes file, creates new file
    (wt.worktree_path / "app.py").write_text("# corrupted\n", encoding="utf-8")
    (wt.worktree_path / "feature.py").write_text("VALUE = 0\n", encoding="utf-8")
    (wt.worktree_path / "README.md").unlink()
    (wt.worktree_path / "nested" / "illegal.py").parent.mkdir(parents=True, exist_ok=True)
    (wt.worktree_path / "nested" / "illegal.py").write_text("hack = True\n", encoding="utf-8")

    violated = manager.restore_snapshot(wt.worktree_path, snapshot)
    assert violated == ("README.md", "app.py", "feature.py", "nested/illegal.py")
    assert (wt.worktree_path / "app.py").read_text(encoding="utf-8") == (
        "def greet() -> str:\n    return 'hello world'\n"
    )
    assert (wt.worktree_path / "feature.py").read_text(encoding="utf-8") == "VALUE = 42\n"
    assert (wt.worktree_path / "README.md").read_text(encoding="utf-8") == "line 1\nline 2\n"
    assert not (wt.worktree_path / "nested" / "illegal.py").exists()


def test_commit_changes_creates_commit_on_factory_branch_and_returns_none_when_clean(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    manager = GitWorktreeManager(worktree_base_dir=tmp_path / "worktrees")
    wt = manager.create_worktree(repo_path=repo, task_id="commit-task")

    assert manager.commit_changes(wt.worktree_path, "empty check") is None

    (wt.worktree_path / "feature.py").write_text("OK = True\n", encoding="utf-8")
    sha = manager.commit_changes(wt.worktree_path, "feat: add feature")
    assert sha is not None
    assert len(sha) >= 7

    # Worktree must be clean after commit and commit must live on factory/commit-task branch
    assert manager.commit_changes(wt.worktree_path, "second check") is None
    branch_head = subprocess.run(
        ["git", "rev-parse", "factory/commit-task"],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    assert branch_head == sha
    assert not (repo / "feature.py").exists()


def test_digest_matches_acceptance_for_links_without_reading_targets(tmp_path: Path) -> None:
    from compass_factory.core.acceptance_gate import candidate_digest

    repo = tmp_path / "repo"
    _init_git_repo(repo)
    manager = GitWorktreeManager(tmp_path / "trees")
    outside = tmp_path / "outside"
    outside.write_bytes(b"external")
    link = repo / "linked"
    link.symlink_to(outside)
    (repo / "skills").symlink_to("../")
    before = manager.capture_snapshot(repo)
    assert manager.candidate_digest(repo) == candidate_digest(before)
    outside.write_bytes(b"changed")
    assert before == manager.capture_snapshot(repo)
    link.unlink()
    link.write_text(str(outside))
    assert manager.candidate_digest(repo) != candidate_digest(before)
    assert manager.restore_snapshot(repo, before) == ("linked",)
    assert link.is_symlink() and link.readlink() == outside
    assert outside.read_bytes() == b"changed"
