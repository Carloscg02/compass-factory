"""Spec 66: the builder is told which failures the base already had. No inference."""

from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import replace

import pytest
from test_audit_tolerance import OddLab
from test_review_breaker import Lab

from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.local_artifact_store import LocalArtifactStore
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.core.base_failure import (
    base_command,
    can_contrast,
    explain_base_failures,
    failures_on_base,
)
from compass_factory.core.delivery_usage import summarize_usage
from compass_factory.core.fsm import InvalidStateTransitionError
from compass_factory.core.models import ArtifactsConfig, CommandCheckResult, StageKind, TaskStatus
from compass_factory.core.review_breaker import count_rejections, reviews_block_merge
from compass_factory.core.verification import (
    CheckOutcome,
    check_outcome,
    deserialize_verification_evidence,
)

FLOWS = pytest.mark.parametrize("flow", [Lab, OddLab], ids=["sdd", "odd"])
NOTICE = "untouched base"
ONE, TWO = "FAILED tests/test_a.py::test_one - boom", "ERROR tests/test_a.py::test_two"


HEADER = "=========== short test summary info ==========="


def result(*lines: str, command="pytest -q", code=1) -> CommandCheckResult:
    return CommandCheckResult(command, code, "\n".join([HEADER, *lines]), "", 0.1, code == 0)


def contrast(tmp_path, base, *candidate):
    """Shared failures and every command that the base had to run."""
    ran = []

    def run(workspace, command):
        ran.append((workspace, command))
        return base

    (tmp_path / "base" / "tests").mkdir(parents=True, exist_ok=True)
    (tmp_path / "base" / "tests" / "test_a.py").touch()
    found = failures_on_base(candidate, tmp_path / "task", tmp_path / "base", run)
    return found, [command for _, command in ran]


# CA-1 and CA-2 --------------------------------------------------------------------------------


def test_only_what_also_fails_on_the_base_is_shared(tmp_path):
    new = "FAILED tests/test_new.py::test_mine - boom"
    found, ran = contrast(tmp_path, result(ONE.replace("boom", "x")), result(ONE, TWO, new))
    # Files that the base does not have are not requested: pytest would run nothing.
    assert ran == ["pytest -q -p no:cacheprovider tests/test_a.py"]
    assert found == ("tests/test_a.py::test_one",)
    assert contrast(tmp_path, result(ONE), result(new)) == ((), [])


@pytest.mark.parametrize(
    "base",
    [
        None, result("no tests ran"), result(code=124),
        # A program under test may print anything.
        result(ONE, code=0), result(ONE, code=124), result(ONE, code=3),
        CommandCheckResult("pytest", 1, f"{ONE}\n{HEADER}\n{TWO}", "", 0.1, False),
    ],
)
def test_a_base_that_says_nothing_shares_nothing(tmp_path, base):
    assert contrast(tmp_path, base, result(ONE))[0] == ()


def test_cases_of_a_parametrized_test_are_not_mixed_up(tmp_path):
    mine = "FAILED tests/test_a.py::test_id[1 - new] - boom"
    assert contrast(tmp_path, result(mine.replace("new", "old")), result(mine))[0] == ()
    shared = ("tests/test_a.py::test_id[1 - new]",)
    assert contrast(tmp_path, result(mine), result(mine))[0] == shared
    # Here it is not clear where the name ends.
    nested = "FAILED tests/test_a.py::test_id[a[1] - new]"
    assert contrast(tmp_path, result(nested.replace("new", "old")), result(nested))[0] == ()


def test_nothing_outside_the_base_is_run(tmp_path):
    """The names come from what the candidate printed."""
    (tmp_path / "task").mkdir()
    (tmp_path / "task" / "test_x.py").touch()
    (tmp_path / "base").mkdir()
    (tmp_path / "base" / "test_link.py").symlink_to(tmp_path / "task" / "test_x.py")
    outside = (str(tmp_path / "other.py"), "../task/test_x.py", "test_link.py", "-x/a.py")
    (tmp_path / "other.py").touch()
    for name in outside:
        line = f"FAILED {name}::test_one"
        assert contrast(tmp_path, result(line), result(line)) == ((), []), name


