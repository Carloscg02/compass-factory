"""TDD tests for Base-Red classification, test diff contrast, and Git isolation."""

from __future__ import annotations

import shlex
import subprocess
import sys
from pathlib import Path

from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.core.base_red import (
    build_base_red_test_command,
    classify_base_red_result,
    format_auditor_test_diff_context,
    select_candidate_test_files,
)
from compass_factory.core.models import (
    BaseRedReceipt,
    BaseRedStatus,
    CommandCheckResult,
    FileDiffDetail,
)


def test_select_candidate_test_files_excludes_deleted_and_non_tests() -> None:
    details = (
        FileDiffDetail(path="src/app.py", status="M", added_lines=5, deleted_lines=1),
        FileDiffDetail(path="tests/test_new.py", status="??", added_lines=20, deleted_lines=0),
        FileDiffDetail(path="tests/test_existing.py", status="M", added_lines=8, deleted_lines=0),
        FileDiffDetail(path="tests/test_removed.py", status="D", added_lines=0, deleted_lines=15),
        FileDiffDetail(path="docs/notes.md", status="A", added_lines=4, deleted_lines=0),
    )
    selected = select_candidate_test_files(details)
    assert selected == ("tests/test_existing.py", "tests/test_new.py")


def test_build_base_red_test_command_targets_only_candidate_tests() -> None:
    cmd = build_base_red_test_command(
        "pytest -q",
        (
            "tests/test_alpha.py",
            "tests/alpha_test.py",
            "tests/conftest.py",
            "web/tests/fixtures/seed_receipts.py",
            "tests/helpers/utils.py",
            "web/tests/unit/foo.test.tsx",
        ),
    )
    assert cmd == "pytest -q tests/test_alpha.py tests/alpha_test.py"

    assert (
        build_base_red_test_command(
            "pytest -q",
            ("tests/conftest.py", "web/tests/fixtures/seed_receipts.py"),
        )
        is None
    )
    assert build_base_red_test_command("N/A", ("tests/test_alpha.py",)) is None

    custom = build_base_red_test_command(
        "python3 -c 'import test_app; test_app.test_ok()'",
        ("test_app.py",),
    )
    assert custom == "python3 -c 'import test_app; test_app.test_ok()'"


def test_classify_base_red_result_covers_all_statuses() -> None:
    # 1. Reproducible regression: AssertionError on base_ref, pass on candidate -> fail_then_pass
    fail_on_base = CommandCheckResult(
        command="pytest -q tests/test_bug.py",
        exit_code=1,
        stdout="FAILED tests/test_bug.py::test_fix - AssertionError: 1 != 2",
        stderr="",
        duration_sec=0.35,
        passed=False,
    )
    r_ftp = classify_base_red_result(
        base_ref="main",
        test_files=("tests/test_bug.py",),
        command=fail_on_base.command,
        base_result=fail_on_base,
        candidate_passed=True,
    )
    assert r_ftp.status is BaseRedStatus.FAIL_THEN_PASS
    assert r_ftp.mode == "shadow"
    assert r_ftp.base_exit_code == 1
    assert r_ftp.candidate_passed is True

    # 2. Pure refactor: passes on base_ref and passes on candidate -> pass_then_pass
    pass_on_base = CommandCheckResult(
        command="pytest -q tests/test_refactor.py",
        exit_code=0,
        stdout="2 passed",
        stderr="",
        duration_sec=0.2,
        passed=True,
    )
    r_ptp = classify_base_red_result(
        base_ref="main",
        test_files=("tests/test_refactor.py",),
        command=pass_on_base.command,
        base_result=pass_on_base,
        candidate_passed=True,
    )
    assert r_ptp.status is BaseRedStatus.PASS_THEN_PASS

    # 3. Timeout -> inconclusive
    timeout_res = CommandCheckResult(
        command="pytest -q tests/test_slow.py",
        exit_code=124,
        stdout="",
        stderr="Command timed out after 30s",
        duration_sec=30.0,
        passed=False,
    )
    r_timeout = classify_base_red_result(
        base_ref="main",
        test_files=("tests/test_slow.py",),
        command=timeout_res.command,
        base_result=timeout_res,
        candidate_passed=True,
    )
    assert r_timeout.status is BaseRedStatus.INCONCLUSIVE
    assert "timed out" in r_timeout.reason.lower()

    # 4. Missing dependency / collection error -> inconclusive
    dep_err = CommandCheckResult(
        command="pytest -q tests/test_dep.py",
        exit_code=2,
        stdout="",
        stderr="ModuleNotFoundError: No module named 'missing_dep'",
        duration_sec=0.1,
        passed=False,
    )
    r_dep = classify_base_red_result(
        base_ref="main",
        test_files=("tests/test_dep.py",),
        command=dep_err.command,
        base_result=dep_err,
        candidate_passed=True,
    )
    assert r_dep.status is BaseRedStatus.INCONCLUSIVE

    # 5. Setup error -> inconclusive
    r_setup = classify_base_red_result(
        base_ref="main",
        test_files=("tests/test_dep.py",),
        command="pytest -q tests/test_dep.py",
        base_result=None,
        candidate_passed=True,
        setup_error="git worktree add failed",
    )
    assert r_setup.status is BaseRedStatus.INCONCLUSIVE
    assert "git worktree add failed" in (r_setup.error_excerpt or "")


