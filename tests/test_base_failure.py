"""Spec 66: a failure that the base already had does not pay for another build. No inference."""

from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from test_absent_evidence import ready
from test_audit_tolerance import OddLab
from test_review_breaker import Lab

from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.core.base_failure import (
    PREEXISTING_PREFIX,
    FailureOrigin,
    contrast_command,
    contrast_with_base,
)
from compass_factory.core.models import CommandCheckResult, StageKind, TaskStatus
from compass_factory.core.verification import (
    CheckOutcome,
    check_outcome,
    deserialize_verification_evidence,
)

FLOWS = pytest.mark.parametrize("flow", [Lab, OddLab], ids=["sdd", "odd"])
ROOT, BASE = Path("/w/task"), Path("/w/base/checkout")


def result(*lines: str, command="pytest -q", code=1, tally=True) -> CommandCheckResult:
    """What a command printed. Pytest ends by counting its failures."""
    failed, errors = (sum(x.startswith(f"{word} ") for x in lines) for word in ("FAILED", "ERROR"))
    if tally and failed + errors:
        lines = (*lines, f"{failed} failed, 3 passed, {errors} errors in 0.12s")
    return CommandCheckResult(command, code, "\n".join(lines), "", 0.1, code == 0)


def contrast(candidate, base, again=None):
    """Origin seen by the engine, plus every command it had to run."""
    ran = []

    def run(workspace, command):
        ran.append((workspace, command))
        return base if workspace == BASE else again

    found = contrast_with_base([candidate], ROOT, BASE, run)
    return found, ran


TOOL = "FAILED tests/test_t.py::test_tool - AssertionError: bwrap is missing"
OWN = "FAILED tests/test_a.py::test_own - assert 1 == 2"

# CA-1 and CA-2 --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("candidate", "base", "again", "origin"),
    [
        pytest.param(result(TOOL), result(TOOL), None, "preexisting", id="same-cause"),
        pytest.param(
            result(TOOL + " in /w/task/x after 1.23s"),
            result(TOOL + " in /w/base/checkout/x after 4.5s"),
            None, "preexisting", id="same-cause-other-paths",
        ),
        pytest.param(
            result(TOOL), result(TOOL.replace("bwrap is", "node is")), None, "different",
            id="another-cause",
        ),
        pytest.param(result(OWN), result(code=0), result(OWN), "candidate", id="only-candidate"),
        pytest.param(result(TOOL, OWN), result(TOOL), None, "candidate", id="both"),
        pytest.param(result(OWN), result("no match", code=4), None, "candidate", id="new-test"),
        pytest.param(result(OWN), result(code=0), result(code=0), "intermittent", id="flaky"),
        pytest.param(result(OWN), None, None, "inconclusive", id="base-did-not-run"),
        pytest.param(result(OWN), result(code=124), None, "inconclusive", id="base-timeout"),
        pytest.param(result(OWN, code=124), result(OWN), None, "inconclusive", id="timeout"),
        pytest.param(result(OWN, code=127), result(OWN), None, "inconclusive", id="no-tool"),
        pytest.param(result("boom"), result("boom"), None, "inconclusive", id="no-test-named"),
        pytest.param(
            result("FAILED tests/test_a.py::test_x - AssertionError"),
            result("FAILED tests/test_a.py::test_x - AssertionError"),
            None, "inconclusive", id="cause-not-stated",
        ),
        pytest.param(
            result("app.py:1 E501", command="ruff check"),
            result("app.py:1 E501", command="ruff check"),
            None, "preexisting", id="lint-same",
        ),
        pytest.param(
            result("app.py:1 E501", "new.py:1 F401", command="ruff check"),
            result("app.py:1 E501", command="ruff check"),
            None, "different", id="lint-more",
        ),
    ],
)
def test_origin_of_a_failure(candidate, base, again, origin):
    assert contrast(candidate, base, again)[0].origin == FailureOrigin(origin)


@pytest.mark.parametrize(
    ("reason", "stops"),
    [
        ("FileNotFoundError: [Errno 2] No such file or directory: 'bwrap'", True),
        ("ModuleNotFoundError: No module named 'httpx'", True),
        ("RuntimeError: bwrap is required to run a chat agent", True),  # task-a482b61388
        ("ValueError: email is required to run the export", False),
        ("AssertionError: assert 'title is required to run' == 'ok'", False),
        ("RuntimeError: Cannot connect to the Docker daemon", True),
        ("FileNotFoundError: [Errno 2] No such file or directory: 'out/report.json'", False),
        ("FileNotFoundError: [Errno 2] No such file or directory: 'report.json'", False),
        ("AssertionError: must be 2", False),
    ],
)
def test_only_missing_tooling_stops_the_task(reason, stops):
    line = f"FAILED t.py::a - {reason}"
    assert contrast(result(line), result(line))[0].stops is stops
    other = result(line, "FAILED t.py::b - assert 1 == 2")
    assert not contrast(other, other)[0].stops