def test_the_base_repeats_the_same_pytest_only_over_the_files(tmp_path):
    expected = {
        "pytest -q tests": "pytest -q {} t.py",
        "pytest tests/test_a.py -x tests/test_b.py": "pytest -x {} t.py",
        "python -m pytest -k 'a and b' --tb=short tests": (
            "python -m pytest -k 'a and b' --tb=short {} t.py"
        ),
        "PYTHONPATH=src pytest": "PYTHONPATH=src pytest {} t.py",
    }
    for command, narrowed in expected.items():
        assert base_command(command, ["t.py"]) == narrowed.format("-p no:cacheprovider")


@pytest.mark.parametrize(
    "command",
    [
        "npm test",
        "make check",
        "python -m pip install . && python -m pytest",
        "uv run pytest -q",
        "tox -- pytest",
        "pytest --cov src",  # An option and its value, or a flag and a target.
        "pytest t/*.py",
        'PYTEST_ADDOPTS="-q -x" pytest tests',
        "pytest -q  # don't stop",  # The shell takes it. Its quotes cannot be read as words.
        "python -m",
        "X=pytest",
        "pytest --junitxml=/tmp/report.xml",  # It would replace the report of the candidate.
        "pytest --junitxml=../report.xml",
        "pytest --cov-report=xml:/tmp/c.xml",
        "PYTEST_ADDOPTS=--junitxml=/tmp/report.xml pytest",
        "PYTEST_ADDOPTS=-x pytest",
        "pytest --junitxml=.venv/report.xml",  # The dependencies are those of the candidate.
        "pytest --basetemp=node_modules/tmp",
        "pytest -o cache_dir=.venv/cache",
        "pytest tests/test_a.py::test_one",  # The rest of the file was left out on purpose.
    ],
)
def test_nothing_but_a_clear_pytest_is_repeated(tmp_path, command):
    """Anything else could install the base over the environment of the candidate."""
    assert contrast(tmp_path, result(ONE), result(ONE, command=command)) == ((), [])


def test_a_command_that_names_the_candidate_is_not_repeated(tmp_path):
    """The base would import the code under test and fail like it."""
    command = f"PYTHONPATH={tmp_path / 'task'}/src pytest -q"
    assert contrast(tmp_path, result(ONE), result(ONE, command=command)) == ((), [])


@pytest.mark.parametrize("inline", [True, False], ids=["command", "environment"])
def test_the_base_leaves_the_memory_of_the_candidate_alone(tmp_path, monkeypatch, inline):
    """Pytest remembers what failed. With this variable it does so inside the dependencies."""
    task, base = tmp_path / "task", tmp_path / "base"
    (task / ".venv").mkdir(parents=True)
    base.mkdir()
    (base / ".venv").symlink_to(task / ".venv")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    monkeypatch.delenv("TOX_ENV_DIR", raising=False)
    if not inline:
        monkeypatch.setenv("TOX_ENV_DIR", ".venv")
    command = f"{'TOX_ENV_DIR=.venv ' if inline else ''}{sys.executable} -m pytest -q"

    def run(root, command):
        done = subprocess.run(command, shell=True, cwd=root, capture_output=True, text=True)
        code = done.returncode
        return CommandCheckResult(command, code, done.stdout, "", 0.1, code == 0)

    tests = "def test_a():\n    assert {}\n\n\ndef test_b():\n    assert 0\n"
    (task / "test_a.py").write_text(tests.format(0))
    (base / "test_a.py").write_text(tests.format(1))
    failed = run(task, command)
    memory = task / ".venv/.pytest_cache/v/cache/lastfailed"
    before = memory.read_text()
    assert "test_a.py::test_a" in before
    assert failures_on_base([failed], task, base, run) == ("test_a.py::test_b",)
    assert memory.read_text() == before


def test_the_notice_is_short_and_keeps_the_failure():
    assert explain_base_failures((), "boom") == "boom"
    text = explain_base_failures([f"t.py::t{n}" for n in range(8)], "boom")
    assert "t.py::t4 and 3 more" in text and "t5" not in text and text.endswith("\nboom")
    assert len(explain_base_failures([f"t.py::t[{'x' * 99_999}]"] * 5, "boom")) < 1500


# CA-3 to CA-5. Real pytest over a real base ---------------------------------------------------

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


@FLOWS
def test_a_shared_failure_never_stops_the_task_nor_passes(tmp_path, flow):
    """Missing tooling or not, the builder goes on under the limits of always."""
    lab = real(flow(tmp_path), {"test_tool.py": MISSING_TOOL}, {})
    assert lab.start().status == TaskStatus.FAILED
    assert lab.calls.count("build") == 3 and "code_audit" not in lab.calls
    raw = lab.store.get_task(lab.task_id).verification_evidence_json
    evidence = deserialize_verification_evidence(raw)
    assert check_outcome(evidence) is CheckOutcome.FAILED
    # Repeating on the base also takes time, and it is part of this check.
    steps = [s for s in lab.store.list_step_runs(lab.task_id) if s.runner == "subprocess_checker"]
    assert steps[-1].duration_sec > sum(check.duration_sec for check in evidence.checks)