def test_classify_base_red_result_does_not_misread_test_output_as_timeout() -> None:
    # A test name or assertion that merely mentions timeout words is a real failure.
    for output in (
        "FAILED tests/test_timeout.py::test_request_timed_out - AssertionError",
        "AssertionError: expected timeout expired message",
    ):
        fail_on_base = CommandCheckResult(
            command="pytest -q tests/test_timeout.py",
            exit_code=1,
            stdout=output,
            stderr="",
            duration_sec=0.5,
            passed=False,
        )
        receipt = classify_base_red_result(
            base_ref="main",
            test_files=("tests/test_timeout.py",),
            command=fail_on_base.command,
            base_result=fail_on_base,
            candidate_passed=True,
        )
        assert receipt.status is BaseRedStatus.FAIL_THEN_PASS
        assert receipt.reason == "Candidate tests failed on base_ref and passed on candidate."

    # A passing test whose output quotes timeout words is still pass_then_pass.
    pass_on_base = CommandCheckResult(
        command="pytest -q tests/test_timeout.py",
        exit_code=0,
        stdout="1 passed: test_timeout_expired_is_handled",
        stderr="",
        duration_sec=0.3,
        passed=True,
    )
    pass_receipt = classify_base_red_result(
        base_ref="main",
        test_files=("tests/test_timeout.py",),
        command=pass_on_base.command,
        base_result=pass_on_base,
        candidate_passed=True,
    )
    assert pass_receipt.status is BaseRedStatus.PASS_THEN_PASS


def test_classify_base_red_result_prefers_dependency_error_over_timeout_words() -> None:
    result = CommandCheckResult(
        command="pytest -q tests/test_missing_dep.py",
        exit_code=1,
        stdout=(
            "request timed out in previous logs\n"
            "ModuleNotFoundError: No module named 'missing_dep'"
        ),
        stderr="",
        duration_sec=0.4,
        passed=False,
    )
    receipt = classify_base_red_result(
        base_ref="main",
        test_files=("tests/test_missing_dep.py",),
        command=result.command,
        base_result=result,
        candidate_passed=True,
        timed_out=False,
    )
    assert receipt.status is BaseRedStatus.INCONCLUSIVE
    assert "environment, dependency" in receipt.reason
    assert "timed out" not in receipt.reason.lower()
    assert receipt.base_exit_code == 1


def test_classify_base_red_result_preserves_real_timeout_signals() -> None:
    timeout_cases = (
        (True, 0, "ok", True),
        (False, 124, "Command timed out after 30s", False),
        (False, -9, "killed", False),
        (False, 137, "killed", False),
        (False, -1, "Command timed out after 60s", False),
        (False, -1, "timeout expired", False),
    )
    for timed_out, exit_code, text, passed in timeout_cases:
        result = CommandCheckResult(
            command="pytest -q tests/test_slow.py",
            exit_code=exit_code,
            stdout=text,
            stderr="",
            duration_sec=10.0,
            passed=passed,
        )
        receipt = classify_base_red_result(
            base_ref="main",
            test_files=("tests/test_slow.py",),
            command=result.command,
            base_result=result,
            candidate_passed=True,
            timed_out=timed_out,
        )
        assert receipt.status is BaseRedStatus.INCONCLUSIVE
        assert receipt.reason == "Base-Red execution timed out."


def test_format_auditor_test_diff_context_bounds_output_and_guides_contrast() -> None:
    diff_text = "diff --git a/tests/test_x.py b/tests/test_x.py\n+assert compute(2) == 4\n"
    receipt = BaseRedReceipt(
        mode="shadow",
        status=BaseRedStatus.FAIL_THEN_PASS,
        base_ref="main",
        test_files=("tests/test_x.py",),
        command="pytest -q tests/test_x.py",
        base_exit_code=1,
        candidate_passed=True,
        duration_sec=0.3,
        reason="Candidate tests failed on base_ref and passed on candidate.",
    )
    rendered = format_auditor_test_diff_context(
        diff_text,
        test_files=("tests/test_x.py",),
        base_red=receipt,
        max_chars=500,
    )
    assert "Candidate Test Diff" in rendered
    assert "tests/test_x.py" in rendered
    assert "+assert compute(2) == 4" in rendered
    assert "fail_then_pass" in rendered
    assert "tautolog" in rendered.lower()

    # Large diff gets bounded deterministically
    huge_diff = "diff --git a/tests/test_big.py b/tests/test_big.py\n" + ("+assert True\n" * 500)
    bounded = format_auditor_test_diff_context(
        huge_diff,
        test_files=("tests/test_big.py",),
        max_chars=200,
    )
    assert "truncated" in bounded.lower()
    assert len(bounded) < len(huge_diff)