def test_reasons_cut_by_the_terminal_are_read_in_full():
    cut = "FAILED t.py::a - FileNotFoundError: [Errno 2] No such file or directory: '..."
    full = "E       FileNotFoundError: [Errno 2] No such file or directory: '"
    tool, report = full + "bwrap'", full + "out/a.json'"
    assert contrast(result(tool, cut), result(tool, cut))[0].stops
    assert not contrast(result(report, cut), result(report, cut))[0].stops
    assert contrast(result(tool, cut), result(report, cut))[0].origin == FailureOrigin.DIFFERENT
    # Two failures cut at the same place cannot be told apart, so both have to be tooling.
    both = result(tool, report, cut)
    assert not contrast(both, both)[0].stops


def test_reasons_that_do_not_fit_in_the_summary_are_read_from_their_section():
    """With a long name, pytest prints no reason at all."""
    name = "test_" + "x" * 90
    head, other = f"____ {name} ____", "____ test_other ____"
    tool = "E       RuntimeError: bwrap is required to run a chat agent"
    mine = "E       assert 1 == 2"
    failed = f"FAILED tests/test_t.py::{name}"
    same = result(head, tool, "=== short test summary info ===", failed)
    assert contrast(same, same)[0].stops
    # What another test says is not the reason of this one, and two sections are ambiguous.
    foreign = result(head, mine, other, tool, "=== short test summary info ===", failed)
    assert not contrast(foreign, foreign)[0].stops
    twice = result(head, tool, head, mine, "=== short test summary info ===", failed)
    assert contrast(twice, twice)[0].origin == FailureOrigin.INCONCLUSIVE


@pytest.mark.parametrize(
    ("command", "lines"),
    [
        ("ruff check . ; pytest -q", ["new.py:1 F401"]),
        ("make check", ["new.py:1 F401"]),
        ("pytest -q -rE", ["2 failed, 1 error in 0.1s"]),
        ("pytest -q", ["FAILED docs/a.md::a.md", "1 failed, 1 error in 0.1s"]),
        ("pytest -q --cov=src", ["FAIL Required test coverage not reached", "1 error in 1s"]),
        ("pytest -qq", []),
    ],
)
def test_a_failure_that_is_not_in_the_list_never_stops_the_task(command, lines):
    """The base shares the listed error, but the candidate has something else to fix."""
    tool = "ERROR t.py::b - ModuleNotFoundError: No module named 'httpx'"
    mine = result(tool, *lines, command=command, tally=False)
    base = result(tool, command=command)
    assert not contrast(mine, base)[0].stops


def test_a_reason_cut_without_its_section_is_not_a_known_cause():
    cut = result("ERROR t.py::a - ModuleNotFoundError: No module named 'app.n...")
    assert contrast(cut, cut)[0].origin == FailureOrigin.INCONCLUSIVE


def test_two_failures_of_the_same_test_are_both_compared():
    teardown = "ERROR t.py::a - ModuleNotFoundError: No module named 'x'"
    found, _ = contrast(result("FAILED t.py::a - assert 1 == 2", teardown), result(teardown))
    assert found.origin == FailureOrigin.DIFFERENT and not found.stops
    assert contrast(result(teardown), result(teardown))[0].stops
    vague = result("FAILED t.py::a - AssertionError", teardown)
    assert contrast(vague, vague)[0].origin == FailureOrigin.INCONCLUSIVE


def test_only_the_failing_tests_are_repeated_when_the_command_allows_it():
    _, ran = contrast(result(TOOL), result(TOOL))
    assert ran == [(BASE, "pytest -q tests/test_t.py::test_tool")]
    assert contrast_command("pytest -q", ["t.py::test[a b]"]) == "pytest -q 't.py::test[a b]'"
    narrowed = {
        "pytest -q tests": "pytest -q t.py::a",
        "pytest tests/test_a.py -x tests/test_b.py::b": "pytest -x t.py::a",
        "python -m pytest -k 'a and b' --tb=short tests": (
            "python -m pytest -k 'a and b' --tb=short t.py::a"
        ),
    }
    for command, expected in narrowed.items():
        assert contrast_command(command, ["t.py::a"]) == expected
    # `--cov src` may be an option and its value or a flag and a target.
    whole = ("pytest -q && ruff check", "npm test", "pytest --cov src", "pytest t/*.py")
    for command in (*whole, 'PYTEST_ADDOPTS="-q -x" pytest tests'):
        assert contrast_command(command, ["t.py::a"]) == command
    _, ran = contrast(result("x", command="npm test"), result(command="npm test", code=0))
    assert ran == [(BASE, "npm test")]  # A whole suite is not repeated on the candidate.


