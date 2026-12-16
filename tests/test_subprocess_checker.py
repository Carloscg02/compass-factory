"""TDD tests for DeterministicCheckerPort and SubprocessChecker."""

from __future__ import annotations

import sys
from pathlib import Path

from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.core.models import (
    CommandCheckResult,
    StageCheckReport,
    VerificationCommands,
)
from compass_factory.ports.deterministic_checker import DeterministicCheckerPort


def test_subprocess_checker_resolves_aliases_skips_na_and_runs_in_workspace(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "worktree"
    workspace.mkdir()
    checker: DeterministicCheckerPort = SubprocessChecker()

    cmd_cfg = VerificationCommands(
        test_cmd=f'"{sys.executable}" -c "import pathlib; print(pathlib.Path.cwd())"',
        lint_cmd="echo lint-ok",
        e2e_cmd="N/A",
    )

    report = checker.run_commands(
        workspace_dir=workspace,
        commands=("test_cmd", "lint_cmd", "e2e_cmd", "echo literal-ok"),
        command_config=cmd_cfg,
        timeout_sec=10,
    )

    assert isinstance(report, StageCheckReport)
    assert report.passed is True
    assert report.failure_summary is None
    assert len(report.results) == 3
    assert all(isinstance(item, CommandCheckResult) and item.passed for item in report.results)
    assert Path(report.results[0].stdout.strip()).resolve() == workspace.resolve()
    assert "lint-ok" in report.results[1].stdout
    assert "literal-ok" in report.results[2].stdout


def test_subprocess_checker_captures_failure_summary_on_nonzero_exit_and_timeout(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "worktree"
    workspace.mkdir()
    checker = SubprocessChecker()

    cmd_cfg = VerificationCommands(
        test_cmd=(
            f'"{sys.executable}" -c '
            '"import sys; sys.stderr.write(\'assertion boom\\n\'); sys.exit(1)"'
        ),
        lint_cmd="echo lint-still-runs",
        e2e_cmd="N/A",
    )

    fail_report = checker.run_commands(
        workspace_dir=workspace,
        commands=("test_cmd", "lint_cmd"),
        command_config=cmd_cfg,
        timeout_sec=10,
    )

    assert fail_report.passed is False
    assert fail_report.failure_summary is not None
    assert "assertion boom" in fail_report.failure_summary
    assert fail_report.results[0].passed is False
    assert fail_report.results[0].exit_code == 1
    assert fail_report.results[1].passed is True

    timeout_report = checker.run_commands(
        workspace_dir=workspace,
        commands=(f'"{sys.executable}" -c "import time; time.sleep(5)"',),
        command_config=VerificationCommands(),
        timeout_sec=1,
    )
    assert timeout_report.passed is False
    assert timeout_report.failure_summary is not None
    assert "timed out" in timeout_report.failure_summary.lower()
    assert timeout_report.results[0].passed is False


def test_subprocess_checker_expands_extra_checks_in_order_and_skips_na(tmp_path: Path) -> None:
    workspace = tmp_path / "worktree"
    workspace.mkdir()
    checker = SubprocessChecker()

    cmd_cfg = VerificationCommands(
        test_cmd=f'"{sys.executable}" -c "print(\'unit-ok\')"',
        extra_checks=(
            f'"{sys.executable}" -c "print(\'extra-1\')"',
            "N/A",
            "",
            f'"{sys.executable}" -c "print(\'extra-2\')"',
        ),
    )

    report = checker.run_commands(
        workspace_dir=workspace,
        commands=("test_cmd", "extra_checks"),
        command_config=cmd_cfg,
        timeout_sec=10,
    )

    assert report.passed is True
    assert len(report.results) == 3
    assert "unit-ok" in report.results[0].stdout
    assert "extra-1" in report.results[1].stdout
    assert "extra-2" in report.results[2].stdout

    empty_extra_report = checker.run_commands(
        workspace_dir=workspace,
        commands=("test_cmd", "extra_checks"),
        command_config=VerificationCommands(test_cmd=cmd_cfg.test_cmd),
        timeout_sec=10,
    )
    assert empty_extra_report.passed is True
    assert len(empty_extra_report.results) == 1


def test_subprocess_checker_skips_e2e_cmd_fail_fast_when_prior_check_fails(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "worktree"
    workspace.mkdir()
    e2e_marker = workspace / "e2e_ran.txt"
    checker = SubprocessChecker()

    failing_cmds = VerificationCommands(
        test_cmd=f'"{sys.executable}" -c "import sys; sys.exit(1)"',
        lint_cmd="echo lint-ok",
        extra_checks=("echo extra-ok",),
        e2e_cmd=(
            f'"{sys.executable}" -c '
            f'"from pathlib import Path; Path(\'{e2e_marker.as_posix()}\').write_text(\'ran\')"'
        ),
    )

    fail_report = checker.run_commands(
        workspace_dir=workspace,
        commands=("test_cmd", "lint_cmd", "extra_checks", "e2e_cmd"),
        command_config=failing_cmds,
        timeout_sec=10,
    )
    assert fail_report.passed is False
    assert [r.command for r in fail_report.results] == [
        failing_cmds.test_cmd,
        "echo lint-ok",
        "echo extra-ok",
    ]
    assert not e2e_marker.exists()

    passing_cmds = VerificationCommands(
        test_cmd="echo test-ok",
        lint_cmd="echo lint-ok",
        extra_checks=("echo extra-ok",),
        e2e_cmd=failing_cmds.e2e_cmd,
    )
    pass_report = checker.run_commands(
        workspace_dir=workspace,
        commands=("test_cmd", "lint_cmd", "extra_checks", "e2e_cmd"),
        command_config=passing_cmds,
        timeout_sec=10,
    )
    assert pass_report.passed is True
    assert len(pass_report.results) == 4
    assert e2e_marker.read_text(encoding="utf-8") == "ran"