MISSING_PACKAGE = "kband_pytest_dependency"
DECLARED = {
    "pyproject.toml": f'[project.optional-dependencies]\nweb = ["{MISSING_PACKAGE}>=2.4,<3"]\n'
}
IMPORT_ERROR = f"import {MISSING_PACKAGE}\n\ndef test_present():\n    assert {MISSING_PACKAGE}"


@FLOWS
def test_shared_collection_blocker_preserves_the_candidate_for_retry(tmp_path, monkeypatch, flow):
    tests = {f"test_tool_{n}.py": IMPORT_ERROR for n in range(14)}
    tests["test_warning.py"] = "import warnings\nwarnings.warn('test warning')\n"
    lab = real(flow(tmp_path), {**DECLARED, **tests}, {})
    stages = tuple(
        replace(s, commands=(*s.commands, "true", "true", "true", "true"))
        if s.kind == StageKind.COMMAND else s
        for s in lab.cfg.stages
    )
    lab.cfg = replace(lab.cfg, stages=stages)
    failed = lab.start()
    assert failed.status == TaskStatus.FAILED
    assert lab.calls == ["spec", "build"]
    assert MISSING_PACKAGE in failed.error and "untouched base" in failed.error
    with pytest.raises(InvalidStateTransitionError):
        lab.orch.approve_task(lab.task_id, config=lab.cfg)

    lab.reopen()
    raw = lab.store.get_task(lab.task_id).verification_evidence_json
    evidence = deserialize_verification_evidence(raw)
    assert check_outcome(evidence) is CheckOutcome.FAILED
    assert [item.exit_code for item in evidence.checks] == [2, 0, 0, 0, 0]
    assert evidence.exception_summary == failed.error
    steps = lab.store.list_step_runs(lab.task_id)
    assert count_rejections(steps, lab.cfg.stages) == 0
    assert reviews_block_merge(steps, lab.cfg.stages)
    usage = summarize_usage(steps)
    assert usage["calls"] == 2
    checks = [row for row in usage["attempts"] if row["runner"] == "subprocess_checker"]
    assert len(checks) == 1 and checks[0]["failure_reason"] == "infrastructure"
    assert lab.diagnose().recommended_stage == failed.current_stage

    dependencies = tmp_path / "dependencies"
    dependencies.mkdir()
    (dependencies / f"{MISSING_PACKAGE}.py").touch()
    monkeypatch.setenv("PYTHONPATH", str(dependencies), prepend=os.pathsep)
    lab.orch._checker = SubprocessChecker()
    lab.orch.retry_task(lab.task_id, config=lab.cfg)
    done = lab.go()
    assert done.status == TaskStatus.COMPLETED, done.error
    assert lab.calls == ["spec", "build", "code_audit"]
    assert lab.diagnose().retry_history[-1]["to_stage"] == failed.current_stage


def test_restart_does_not_repeat_a_recorded_collection_blocker(tmp_path):
    lab = real(Lab(tmp_path), {**DECLARED, "test_tool.py": IMPORT_ERROR}, {})
    notify = lab.notify

    def interrupted(event):
        if event.event_type == "stage_completed" and event.stage_id == "check":
            raise KeyboardInterrupt
        notify(event)

    lab.notify = interrupted
    with pytest.raises(KeyboardInterrupt):
        lab.start()
    lab.reopen()
    lab.notify = notify
    assert len(lab.store.recover_stale_running_tasks()) == 1
    stopped = lab.go()
    assert stopped.status == TaskStatus.FAILED
    assert stopped.current_stage == "check" and MISSING_PACKAGE in stopped.error
    assert lab.calls == ["spec", "build"]
    assert lab.diagnose().previous_attempts["check"] == 1
    assert lab.diagnose().recommended_stage == "check"


