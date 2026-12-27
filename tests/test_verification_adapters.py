"""Adapter TDD integration tests for workflows e2e_cmd, Git diff details, and SQLite migration."""

from __future__ import annotations

import sqlite3
import subprocess
import sys
from pathlib import Path

from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.adapters.workflow_loader import FileWorkflowLoader
from compass_factory.core.models import RiskLevel, VerificationCommands
from compass_factory.core.verification import (
    analyze_test_tampering,
    build_verification_evidence,
    deserialize_verification_evidence,
    serialize_verification_evidence,
)


def _init_git_repo(repo_path: Path) -> None:
    repo_path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.name", "Test User"], cwd=repo_path, check=True, capture_output=True
    )
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )
    (repo_path / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    (repo_path / "tests").mkdir()
    (repo_path / "tests" / "test_app.py").write_text(
        "def test_ok() -> None:\n    assert True\n",
        encoding="utf-8",
    )
    (repo_path / "tests" / "test_legacy.py").write_text(
        "def test_legacy() -> None:\n    assert 1 == 1\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "init"], cwd=repo_path, check=True, capture_output=True
    )


def test_builtin_workflows_include_e2e_cmd_and_checker_handles_na_and_active(
    tmp_path: Path,
) -> None:
    loader = FileWorkflowLoader()
    sdd = {s.id: s for s in loader.load("sdd").stages}
    odd = {s.id: s for s in loader.load("odd").stages}
    compass_odd = {s.id: s for s in loader.load("compass-odd").stages}
    odd_no_rdd = {s.id: s for s in loader.load("odd-no-rdd").stages}

    assert sdd["check"].commands == (
        "test_cmd",
        "lint_cmd",
        "extra_checks",
        "e2e_cmd",
        "compass check",
    )
    assert odd["verify"].commands == (
        "test_cmd",
        "lint_cmd",
        "extra_checks",
        "e2e_cmd",
        "compass check",
    )
    assert odd["verify"].require_compass_brain is True
    assert compass_odd["verify"].commands == (
        "test_cmd",
        "lint_cmd",
        "extra_checks",
        "e2e_cmd",
        "compass check",
    )
    assert odd_no_rdd["verify"].commands == (
        "test_cmd",
        "lint_cmd",
        "extra_checks",
        "e2e_cmd",
        "compass check",
    )

    checker = SubprocessChecker()
    marker = tmp_path / "e2e_ran.txt"
    active_cmds = VerificationCommands(
        test_cmd=f'"{sys.executable}" -c "print(\'test\')"',
        lint_cmd="N/A",
        e2e_cmd=(
            f'"{sys.executable}" -c '
            f'"from pathlib import Path; Path(\'{marker.as_posix()}\').write_text(\'ok\')"'
        ),
    )
    report = checker.run_commands(
        tmp_path,
        tuple(c for c in odd["verify"].commands if c != "compass check"),
        active_cmds,
        timeout_sec=10,
    )
    assert report.passed is True
    assert len(report.results) == 2
    assert marker.read_text(encoding="utf-8") == "ok"

    na_cmds = VerificationCommands(
        test_cmd=f'"{sys.executable}" -c "print(\'test\')"',
        lint_cmd="N/A",
        e2e_cmd="N/A",
    )
    na_report = checker.run_commands(
        tmp_path,
        tuple(c for c in odd["verify"].commands if c != "compass check"),
        na_cmds,
        timeout_sec=10,
    )
    assert na_report.passed is True
    assert len(na_report.results) == 1


def test_git_worktree_inspect_diff_details_and_tampering_detection(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    manager = GitWorktreeManager(tmp_path / "worktrees")
    wt = manager.create_worktree(repo, task_id="t-diff-details")

    # 1) Clean TDD addition: new untracked test without skip + additive production file
    (wt.worktree_path / "feature.py").write_text("X = 1\n", encoding="utf-8")
    (wt.worktree_path / "tests" / "test_feature.py").write_text(
        "def test_feature() -> None:\n    assert 1 == 1\n",
        encoding="utf-8",
    )
    clean_details = manager.inspect_diff_details(wt.worktree_path, base_ref=wt.base_ref)
    assert analyze_test_tampering(clean_details).flagged is False

    # 2) Untracked test with skip marker
    (wt.worktree_path / "tests" / "test_feature.py").write_text(
        "import pytest\n\n"
        "@pytest.mark.skip(reason='bypass')\n"
        "def test_feature() -> None:\n"
        "    assert False\n",
        encoding="utf-8",
    )
    untracked_skip_report = analyze_test_tampering(
        manager.inspect_diff_details(wt.worktree_path, base_ref=wt.base_ref)
    )
    assert untracked_skip_report.flagged is True
    assert any("@pytest.mark.skip" in item for item in untracked_skip_report.added_skip_markers)

    # Clean up untracked skip file, then test tracked deletion & destructive edit & tracked skip
    (wt.worktree_path / "tests" / "test_feature.py").unlink()
    (wt.worktree_path / "tests" / "test_legacy.py").unlink()
    (wt.worktree_path / "tests" / "test_app.py").write_text(
        "import pytest\n\n@pytest.mark.xfail\ndef test_ok() -> None:\n    assert False\n",
        encoding="utf-8",
    )
    details = manager.inspect_diff_details(wt.worktree_path, base_ref=wt.base_ref)
    by_path = {d.path: d for d in details}
    assert by_path["tests/test_legacy.py"].status == "D"
    assert by_path["tests/test_app.py"].status == "M"
    assert by_path["tests/test_app.py"].deleted_lines > 0

    tampering = analyze_test_tampering(details)
    assert tampering.flagged is True
    assert "tests/test_legacy.py" in tampering.deleted_test_files
    assert "tests/test_app.py" in tampering.modified_test_files
    assert any("tests/test_app.py" in m for m in tampering.added_skip_markers)


def test_sqlite_store_migrates_legacy_db_and_saves_verification_evidence(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE tasks (
            task_id TEXT PRIMARY KEY,
            repo_path TEXT NOT NULL,
            title TEXT NOT NULL,
            status TEXT NOT NULL,
            current_stage TEXT NOT NULL,
            paused_from_stage TEXT,
            retry_after TEXT,
            worktree_path TEXT,
            branch_name TEXT,
            error TEXT,
            total_input_tokens INTEGER NOT NULL DEFAULT 0,
            total_output_tokens INTEGER NOT NULL DEFAULT 0,
            total_cached_tokens INTEGER NOT NULL DEFAULT 0,
            total_cost_usd REAL NOT NULL DEFAULT 0.0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        INSERT INTO tasks (
            task_id, repo_path, title, status, current_stage, created_at, updated_at
        ) VALUES (
            't-legacy', '/tmp/repo', 'Legacy Task', 'QUEUED', 'spec',
            '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00'
        );
        """
    )
    conn.commit()
    conn.close()

    store = SqliteTaskStore(db_path)
    store.initialize()
    store.initialize()  # idempotent

    legacy_task = store.get_task("t-legacy")
    assert legacy_task is not None
    assert legacy_task.verification_evidence_json is None

    evidence = build_verification_evidence(
        stage_id="check",
        risk_level=RiskLevel.LOW_RISK,
        recorded_at="2026-12-05T18:00:00+00:00",
    )
    raw_json = serialize_verification_evidence(evidence)
    updated = store.save_verification_evidence("t-legacy", raw_json)
    assert updated.verification_evidence_json == raw_json

    fetched = store.get_task("t-legacy")
    assert fetched is not None
    assert deserialize_verification_evidence(fetched.verification_evidence_json) == evidence
