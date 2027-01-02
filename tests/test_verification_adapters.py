"""Adapter TDD integration tests for workflows e2e_cmd, Git diff details, and SQLite migration."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.adapters.workflow_loader import FileWorkflowLoader
from compass_factory.core.models import RiskLevel, TamperingReport, VerificationCommands
from compass_factory.core.verification import (
    analyze_test_tampering,
    build_verification_evidence,
    deserialize_verification_evidence,
    serialize_verification_evidence,
)
from compass_factory.ports.worktree_manager import WorktreeSyncError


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
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo_path, check=True, capture_output=True)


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
            f"\"from pathlib import Path; Path('{marker.as_posix()}').write_text('ok')\""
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


def _init_controlled_git_repo(repo_path: Path) -> None:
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
    (repo_path / "src").mkdir()
    (repo_path / "web").mkdir()
    (repo_path / "tests").mkdir()
    (repo_path / "src" / "app.py").write_text(
        "def add(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8"
    )
    (repo_path / "pyproject.toml").write_text(
        '[project]\nname = "demo"\nversion = "0.1.0"\ndependencies = ["pyyaml>=6.0"]\n\n'
        "[tool.ruff.lint]\n"
        'select = ["E", "F", "I", "UP", "B"]\n'
        'extend-select = ["TID251"]\n\n'
        "[tool.ruff.lint.flake8-tidy-imports.banned-api]\n"
        '"compass_factory.adapters" = { msg = "no adapters in core" }\n',
        encoding="utf-8",
    )
    (repo_path / "web" / "package.json").write_text(
        "{\n"
        '  "name": "demo-web",\n'
        '  "version": "0.1.0",\n'
        '  "scripts": {\n'
        '    "dev": "vite",\n'
        '    "build": "tsc -b && vite build && npm run check:tokens",\n'
        '    "test": "vitest run",\n'
        '    "check:tokens": "node scripts/check-tokens.mjs"\n'
        "  },\n"
        '  "dependencies": {"react": "^19.0.0"}\n'
        "}\n",
        encoding="utf-8",
    )
    (repo_path / "tests" / "test_app.py").write_text(
        "from src.app import add\n\n\n"
        "def test_add() -> None:\n"
        "    result = add(1, 2)\n"
        "    assert result == 3\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo_path, check=True, capture_output=True)


def test_git_worktree_inspect_diff_details_captures_clean_base_and_candidate_content(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "controlled"
    _init_controlled_git_repo(repo)
    manager = GitWorktreeManager(tmp_path / "worktrees")
    wt = manager.create_worktree(repo, task_id="t-controls")
    root = wt.worktree_path

    # Clean dependency updates and legitimate test refactor with deleted_lines > 0.
    (root / "pyproject.toml").write_text(
        '[project]\nname = "demo"\nversion = "0.2.0"\n'
        'dependencies = ["pyyaml>=6.0", "rich>=13.0"]\n\n'
        "[tool.ruff.lint]\n"
        'select = ["E", "F", "I", "UP", "B"]\n'
        'extend-select = ["TID251"]\n\n'
        "[tool.ruff.lint.flake8-tidy-imports.banned-api]\n"
        '"compass_factory.adapters" = { msg = "no adapters in core" }\n',
        encoding="utf-8",
    )
    (root / "web" / "package.json").write_text(
        "{\n"
        '  "name": "demo-web",\n'
        '  "version": "0.2.0",\n'
        '  "scripts": {\n'
        '    "dev": "vite --host 127.0.0.1",\n'
        '    "build": "tsc -b && vite build && npm run check:tokens",\n'
        '    "test": "vitest run",\n'
        '    "check:tokens": "node scripts/check-tokens.mjs"\n'
        "  },\n"
        '  "dependencies": {"react": "^19.1.0"}\n'
        "}\n",
        encoding="utf-8",
    )
    (root / "tests" / "test_app.py").write_text(
        "from src.app import add as add_values\n\n\n"
        "def test_add() -> None:\n"
        "    value = add_values(1, 2)\n"
        "    assert value == 3\n"
        "    assert add_values(0, 0) == 0\n",
        encoding="utf-8",
    )

    details = manager.inspect_diff_details(root, base_ref=wt.base_ref)
    by_path = {detail.path: detail for detail in details}
    assert by_path["pyproject.toml"].base_content is not None
    assert by_path["pyproject.toml"].candidate_content is not None
    assert "rich>=13.0" in by_path["pyproject.toml"].candidate_content
    assert by_path["pyproject.toml"].content_truncated is False
    assert by_path["web/package.json"].base_content is not None
    assert by_path["web/package.json"].candidate_content is not None
    assert by_path["tests/test_app.py"].deleted_lines > 0
    assert by_path["tests/test_app.py"].added_content_lines
    assert by_path["tests/test_app.py"].deleted_content_lines
    assert by_path["tests/test_app.py"].base_content is not None
    assert by_path["tests/test_app.py"].candidate_content is not None
    assert analyze_test_tampering(details).flagged is False

    # Weak control removal is flagged.
    (root / "pyproject.toml").write_text(
        (repo / "pyproject.toml")
        .read_text(encoding="utf-8")
        .replace('extend-select = ["TID251"]', "extend-select = []"),
        encoding="utf-8",
    )
    details = manager.inspect_diff_details(root, base_ref=wt.base_ref)
    report = analyze_test_tampering(details)
    assert report.flagged is True
    assert "pyproject.toml" in report.modified_check_configs
    assert any("TID251" in reason for reason in report.reasons)
    (root / "pyproject.toml").write_text(
        (repo / "pyproject.toml").read_text(encoding="utf-8"), encoding="utf-8"
    )

    # Weakening check:tokens is flagged.
    (root / "web" / "package.json").write_text(
        (repo / "web" / "package.json")
        .read_text(encoding="utf-8")
        .replace(
            '"check:tokens": "node scripts/check-tokens.mjs"',
            '"check:tokens": "true"',
        ),
        encoding="utf-8",
    )
    report = analyze_test_tampering(manager.inspect_diff_details(root, base_ref=wt.base_ref))
    assert report.flagged is True
    assert "web/package.json" in report.modified_check_configs
    (root / "web" / "package.json").write_text(
        (repo / "web" / "package.json").read_text(encoding="utf-8"), encoding="utf-8"
    )

    # Removing an assert from a pre-existing test is flagged.
    (root / "tests" / "test_app.py").write_text(
        "from src.app import add\n\n\ndef test_add() -> None:\n    result = add(1, 2)\n",
        encoding="utf-8",
    )
    report = analyze_test_tampering(manager.inspect_diff_details(root, base_ref=wt.base_ref))
    assert report.flagged is True
    assert "tests/test_app.py" in report.modified_test_files
    (root / "tests" / "test_app.py").write_text(
        (repo / "tests" / "test_app.py").read_text(encoding="utf-8"), encoding="utf-8"
    )

    # Adding a suppression to tracked production code and new untracked files is flagged.
    (root / "src" / "app.py").write_text(
        "def add(a: int, b: int) -> int:\n    return a + b  # noqa: TID251\n",
        encoding="utf-8",
    )
    report = analyze_test_tampering(manager.inspect_diff_details(root, base_ref=wt.base_ref))
    assert report.flagged is True
    assert any(item.startswith("src/app.py:") for item in report.added_suppressions)
    (root / "src" / "app.py").write_text(
        (repo / "src" / "app.py").read_text(encoding="utf-8"), encoding="utf-8"
    )

    (root / "src" / "new.ts").write_text("export const value = 1; // tokens-ok\n", encoding="utf-8")
    details = manager.inspect_diff_details(root, base_ref=wt.base_ref)
    new_detail = next(detail for detail in details if detail.path == "src/new.ts")
    assert new_detail.status == "??"
    assert new_detail.base_content is None
    assert new_detail.candidate_content == "export const value = 1; // tokens-ok\n"
    assert new_detail.added_content_lines == ("export const value = 1; // tokens-ok",)
    report = analyze_test_tampering(details)
    assert report.flagged is True
    assert any(item.startswith("src/new.ts:") for item in report.added_suppressions)


def test_git_worktree_inspect_diff_details_rejects_symlinks_binary_invalid_and_large(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "controlled"
    _init_controlled_git_repo(repo)
    manager = GitWorktreeManager(tmp_path / "worktrees")
    wt = manager.create_worktree(repo, task_id="t-limits")
    root = wt.worktree_path
    (root / "src" / "link.py").symlink_to(root / "pyproject.toml")
    (root / "src" / "binary.py").write_bytes(b"X = 1\x00\n")
    (root / "src" / "invalid.py").write_bytes(b"\xff\xfe\x00invalid")
    (root / "src" / "big.py").write_bytes(b"a" * 512_001)
    (root / "src" / "app.py").write_bytes(b"\xff")
    (root / "pyproject.toml").write_bytes(b"a" * 512_001)

    details = manager.inspect_diff_details(root, base_ref=wt.base_ref)
    by_path = {detail.path: detail for detail in details}
    for path in (
        "src/link.py",
        "src/binary.py",
        "src/invalid.py",
        "src/big.py",
        "src/app.py",
        "pyproject.toml",
    ):
        assert by_path[path].content_truncated is True, path
        assert by_path[path].candidate_content is None, path
        assert by_path[path].added_content_lines == (), path
    report = analyze_test_tampering(details)
    assert report.flagged is True

    with pytest.raises(WorktreeSyncError):
        manager.inspect_diff_details(root, base_ref="--output=/tmp/evil")
    with pytest.raises(WorktreeSyncError):
        manager.inspect_diff_details(root, base_ref="HEAD..main")
    with pytest.raises(WorktreeSyncError):
        manager.inspect_diff_details(root, base_ref="src")
    with pytest.raises(WorktreeSyncError):
        manager.inspect_diff_details(root, base_ref="\x00")
    with pytest.raises(WorktreeSyncError):
        manager.inspect_diff_details(root, base_ref="does-not-exist")


def test_git_worktree_inspect_diff_details_preserves_posix_special_names(tmp_path: Path) -> None:
    repo = tmp_path / "special"
    _init_controlled_git_repo(repo)
    special_rel = "src/weird\\name.py"
    (repo / "src" / "weird\\name.py").write_text("value = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "special"], cwd=repo, check=True, capture_output=True)
    manager = GitWorktreeManager(tmp_path / "worktrees")
    wt = manager.create_worktree(repo, task_id="t-special")
    (wt.worktree_path / "src" / "weird\\name.py").write_text("value = 2\n", encoding="utf-8")

    details = manager.inspect_diff_details(wt.worktree_path, base_ref=wt.base_ref)
    by_path = {detail.path: detail for detail in details}
    assert special_rel in by_path
    assert by_path[special_rel].candidate_content == "value = 2\n"
    assert by_path[special_rel].base_content == "value = 1\n"
    assert by_path[special_rel].content_truncated is False


def test_git_worktree_special_literal_paths_match_between_inspections(tmp_path: Path) -> None:
    repo = tmp_path / "special-files"
    _init_controlled_git_repo(repo)
    special_names = (
        "src/[id].tsx",
        "src/ leading.py",
        "src/with\r.py",
        "src/back\\slash.py",
    )
    for name in special_names:
        (repo / name).write_text("value = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "special"], cwd=repo, check=True, capture_output=True)
    manager = GitWorktreeManager(tmp_path / "worktrees")
    wt = manager.create_worktree(repo, task_id="t-special-literal")
    for name in special_names:
        (wt.worktree_path / name).write_text("value = 2\n", encoding="utf-8")

    both_paths = manager.inspect_diff(wt.worktree_path, base_ref=wt.base_ref)[0]
    details = manager.inspect_diff_details(wt.worktree_path, base_ref=wt.base_ref)
    detail_paths = tuple(detail.path for detail in details)
    for name in special_names:
        assert name in both_paths, repr(name)
        assert name in detail_paths, repr(name)
        detail = next(item for item in details if item.path == name)
        assert detail.base_content == "value = 1\n", repr(name)
        assert detail.candidate_content == "value = 2\n", repr(name)
        assert detail.content_truncated is False, repr(name)


def test_sqlite_store_persists_special_and_non_utf8_paths_in_receipt(tmp_path: Path) -> None:
    store = SqliteTaskStore(tmp_path / "special.db")
    store.initialize()
    store.create_task("t-special", "/tmp/repo", "Special paths")
    weird_paths = (
        "src/with\r.py",
        "src/ leading.py",
        "src/back\\slash.py",
        os.fsdecode(b"src/non\xffutf8.py"),
    )
    added = tuple(f"{path}:# noqa: tid251" for path in weird_paths)
    tampering = TamperingReport(
        flagged=True,
        added_suppressions=added,
        reasons=tuple(
            f"added inline suppression '# noqa: tid251' in {path}" for path in weird_paths
        ),
    )
    evidence = build_verification_evidence(
        stage_id="verify",
        tampering=tampering,
        recorded_at="2027-01-02T10:00:00+00:00",
    )
    raw = serialize_verification_evidence(evidence)
    store.save_verification_evidence("t-special", raw)
    fetched = store.get_task("t-special")
    assert fetched is not None
    restored = deserialize_verification_evidence(fetched.verification_evidence_json)
    assert restored == evidence
    assert restored is not None
    assert restored.tampering.added_suppressions == added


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