def test_one_own_failure_among_several_commands_is_never_hidden():
    runs = {"pytest -q": result(TOOL), "ruff check": result(command="ruff check", code=0)}
    found = contrast_with_base(
        [result(TOOL), result("app.py:1 F401", command="ruff check")], ROOT, BASE,
        lambda workspace, command: runs[" ".join(command.split()[:2])],
    )
    assert found.origin == FailureOrigin.CANDIDATE
    assert found.preexisting == ("tests/test_t.py::test_tool",)


# CA-3, CA-4 and CA-5. Real pytest over a real base --------------------------------------------

MISSING_TOOL = '''import subprocess


def test_tool():
    subprocess.run(["kband-missing-tool"], check=True)
'''


def real(lab: Lab, base_tests: dict[str, str], built: dict[str, str]) -> Lab:
    """Commit tests on the base. `built` is what the builder writes in every turn."""
    for name, text in base_tests.items():
        (lab.repo / name).write_text(text)
    subprocess.run(["git", "add", "."], cwd=lab.repo, check=True)
    subprocess.run(["git", "commit", "-qm", "tests"], cwd=lab.repo, check=True)
    suite = f'"{sys.executable}" -B -m pytest -q -p no:cacheprovider'
    stages = tuple(
        replace(s, commands=("test_cmd",)) if s.kind == StageKind.COMMAND else s
        for s in lab.cfg.stages
    )
    commands = replace(lab.cfg.commands, test_cmd=suite)
    lab.cfg = replace(lab.cfg, commands=commands, stages=stages)
    lab.orch._checker = SubprocessChecker()
    agent = lab.run

    def run(req):
        done = agent(req)
        if lab.calls[-1] == "build":
            for name, text in built.items():
                (req.workspace_dir / name).write_text(text)
        return done

    lab.run = run
    return lab


def receipt(lab: Lab):
    return deserialize_verification_evidence(
        lab.store.get_task(lab.task_id).verification_evidence_json
    )


@FLOWS
def test_missing_tool_on_the_base_stops_before_paying_for_another_build(
    tmp_path, monkeypatch, flow
):
    lab = real(flow(tmp_path), {"test_tool.py": MISSING_TOOL}, {})
    delivery = ready(lab, monkeypatch)
    failed = lab.start()
    assert failed.status == TaskStatus.FAILED
    assert failed.error.startswith(PREEXISTING_PREFIX) and "test_tool.py::test_tool" in failed.error
    assert lab.calls == ["spec", "build"]
    assert check_outcome(receipt(lab)) is CheckOutcome.FAILED and delivery.sent == []
    diagnosis = lab.diagnose()
    assert diagnosis.recommended_stage == failed.current_stage
    assert (Path(failed.worktree_path) / "app.py").read_text() == "VALUE = 1\n"

    # Repeating after repairing the environment continues with the same build.
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{os.environ['PATH']}")
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "kband-missing-tool").write_text("#!/bin/sh\n")
    (tmp_path / "bin" / "kband-missing-tool").chmod(0o755)
    lab.orch.retry_task(lab.task_id, target_stage=diagnosis.recommended_stage, config=lab.cfg)
    done = lab.go()
    assert done.status == TaskStatus.COMPLETED, lab.store.list_step_runs(lab.task_id)[-1]
    assert lab.calls.count("build") == 1 and delivery.sent == [True]


@FLOWS
def test_skipping_the_failed_check_never_merges_alone(tmp_path, monkeypatch, flow):
    lab = real(flow(tmp_path), {"test_tool.py": MISSING_TOOL}, {})
    delivery = ready(lab, monkeypatch)
    lab.start()
    lab.orch.retry_task(lab.task_id, target_stage="risk_gate", config=lab.cfg)
    lab.go()
    assert True not in delivery.sent


def test_the_incident_stops_even_if_pytest_has_no_room_for_the_reason(tmp_path):
    name = "test_" + "chat_agent_" * 8
    text = f"def {name}():\n    raise RuntimeError('bwrap is required to run a chat agent')\n"
    lab = real(Lab(tmp_path), {"test_chat.py": text}, {})
    assert lab.start().error.startswith(PREEXISTING_PREFIX)
    assert lab.calls == ["spec", "build"]


VALUE = "from app import VALUE\n\n\ndef test_value():\n    assert VALUE == 0, 'wrong value'\n"


