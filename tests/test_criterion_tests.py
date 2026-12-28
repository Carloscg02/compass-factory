"""Spec 71: criterion evidence comes from cited pytest results. It only informs."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

from order_contract_support import confirmed
from test_criteria_integration import (
    _init_git_repo,
    _make_config,
    _ScriptedRunner,
)

from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.local_artifact_store import LocalArtifactStore
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.adapters.workflow_loader import FileWorkflowLoader
from compass_factory.core.criterion_evidence import project_criterion_evidence
from compass_factory.core.criterion_tests import cited_tests, read_report, with_report
from compass_factory.core.models import (
    AcceptanceCriterion,
    AcceptanceReceipt,
    ArtifactsConfig,
    CheckEvidenceItem,
    CriteriaContract,
    CriterionTest,
    RunResult,
    RunStatus,
    TaskStatus,
    VerificationVehicleKind,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.core.registry import RunnerRegistry
from compass_factory.core.verification import (
    build_verification_evidence,
    deserialize_verification_evidence,
    format_consolidate_verification_context,
    format_evidence_compact_summary,
    format_pr_evidence_markdown,
    serialize_verification_evidence,
    verification_evidence_to_dict,
)

CANDIDATE = hashlib.sha256(b"candidate").hexdigest()
FINGERPRINT = hashlib.sha256(b"suite").hexdigest()
PASS_CHECK = CheckEvidenceItem("pytest -q", True, 0, 0.1)
TARGET = "tests/test_app.py::test_ok"


def _criterion(
    criterion_id: str,
    target: str,
    *,
    kind: VerificationVehicleKind = VerificationVehicleKind.NEW_SEAM_TEST,
) -> AcceptanceCriterion:
    return AcceptanceCriterion(
        id=criterion_id,
        criterion="Criterio observable",
        vehicle_kind=kind,
        vehicle_raw=kind.value,
        target=target,
    )


def _evidence(
    contract: CriteriaContract,
    criterion_tests: tuple[CriterionTest, ...] | None = None,
    *,
    acceptance: AcceptanceReceipt | None = None,
    **changes,
):
    evidence = build_verification_evidence(
        stage_id="verify",
        checks=(PASS_CHECK,),
        acceptance=acceptance,
        criteria=contract,
        criterion_tests=criterion_tests,
    )
    base = replace(
        evidence,
        candidate_digest=CANDIDATE,
        attempt=1,
    )
    return replace(base, **changes)


def test_cited_tests_collects_existing_and_new_seam_targets_only() -> None:
    contract = CriteriaContract(
        criteria=(
            _criterion("CA-1", "`./tests/test_app.py::test_ok`"),
            _criterion(
                "CA-2",
                "tests/test_app.py::TestClase::test_metodo[1]",
                kind=VerificationVehicleKind.EXISTING_TEST,
            ),
            _criterion("CA-3", "tests/test_app.py::test_ok"),
            _criterion("CA-4", "tests/test_other.py::test_file"),
            _criterion(
                "CA-5",
                "tests/test_app.py::test_ignored",
                kind=VerificationVehicleKind.MANUAL_ONLY,
            ),
            AcceptanceCriterion(
                id="CA-6",
                criterion="Invariante",
                vehicle_kind=VerificationVehicleKind.INVARIANT,
                vehicle_raw="invariant:queue",
                invariant_id="queue",
                target="tests/test_app.py::test_invariant",
            ),
        )
    )
    assert cited_tests(contract) == (
        "tests/test_app.py::test_ok",
        "tests/test_app.py::TestClase::test_metodo[1]",
        "tests/test_other.py::test_file",
    )


def test_with_report_only_changes_a_clear_pytest_without_a_junit_report() -> None:
    suffix = (
        ' --junitxml="${COMPASS_ARTIFACTS_DIR:-/tmp}/criterion-tests.xml"'
        " -o junit_family=xunit1"
    )
    assert with_report("pytest -q") == f"pytest -q{suffix}"
    assert with_report("python -m pytest -q tests") == f"python -m pytest -q tests{suffix}"
    for command in (
        "npm test",
        "pytest -q --junitxml=report.xml",
        "pytest -q --junit-xml report.xml",
        "pytest -q && pytest",
        "pytest -q -- tests",
    ):
        assert with_report(command) is None, command


XML = """<testsuite>
  <testcase file="tests/test_mod.py" classname="tests.test_mod" name="test_ok"/>
  <testcase file="tests/test_mod.py" classname="tests.test_mod" name="test_skip">
    <skipped type="pytest.skip" message="not now"/>
  </testcase>
  <testcase file="tests/test_mod.py" classname="tests.test_mod" name="test_xfail">
    <skipped type="pytest.xfail" message="expected"/>
  </testcase>
  <testcase file="tests/test_mod.py" classname="tests.test_mod" name="test_param[1]"/>
  <testcase file="tests/test_mod.py" classname="tests.test_mod" name="test_param[a - b]">
    <failure message="boom"/>
  </testcase>
  <testcase file="tests/test_mod.py" classname="tests.test_mod.TestClase" name="test_metodo">
    <error message="error"/>
  </testcase>
  <testcase file="tests/test_mod.py" classname="tests.test_mod" name="test_teardown">
    <failure message="teardown"/>
  </testcase>
  <testcase file="tests/test_mod.py" classname="tests.test_mod" name="test_teardown">
    <error message="second"/>
  </testcase>