@pytest.mark.parametrize(
    ("base", "built", "lint"),
    [
        ({"test_tool.py": "def test_present(): pass\n"}, {"test_tool.py": IMPORT_ERROR}, "true"),
        ({"test_tool.py": IMPORT_ERROR}, {"test_extra.py": IMPORT_ERROR}, "true"),
        ({"test_tool.py": IMPORT_ERROR}, {"test_extra.py": "not valid syntax\n"}, "true"),
        ({"test_tool.py": IMPORT_ERROR}, {"test_tool.py": "import kband_regression\n"}, "true"),
        ({"test_tool.py": IMPORT_ERROR}, {}, "false"),
        ({"test_tool.py": IMPORT_ERROR, "pyproject.toml": ""}, {}, "true"),
        ({"test_tool.py": IMPORT_ERROR}, {"pyproject.toml": ""}, "true"),
    ],
    ids=[
        "new-import", "new-file", "mixed-exceptions", "different-package", "lint",
        "internal", "removed",
    ],
)
def test_collection_failure_does_not_mask_regressions(tmp_path, base, built, lint):
    lab = real(Lab(tmp_path), {**DECLARED, **base}, built)
    stages = tuple(
        replace(s, commands=(*s.commands, lint)) if s.kind == StageKind.COMMAND else s
        for s in lab.cfg.stages
    )
    lab.cfg = replace(lab.cfg, stages=stages)
    assert lab.start().status == TaskStatus.FAILED
    assert lab.calls == ["spec", "build", "build", "build"]
    steps = lab.store.list_step_runs(lab.task_id)
    assert count_rejections(steps, lab.cfg.stages) == 0
    assert reviews_block_merge(steps, lab.cfg.stages)
    usage = summarize_usage(steps)
    causes = [
        row["failure_reason"] for row in usage["attempts"] if row["runner"] == "subprocess_checker"
    ]
    assert causes == ["checks"] * 3


def test_a_new_failing_test_does_not_hide_what_the_base_already_had(tmp_path):
    """In the same file or in another one."""
    added = MISSING_TOOL + "\n\ndef test_more():\n    assert not 'mine'\n"
    built = {"test_tool.py": added, "test_new.py": "def test_new():\n    assert not 'mine'\n"}
    lab = real(Lab(tmp_path), {"test_tool.py": MISSING_TOOL}, built)
    lab.start()
    notice = next(x for x in lab.prompts["build"][1].splitlines() if NOTICE in x)
    assert "test_tool.py::test_tool" in notice
    assert "test_more" not in notice and "test_new" not in notice


VALUE = "from app import VALUE\n\n\ndef test_value():\n    assert VALUE == 0, 'wrong value'\n"


PACKAGING = "import pytest\n\n\n@pytest.mark.packaging\ndef test_install():\n    pass\n"


@pytest.mark.parametrize(
    ("place", "options"),
    [
        ("environment", "--junitxml={kept}"),
        ("pytest.ini", "[pytest]\naddopts = --junitxml={kept}\n"),
        ("pytest.ini", "[pytest]\nlog_file = {kept}\n"),
        ("pyproject.toml", "[tool.pytest.ini_options]\naddopts = ['-m', 'not packaging']\n"),
        ("sub/pytest.ini", "[pytest]\ncache_dir = {kept}\n"),
        ("above the checkout", "[pytest]\naddopts = --junitxml={kept}\n"),
    ],
)
def test_a_project_with_its_own_pytest_options_is_not_repeated(
    tmp_path, monkeypatch, place, options
):
    """They choose what runs and where it writes, next to what the candidate left."""
    options = options.format(kept=tmp_path / "kept")
    files = {"sub/test_tool.py": MISSING_TOOL + "\n\n" + PACKAGING}
    if place == "environment":
        monkeypatch.setenv("PYTEST_ADDOPTS", options)
    elif place == "above the checkout":  # Pytest also looks there.
        (tmp_path / "pytest.ini").write_text(options)
    else:
        files[place] = options
    (tmp_path / "lab").mkdir()
    lab = Lab(tmp_path / "lab")
    (lab.repo / "sub").mkdir()
    real(lab, files, {})
    ran, original = [], lab.orch._run_checker_commands

    def watched(**kwargs):
        ran.append(str(kwargs["worktree_path"]))
        return original(**kwargs)

    monkeypatch.setattr(lab.orch, "_run_checker_commands", watched)
    lab.start()
    assert lab.calls.count("build") == 3
    assert not [path for path in ran if ".basered-" in path]


@pytest.mark.parametrize("name", ["test_deliver_pr", "test_git_sync"])
def test_the_name_of_a_test_never_offers_to_deliver(tmp_path, name):
    lab = real(Lab(tmp_path), {"test_x.py": MISSING_TOOL.replace("test_tool", name)}, {})
    stages = tuple(replace(s, on_failure_goto=None) for s in lab.cfg.stages)
    lab.cfg = replace(lab.cfg, stages=stages)
    assert NOTICE in lab.start().error
    assert lab.diagnose().failure_cause.value == "check"