@FLOWS
def test_own_failure_still_reaches_the_builder(tmp_path, flow):
    lab = real(flow(tmp_path), {"test_value.py": VALUE}, {})
    lab.start()
    assert lab.calls.count("build") == 2
    assert "untouched base" not in lab.prompts["build"][1]


@FLOWS
def test_red_test_that_the_order_has_to_fix_is_not_an_environment_problem(tmp_path, flow):
    """It fails equally before and after the first build. The second one solves it."""
    order = "from app import VALUE\n\n\ndef test_value():\n    assert VALUE == 2, 'must be 2'\n"
    done = real(flow(tmp_path), {"test_value.py": order}, {})
    done.start()
    assert done.calls.count("build") == 2 and done.calls.count("code_audit") == 1
    assert check_outcome(receipt(done)) is CheckOutcome.PASSED


@FLOWS
def test_builder_is_told_which_failures_are_not_its_own(tmp_path, flow):
    base = {"test_value.py": VALUE, "test_tool.py": MISSING_TOOL}
    lab = real(flow(tmp_path), base, {})
    lab.start()
    assert lab.calls.count("build") == 2
    notice = next(x for x in lab.prompts["build"][1].splitlines() if "untouched base" in x)
    assert "test_tool.py::test_tool" in notice and "test_value" not in notice


def test_a_failing_test_added_or_changed_by_the_candidate_is_its_own(tmp_path):
    """The candidate's version of a test is never copied over the base."""
    changed = MISSING_TOOL + "\n\ndef test_more():\n    assert not 'mine'\n"
    lab = real(Lab(tmp_path), {"test_tool.py": MISSING_TOOL}, {"test_tool.py": changed})
    assert not (lab.start().error or "").startswith(PREEXISTING_PREFIX)
    assert lab.calls.count("build") == 2


def test_a_base_that_cannot_be_prepared_changes_nothing(tmp_path, monkeypatch):
    lab = real(Lab(tmp_path), {"test_tool.py": MISSING_TOOL}, {})

    def broken(*_args, **_kwargs):
        raise OSError("no space")

    monkeypatch.setattr(lab.orch._worktree_manager, "prepare_base_red_checkout", broken)
    assert lab.start().status == TaskStatus.FAILED
    assert lab.calls.count("build") == 2


def test_a_moving_reference_is_never_taken_for_the_base(tmp_path, monkeypatch):
    """Once the builder commits, HEAD already contains its own mistake."""
    own = "def test_own():\n    import kband_missing_module\n"
    lab = real(Lab(tmp_path), {"test_own.py": "def test_own():\n    pass\n"}, {})
    agent = lab.run

    def commits(req):
        done = agent(req)
        if lab.calls[-1] == "build":
            (req.workspace_dir / "test_own.py").write_text(own)
            subprocess.run(["git", "commit", "-qam", "own"], cwd=req.workspace_dir, check=True)
        return done

    lab.run = commits
    monkeypatch.setattr(lab.orch, "_main_base", lambda *_args: "HEAD")
    assert not (lab.start().error or "").startswith(PREEXISTING_PREFIX)
    assert lab.calls.count("build") == 2


def test_an_editable_installation_leaves_the_failure_to_the_builder(tmp_path):
    lab = real(Lab(tmp_path), {"test_tool.py": MISSING_TOOL}, {})
    agent = lab.run

    def installs(req):
        site = req.workspace_dir / ".venv/lib/python3/site-packages"
        site.mkdir(parents=True, exist_ok=True)
        (site / "_app.pth").write_text(f"{req.workspace_dir.resolve()}\n")
        return agent(req)

    lab.run = installs
    lab.start()
    assert lab.calls.count("build") == 2


def test_dependencies_that_load_the_candidate_make_the_contrast_unusable(tmp_path):
    """With an editable installation, the base would import the code under test."""
    manager = GitWorktreeManager(tmp_path / "wt")
    root = tmp_path / "task"
    site = root / ".venv/lib/python3.14/site-packages"
    site.mkdir(parents=True)
    assert manager.base_checkout_is_isolated(root)
    (site / "other.pth").write_text("/opt/elsewhere/src\n")
    (root / "node_modules" / "plain").mkdir(parents=True)
    assert manager.base_checkout_is_isolated(root)
    (site / "_app.pth").write_text(f"{root}/src\n")
    assert not manager.base_checkout_is_isolated(root)
    (site / "_app.pth").unlink()
    (root / "packages" / "ui").mkdir(parents=True)
    (root / "node_modules" / "@app").mkdir()
    (root / "node_modules" / "@app" / "ui").symlink_to("../../packages/ui")
    assert not manager.base_checkout_is_isolated(root)