</testsuite>
"""


def test_read_report_maps_cited_tests_and_keeps_the_worst_case() -> None:
    cited = (
        "tests/test_mod.py::test_ok",
        "tests/test_mod.py::test_skip",
        "tests/test_mod.py::test_xfail",
        "tests/test_mod.py::test_param",
        "tests/test_mod.py::TestClase::test_metodo",
        "tests/test_mod.py::test_teardown",
        "tests/test_mod.py::test_missing",
    )
    assert read_report(XML, cited) == (
        CriterionTest("tests/test_mod.py::test_ok", "pass"),
        CriterionTest("tests/test_mod.py::test_skip", "skipped"),
        CriterionTest("tests/test_mod.py::test_xfail", "skipped"),
        CriterionTest("tests/test_mod.py::test_param", "fail"),
        CriterionTest("tests/test_mod.py::TestClase::test_metodo", "error"),
        CriterionTest("tests/test_mod.py::test_teardown", "fail"),
        CriterionTest("tests/test_mod.py::test_missing", "absent"),
    )
    assert read_report("<testsuite", cited) is None


def test_read_report_understands_what_pytest_really_writes(tmp_path) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests/shared.py").write_text("def test_común():\n    pass\n", encoding="utf-8")
    (tmp_path / "tests/test_a.py").write_text(
        "import pytest\n"
        "from shared import test_común\n"
        "class TestX:\n    def test_ok(self):\n        pass\n"
        "def test_ok():\n    assert False\n"
        "def test_ok_too():\n    pass\n"
        "@pytest.fixture\ndef broken():\n    yield\n    raise RuntimeError\n"
        "def test_teardown(broken):\n    pass\n"
        "@pytest.mark.parametrize('v', ['a/b.py', 'c[d]'])\n"
        "def test_param(v):\n    assert v != 'c[d]'\n",
        encoding="utf-8",
    )
    command = with_report(f'"{sys.executable}" -m pytest -q')
    subprocess.run(
        ["sh", "-c", command], cwd=tmp_path, capture_output=True,
        env={**os.environ, "COMPASS_ARTIFACTS_DIR": str(tmp_path)},
    )
    names = ("test_común", "TestX::test_ok", "test_ok", "test_ok_too", "test_teardown",
             "test_param", "test_param[a/b.py]")
    contract = CriteriaContract(
        criteria=tuple(_criterion(n, f"tests/test_a.py::{n}") for n in names)
    )
    found = read_report(
        (tmp_path / "criterion-tests.xml").read_text(encoding="utf-8"), cited_tests(contract)
    )
    assert [item.status for item in found] == [
        "pass", "pass", "fail", "pass", "error", "fail", "pass",
    ]


def test_criterion_tests_serialization_tolerates_old_and_corrupt_receipts() -> None:
    contract = CriteriaContract(criteria=(_criterion("CA-1", TARGET),))
    evidence = _evidence(contract, (CriterionTest(TARGET, "skipped"),))

    restored = deserialize_verification_evidence(serialize_verification_evidence(evidence))
    assert restored is not None
    assert restored.criterion_tests == (CriterionTest(TARGET, "skipped"),)

    payload = verification_evidence_to_dict(evidence)
    assert payload["criterion_tests"] == [{"id": TARGET, "status": "skipped"}]
    legacy = {key: value for key, value in payload.items() if key != "criterion_tests"}
    old = deserialize_verification_evidence(json.dumps(legacy))
    assert old is not None and old.criterion_tests is None

    corrupt = dict(payload, criterion_tests=[{"id": TARGET, "status": "wrong"}])
    broken = deserialize_verification_evidence(json.dumps(corrupt))
    assert broken is not None and broken.criterion_tests is None


def test_test_criterion_takes_worst_cited_result_and_names_the_test() -> None:
    two = "`./tests/test_a.py::test_one`, `tests/test_b.py::test_two`"
    contract = CriteriaContract(criteria=(_criterion("CA-1", two),))

    error_wins = _evidence(
        contract,
        (
            CriterionTest("tests/test_a.py::test_one", "error"),
            CriterionTest("tests/test_b.py::test_b", "absent"),
        ),
    )
    assert [item.state for item in project_criterion_evidence(error_wins).items] == ["error"]

    skipped_then_absent = _evidence(
        contract,
        (
            CriterionTest("tests/test_a.py::test_one", "skipped"),
            CriterionTest("tests/test_b.py::test_two", "absent"),
        ),
    )
    projection = project_criterion_evidence(skipped_then_absent)
    assert projection is not None
    assert projection.items[0].state == "absent"

    failing = _evidence(
        contract,
        (
            CriterionTest("tests/test_a.py::test_one", "fail"),
            CriterionTest("tests/test_b.py::test_two", "pass"),
        ),
    )
    assert project_criterion_evidence(failing).items[0].state == "fail"
    pr = format_pr_evidence_markdown(failing)
    row = _result_row(pr, "CA-1")
    assert "FAIL" in row and "tests/test_a.py::test_one" in row
    assert "tests/test_b.py::test_two" in row

    skipped = _evidence(
        CriteriaContract(criteria=(_criterion("CA-2", "tests/test_a.py::test_one"),)),
        (CriterionTest("tests/test_a.py::test_one", "skipped"),),
    )
    assert "OMITIDO" in format_pr_evidence_markdown(skipped)
    assert "omitido" in format_evidence_compact_summary(skipped).lower()


def test_test_criterion_pending_reasons_are_short_and_distinct() -> None:
    cases = [
        TARGET,
        "tests/test_app.py",
        "",
    ]
    details = []
    for index, target in enumerate(cases):
        contract = CriteriaContract(criteria=(_criterion(f"CA-{index}", target),))
        projection = project_criterion_evidence(_evidence(contract, None))
        assert projection is not None
        item = projection.items[0]
        assert item.state == "pending" and item.linked is False
        details.append(item.detail)
    assert len(set(details)) == 3
    assert "informe" in details[0].lower()
    assert "archivo" in details[1].lower()
    assert "cita" in details[2].lower()


def test_test_criterion_applies_same_validity_rules() -> None:
    contract = CriteriaContract(criteria=(_criterion("CA-1", TARGET),))
    tests = (CriterionTest(TARGET, "pass"),)
    valid = _evidence(contract, tests)
    assert project_criterion_evidence(valid).items[0].state == "pass"

    for changes in (
        {"evidence_stale": True},
        {"stale_by_sync": True},
        {"attempt": 0},
        {"attempt": None},
        {"candidate_digest": None},
        {"candidate_digest": "not-a-sha"},
    ):
        projection = project_criterion_evidence(replace(valid, **changes))
        assert projection is not None
        assert projection.items[0].state == "expired"


def test_breakdown_and_compact_show_test_results_without_invariants() -> None:
    contract = CriteriaContract(criteria=(_criterion("CA-1", TARGET),))
    receipt = AcceptanceReceipt("shadow", "pass", FINGERPRINT, (), CANDIDATE)
    evidence = _evidence(contract, (CriterionTest(TARGET, "pass"),), acceptance=receipt)

    pr = format_pr_evidence_markdown(evidence)
    assert "Resultados por criterio" in pr
    assert "no hay resultados individuales registrados" not in pr.lower()
    assert "PASS" in _result_row(pr, "CA-1")
    assert TARGET in pr
    compact = format_evidence_compact_summary(evidence)
    assert "CA-1:PASS" in compact
    told = format_consolidate_verification_context(evidence)
    assert "CA-1:PASS" in told
    assert "cobertura_individual=sin_acreditar" not in told

    no_report = _evidence(contract, None)
    old = format_pr_evidence_markdown(no_report)
    assert "no hay resultados individuales registrados" in old.lower()
    assert "cobertura_individual=sin_acreditar" in format_evidence_compact_summary(no_report)


def _result_row(pr: str, criterion_id: str) -> str:
    block = pr.partition("Resultados por criterio")[2]
    return next(
        line for line in block.splitlines() if line.startswith(f"- `{criterion_id}`")
    )


def _tree(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file() and ".git" not in path.parts
    }


def _run_real_flow(
    tmp_path: Path,
    monkeypatch,
    *,
    test_body: str,
    test_cmd: str,
):
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    runs_file = tmp_path / "pytest-runs.txt"
    (repo / "test_app.py").write_text(
        "from pathlib import Path\n"
        "from app import ok\n"
        f"RUNS = Path({str(runs_file)!r})\n\n"
        f"{test_body}",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-qm", "counter test"], cwd=repo, check=True, capture_output=True
    )
    config = _make_config(tmp_path, repo, workflow="sdd", auto_merge_low_risk=False)
    config = replace(
        config,
        commands=replace(config.commands, test_cmd=test_cmd),
        timeouts=replace(config.timeouts, command_timeout_sec=60),
    )
    store = SqliteTaskStore(config.db_path)
    store.initialize()

    def handle(req, _idx):
        if "Stage: spec\n" in req.prompt:
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output=(
                    "SPEC_DECISION: PROCEED\n"
                    "- Criterio (`CA-1`): Cálculo determinista\n"
                    "  Vehículo: new-seam-test (`test_app.py::test_ok`)\n"
                    "  Esencial: sí\n"
                ),
            )
        if "Stage: build\n" in req.prompt:
            (req.workspace_dir / "app.py").write_text(
                "def ok() -> bool:\n    return True\n# built\n", encoding="utf-8"
            )
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Built.")
        if "Stage: code_audit\n" in req.prompt:
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED")
        if "Stage: consolidate\n" in req.prompt:
            docs = req.workspace_dir / "docs" / "brain"
            docs.mkdir(parents=True, exist_ok=True)
            (docs / "handoff.md").write_text("# Handoff\n", encoding="utf-8")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="OK")

    registry = RunnerRegistry()
    registry.register("stub", _ScriptedRunner("stub", handle))
    orch = SddPipelineOrchestrator(
        store=store,
        runner_registry=registry,
        worktree_manager=GitWorktreeManager(config.worktree_base_dir),
        checker=SubprocessChecker(),
        workflow_loader=FileWorkflowLoader(),
        artifact_store=LocalArtifactStore(ArtifactsConfig(root_dir=tmp_path / "artifacts")),
    )
    seen_commands: list[str] = []
    original = orch._run_checker_commands

    def watched(**kwargs):
        commands = tuple(kwargs["commands"])
        if "test_cmd" in commands:
            seen_commands.append(kwargs["config"].commands.test_cmd)
            before = _tree(kwargs["worktree_path"])
            report = original(**kwargs)
            assert _tree(kwargs["worktree_path"]) == before
            return report
        return original(**kwargs)

    monkeypatch.setattr(orch, "_run_checker_commands", watched)
    task = orch.enqueue_task(
        repo,
        "Prueba citada",
        config,
        **confirmed(
            "Prueba citada",
            config,
            "```contrato\n"
            "resultado: el cálculo se repite igual\n"
            "criterios: [{id: CA-1, texto: Cálculo determinista, prueba: manual-only}]\n"
            "alcance: {permitir: [app.py]}\n"
            "```",
        ),
    )
    final = orch.run_task(task.task_id, repo, config, auto_commit=True)
    assert final.status is TaskStatus.COMPLETED, final.error
    fresh = store.get_task(task.task_id)
    evidence = deserialize_verification_evidence(fresh.verification_evidence_json)
    assert evidence is not None
    return evidence, seen_commands, runs_file


REAL_PYTEST = f'"{sys.executable}" -B -m pytest -q -p no:cacheprovider'


def test_real_pytest_cited_test_passes_and_report_is_read_once(tmp_path, monkeypatch) -> None:
    evidence, seen_commands, runs_file = _run_real_flow(
        tmp_path,
        monkeypatch,
        test_body=(
            "def test_ok() -> None:\n"
            "    with RUNS.open('a', encoding='utf-8') as stream:\n"
            "        stream.write('run\\n')\n"
            "    assert ok()\n"
        ),
        test_cmd=REAL_PYTEST,
    )
    assert evidence.criterion_tests == (CriterionTest("test_app.py::test_ok", "pass"),)
    assert evidence.checks[0].command == REAL_PYTEST
    assert seen_commands == [with_report(REAL_PYTEST)]
    assert runs_file.read_text(encoding="utf-8").splitlines() == ["run"]
    pr = format_pr_evidence_markdown(evidence)
    row = _result_row(pr, "CA-1")
    assert "PASS" in row and "test_app.py::test_ok" in row
    assert "COMPASS_ARTIFACTS_DIR" not in pr


def test_real_pytest_cited_test_skipped_reports_omitted_with_green_suite(
    tmp_path, monkeypatch
) -> None:
    evidence, seen_commands, runs_file = _run_real_flow(
        tmp_path,
        monkeypatch,
        test_body=(
            "import pytest\n\n"
            "@pytest.mark.skip(reason='not now')\n"
            "def test_ok() -> None:\n"
            "    with RUNS.open('a', encoding='utf-8') as stream:\n"
            "        stream.write('run\\n')\n"
            "    assert ok()\n"
        ),
        test_cmd=REAL_PYTEST,
    )
    assert evidence.all_checks_passed is True
    assert evidence.criterion_tests == (CriterionTest("test_app.py::test_ok", "skipped"),)
    assert evidence.checks[0].command == REAL_PYTEST
    assert seen_commands == [with_report(REAL_PYTEST)]
    assert not runs_file.exists() or runs_file.read_text(encoding="utf-8") == ""
    pr = format_pr_evidence_markdown(evidence)
    row = _result_row(pr, "CA-1")
    assert "OMITIDO" in row and "test_app.py::test_ok" in row


def test_non_pytest_test_cmd_is_left_unchanged(tmp_path, monkeypatch) -> None:
    command = "python3 -c 'import test_app; test_app.test_ok()'"
    evidence, seen_commands, _runs = _run_real_flow(
        tmp_path,
        monkeypatch,
        test_body=(
            "def test_ok() -> None:\n"
            "    with RUNS.open('a', encoding='utf-8') as stream:\n"
            "        stream.write('run\\n')\n"
            "    assert ok()\n"
        ),
        test_cmd=command,
    )
    assert evidence.criterion_tests is None
    assert evidence.checks[0].command == command
    assert seen_commands == [command]
    pr = format_pr_evidence_markdown(evidence)
    assert "no hay resultados individuales registrados" in pr.lower()