def test_the_base_runs_with_the_environment_of_the_check(tmp_path):
    """Without it, a test that saves captures would fail there for no other reason."""
    saves = (
        "import os, pathlib\n\nfrom app import VALUE\n\n\ndef test_capture():\n"
        "    folder = pathlib.Path(os.environ['COMPASS_ARTIFACTS_DIR'])\n"
        "    (folder / 'a.txt').write_text(os.environ['COMPASS_EVIDENCE_LABELS'])\n"
        "    assert VALUE == 0\n"
    )
    lab = real(Lab(tmp_path), {"test_capture.py": saves}, {})
    lab.orch._artifact_store = LocalArtifactStore(
        ArtifactsConfig(root_dir=tmp_path / "artifacts")
    )
    lab.start()
    assert lab.calls.count("build") == 3
    assert NOTICE not in lab.prompts["build"][1]


@FLOWS
def test_own_failure_still_reaches_the_builder(tmp_path, flow):
    lab = real(flow(tmp_path), {"test_value.py": VALUE}, {})
    lab.start()
    assert lab.calls.count("build") == 3
    assert NOTICE not in lab.prompts["build"][1]


@FLOWS
def test_builder_is_told_which_failures_are_not_its_own(tmp_path, flow):
    base = {"test_value.py": VALUE, "test_tool.py": MISSING_TOOL}
    lab = real(flow(tmp_path), base, {})
    lab.start()
    assert lab.calls.count("build") == 3
    notice = next(x for x in lab.prompts["build"][1].splitlines() if NOTICE in x)
    assert "test_tool.py::test_tool" in notice and "test_value" not in notice


def test_a_base_that_cannot_be_prepared_changes_nothing(tmp_path, monkeypatch):
    lab = real(Lab(tmp_path), {"test_tool.py": MISSING_TOOL}, {})

    def broken(*_args, **_kwargs):
        raise OSError("no space")

    monkeypatch.setattr(lab.orch._worktree_manager, "prepare_base_red_checkout", broken)
    assert lab.start().status == TaskStatus.FAILED
    assert NOTICE not in lab.prompts["build"][1]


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
    lab.start()
    assert NOTICE not in lab.prompts["build"][1]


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
    assert NOTICE not in lab.prompts["build"][1]


def test_a_candidate_import_path_cannot_prove_a_base_collection_blocker(tmp_path, monkeypatch):
    lab = real(Lab(tmp_path), {**DECLARED, "test_tool.py": "import candidate_entry\n"}, {})
    agent = lab.run

    def expose_candidate(req):
        done = agent(req)
        if lab.calls[-1] == "build":
            sources = req.workspace_dir / "shadow"
            sources.mkdir(exist_ok=True)
            (sources / "candidate_entry.py").write_text(IMPORT_ERROR)
            monkeypatch.setenv("PYTHONPATH", str(sources))
        return done

    lab.run = expose_candidate
    assert lab.start().status == TaskStatus.FAILED
    assert lab.calls == ["spec", "build", "build", "build"]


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


@pytest.mark.parametrize(
    "mode",
    ["load", "loadscope", "loadfile", "loadgroup", "worksteal", "each", "no"],
)
def test_base_command_keeps_valid_xdist_dist_modes(tmp_path, mode):
    for command in (
        f"PYTHONPATH=src pytest -q -n 2 --dist {mode}",
        f"PYTHONPATH=src pytest -q -n2 --dist={mode}",
    ):
        assert base_command(command, ["t.py"]) == f"{command} -p no:cacheprovider t.py"
        assert can_contrast(result(ONE, command=command), tmp_path / "task")


@pytest.mark.parametrize(
    "command",
    [
        "pytest -q --dist",
        "pytest -q --dist bogus",
        "pytest -q --dist=bogus",
        "pytest -q -n bogus",
        "pytest -q -n --dist",
        "pytest -q -k --dist=bad",
        "pytest -q -n 2 --dist loadfile @args.txt",
        "pytest -q -n 2 --dist ../evil",
    ],
)
def test_base_command_rejects_invalid_xdist_options(tmp_path, command):
    assert base_command(command, ["t.py"]) is None
    assert not can_contrast(result(ONE, command=command), tmp_path / "task")