def _init_git_repo(repo_path: Path) -> str:
    repo_path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.name", "Test"],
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
    (repo_path / "app.py").write_text(
        "def double(x: int) -> int:\n    return x\n", encoding="utf-8"
    )
    (repo_path / "tests").mkdir()
    (repo_path / "tests" / "test_app.py").write_text(
        "from app import double\n\ndef test_zero() -> None:\n    assert double(0) == 0\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "base"], cwd=repo_path, check=True, capture_output=True)
    sha = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo_path, check=True, capture_output=True, text=True
    ).stdout.strip()
    return sha


def test_git_worktree_capture_test_diff_and_isolated_base_red_checkout(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    base_sha = _init_git_repo(repo)
    manager = GitWorktreeManager(tmp_path / "worktrees")
    wt = manager.create_worktree(repo, "task-br-1", base_ref=base_sha)

    # Candidate modifies production file, modifies existing test, and adds an untracked test
    (wt.worktree_path / "app.py").write_text(
        "def double(x: int) -> int:\n    return x * 2\n", encoding="utf-8"
    )
    (wt.worktree_path / "tests" / "test_app.py").write_text(
        "from app import double\n\n"
        "def test_zero() -> None:\n    assert double(0) == 0\n\n"
        "def test_positive() -> None:\n    assert double(3) == 6\n",
        encoding="utf-8",
    )
    (wt.worktree_path / "tests" / "test_extra.py").write_text(
        "from app import double\n\ndef test_negative() -> None:\n    assert double(-2) == -4\n",
        encoding="utf-8",
    )

    test_diff = manager.capture_test_diff(wt.worktree_path, base_ref=base_sha, max_bytes=32_768)
    assert "tests/test_app.py" in test_diff
    assert "tests/test_extra.py" in test_diff
    assert "assert double(3) == 6" in test_diff
    assert "assert double(-2) == -4" in test_diff
    assert "app.py" not in test_diff.replace("test_app.py", "")

    digest_before = manager.candidate_digest(wt.worktree_path)
    checkout_path = manager.prepare_base_red_checkout(
        wt.worktree_path,
        base_ref=base_sha,
        test_files=("tests/test_app.py", "tests/test_extra.py"),
    )
    try:
        assert checkout_path.is_dir()
        assert checkout_path != wt.worktree_path
        # Production code in isolated checkout is still at base_ref (buggy `return x`)
        assert "return x\n" in (checkout_path / "app.py").read_text(encoding="utf-8")
        # Candidate test files are overlaid into isolated checkout
        test_app_txt = (checkout_path / "tests" / "test_app.py").read_text(encoding="utf-8")
        test_extra_txt = (checkout_path / "tests" / "test_extra.py").read_text(encoding="utf-8")
        assert "test_positive" in test_app_txt
        assert "test_negative" in test_extra_txt
    finally:
        manager.cleanup_base_red_checkout(wt.worktree_path, checkout_path)

    assert not checkout_path.exists()
    # Candidate worktree untouched with zero residual artifacts
    assert manager.candidate_digest(wt.worktree_path) == digest_before


def test_orchestrator_runs_base_red_shadow_for_regression_refactor_and_inconclusive(
    tmp_path: Path,
) -> None:
    from dataclasses import replace

    from compass_factory.adapters.config_loader import load_factory_config
    from compass_factory.adapters.sqlite_store import SqliteTaskStore
    from compass_factory.adapters.subprocess_checker import SubprocessChecker
    from compass_factory.adapters.workflow_loader import FileWorkflowLoader
    from compass_factory.core.models import (
        RiskPolicyConfig,
        RoleRoutingConfig,
        RunRequest,
        RunResult,
        RunStatus,
        TaskStatus,
        VerificationCommands,
    )
    from compass_factory.core.orchestrator import SddPipelineOrchestrator
    from compass_factory.core.registry import RunnerRegistry
    from compass_factory.core.verification import deserialize_verification_evidence

    def _run_case(case_name: str, builder_action) -> tuple[TaskStatus, BaseRedReceipt | None, bool]:
        case_dir = tmp_path / case_name
        repo = case_dir / "repo"
        _init_git_repo(repo)
        wt_dir = case_dir / "worktrees"
        wt_dir.mkdir(parents=True, exist_ok=True)
        base_cfg = load_factory_config(repo_path=repo)
        wf = FileWorkflowLoader().load("odd-no-rdd", repo_path=repo)
        stages = tuple(
            replace(s, commands=("test_cmd",)) if s.id == "verify" else s for s in wf.stages
        )
        cfg = replace(
            base_cfg,
            db_path=case_dir / "factory.db",
            worktree_base_dir=wt_dir,
            workflow="odd-no-rdd",
            stages=stages,
            commands=VerificationCommands(
                worktree_setup_cmd="N/A",
                test_cmd=f"{shlex.quote(sys.executable)} -m pytest -q",
                lint_cmd="N/A",
                e2e_cmd="N/A",
            ),
            roles={
                "spec_writer": RoleRoutingConfig(runner="stub", model="m1"),
                "builder": RoleRoutingConfig(runner="stub", model="m1"),
                "auditor": RoleRoutingConfig(runner="stub", model="m1"),
            },
            risk_policy=RiskPolicyConfig(auto_merge_low_risk=True),
            git_sync=replace(
                base_cfg.git_sync, fetch_before_worktree=False, merge_before_push=False
            ),
        )
        store = SqliteTaskStore(cfg.db_path)
        store.initialize()

        class _StubRunner:
            name = "stub"

            def run(self, request: RunRequest) -> RunResult:
                if "Stage: explore\n" in request.prompt:
                    return RunResult(
                        status=RunStatus.SUCCESS,
                        exit_code=0,
                        output=(
                            "SPEC_DECISION: PROCEED\n"
                            "## Allowed edit surfaces\n- app.py\n- tests/"
                        ),
                    )
                builder_action(request.workspace_dir)
                return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Done.")

        reg = RunnerRegistry()
        reg.register("stub", _StubRunner())
        wt_mgr = GitWorktreeManager(wt_dir)
        orch = SddPipelineOrchestrator(
            store=store,
            worktree_manager=wt_mgr,
            runner_registry=reg,
            checker=SubprocessChecker(),
            workflow_loader=FileWorkflowLoader(),
        )
        task = orch.enqueue_task(repo, f"Case {case_name}", cfg, workflow_name="odd-no-rdd")
        result = orch.run_task(task.task_id, repo, cfg)
        fresh = store.get_task(task.task_id) or result
        ev = deserialize_verification_evidence(fresh.verification_evidence_json)
        assert ev is not None
        # No residual .basered-* directories left behind
        leftovers = list(wt_dir.glob(".basered-*"))
        assert leftovers == []
        return result.status, ev.base_red, ev.all_checks_passed

    # 1. Reproducible regression: fail_then_pass
    def _regression_fix(ws: Path) -> None:
        (ws / "app.py").write_text(
            "def double(x: int) -> int:\n    return x * 2\n", encoding="utf-8"
        )
        (ws / "tests" / "test_app.py").write_text(
            "from app import double\n\n"
            "def test_zero() -> None:\n    assert double(0) == 0\n\n"
            "def test_positive() -> None:\n    assert double(3) == 6\n",
            encoding="utf-8",
        )

    st1, br1, ok1 = _run_case("regression", _regression_fix)
    assert st1 is TaskStatus.COMPLETED
    assert ok1 is True
    assert br1 is not None
    assert br1.status is BaseRedStatus.FAIL_THEN_PASS
    assert br1.mode == "shadow"
    assert br1.base_exit_code == 1
    assert "tests/test_app.py" in br1.test_files

    # 2. Pure refactor: pass_then_pass
    def _pure_refactor(ws: Path) -> None:
        (ws / "app.py").write_text(
            "def double(x: int) -> int:\n    value = x\n    return value\n", encoding="utf-8"
        )
        (ws / "tests" / "test_app.py").write_text(
            "from app import double\n\n"
            "def test_zero() -> None:\n    assert double(0) == 0\n\n"
            "def test_zero_again() -> None:\n    assert double(0) == 0\n",
            encoding="utf-8",
        )

    st2, br2, ok2 = _run_case("refactor", _pure_refactor)
    assert st2 is TaskStatus.COMPLETED
    assert ok2 is True
    assert br2 is not None
    assert br2.status is BaseRedStatus.PASS_THEN_PASS

    # 3. Missing module on base_ref: inconclusive without affecting all_checks_passed
    def _new_module(ws: Path) -> None:
        (ws / "helper_mod.py").write_text(
            "def triple(x: int) -> int:\n    return x * 3\n", encoding="utf-8"
        )
        (ws / "tests" / "test_helper.py").write_text(
            "from helper_mod import triple\n\n"
            "def test_triple() -> None:\n    assert triple(2) == 6\n",
            encoding="utf-8",
        )

    st3, br3, ok3 = _run_case("inconclusive", _new_module)
    assert st3 is TaskStatus.COMPLETED
    assert ok3 is True
    assert br3 is not None
    assert br3.status is BaseRedStatus.INCONCLUSIVE

