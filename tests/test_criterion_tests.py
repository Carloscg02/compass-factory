"""Spec 71: criterion evidence comes from cited pytest results. It only informs."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest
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
from compass_factory.core.base_failure import has_plain_report
from compass_factory.core.contract import parse_terms
from compass_factory.core.criteria import parse_criteria_markdown
from compass_factory.core.criterion_evidence import project_criterion_evidence
from compass_factory.core.criterion_tests import (
    STATUS_RANK,
    cited_tests,
    ran_every_case,
    read_report,
    read_web_reports,
    with_report,
)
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
ROOTS = {"/ruta/absoluta", "/r"}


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


def test_cited_tests_collects_web_citations_with_full_titles() -> None:
    title = "Filtro > oculta (todo), y vuelve"
    contract = CriteriaContract(
        criteria=(
            _criterion(
                "CA-1",
                "`./web/tests/unit/A.test.tsx::Filtro > oculta (todo), y vuelve`, "
                "`web/tests/e2e/chat.spec.ts::Filtro > oculta un proyecto`",
            ),
            _criterion(
                "CA-2",
                f"web/tests/e2e/a.spec.ts::{title}, web/tests/e2e/b.spec.ts::Otra prueba; "
                "web/tests/e2e/c.spec.ts::Tercera",
            ),
        )
    )
    inside = _criterion("CA-3", "`pytest tests/a.py::test_a` y tests/b.py::test_b")
    assert cited_tests(CriteriaContract(criteria=(inside,))) == (
        "tests/a.py::test_a", "tests/b.py::test_b",
    )
    assert cited_tests(contract) == (
        f"web/tests/unit/A.test.tsx::{title}",
        "web/tests/e2e/chat.spec.ts::Filtro > oculta un proyecto",
        f"web/tests/e2e/a.spec.ts::{title}",
        "web/tests/e2e/b.spec.ts::Otra prueba",
        "web/tests/e2e/c.spec.ts::Tercera",
    )


def test_citations_are_read_whole_and_in_any_order() -> None:
    def cited(target: str) -> tuple[str, ...]:
        return cited_tests(CriteriaContract(criteria=(_criterion("CA-1", target),)))

    python, web = "tests/test_a.py::test_two", "web/a.test.ts::guarda, y vuelve"
    for separator in (", ", "; "):
        assert set(cited(f"{web}{separator}{python}")) == {web, python}
        assert set(cited(f"{python}{separator}{web}")) == {web, python}
    assert cited("tests/test_a.py::test_two-more") == ()
    assert cited("tests/test_a.py::test_two[a]x") == ()
    assert cited("tests/test_a.py::test_two[[P0]]") == ("tests/test_a.py::test_two[[P0]]",)
    assert cited("(ver tests/test_a.py::test_two).") == (python,)
    assert set(cited(f"[`{web}`, `{python}`]")) == {web, python}

    # What cannot be read is told, instead of proving the criterion with the rest.
    for target in (f"[{python}, tests/test_a.py::test_x]", f"{python}, tests/test_a.py::test-x"):
        contract = CriteriaContract(criteria=(_criterion("CA-1", target),))
        item = project_criterion_evidence(
            _evidence(contract, (CriterionTest(python, "pass"),))
        ).items[0]
        assert (item.state, item.detail) == (
            "pending", "una de las pruebas citadas no se entiende",
        )


def test_cited_tests_recognizes_all_web_extensions() -> None:
    extensions = ("ts", "tsx", "js", "jsx", "mts", "cts", "mjs", "cjs")
    targets = tuple(f"web/a.{ext}::prueba {ext}" for ext in extensions)
    contract = CriteriaContract(
        criteria=tuple(_criterion(f"CA-{i}", target) for i, target in enumerate(targets))
    )
    assert cited_tests(contract) == targets


def test_markdown_and_contract_keep_web_target_title_intact() -> None:
    title = "Filtro > oculta (todo), y vuelve"
    expected = f"web/tests/e2e/chat.spec.ts::{title}"
    markdown = parse_criteria_markdown(
        "- Criterio (`CA-1`): Filtro\n"
        f"  Vehículo: new-seam-test (`{expected}`)\n"
        "  Esencial: sí\n"
    )
    assert cited_tests(markdown) == (expected,)

    terms = parse_terms(
        {
            "resultado": "algo",
            "criterios": [
                {
                    "id": "CA-2",
                    "texto": "Filtro",
                    "prueba": "new-seam-test",
                    "objetivo": expected,
                    "esencial": "sí",
                }
            ],
            "alcance": {"permitir": ["web/"]},
        }
    )
    row = terms.criteria[0]
    contract = CriteriaContract(
        criteria=(
            AcceptanceCriterion(
                row.id,
                row.text,
                VerificationVehicleKind.NEW_SEAM_TEST,
                "new-seam-test",
                None,
                row.target,
                row.essential,
            ),
        )
    )
    assert cited_tests(contract) == (expected,)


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
        "pytest -q --",
        'pytest -q "--" tests',
        "pytest -q '--rootdir=tests'",
        "pytest -q -p no:junitxml",
        "pytest -q --rootdir=tests",
        "pytest -c otro.ini",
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


def test_a_filtered_suite_does_not_prove_every_case(tmp_path) -> None:
    (tmp_path / "test_a.py").write_text(
        "import pytest\n"
        "@pytest.mark.parametrize('v', ['uno', 'dos'])\ndef test_param(v):\n    pass\n"
        "def test_uno():\n    pass\n",
        encoding="utf-8",
    )
    cited = ("test_a.py::test_param", "test_a.py::test_param[uno]", "test_a.py::test_uno")

    def outcomes(options: str) -> list[str]:
        command = f'"{sys.executable}" -m pytest {options}'
        run = subprocess.run(
            ["sh", "-c", with_report(command)], cwd=tmp_path, capture_output=True, text=True,
            env={**os.environ, "COMPASS_ARTIFACTS_DIR": str(tmp_path)},
        )
        text = (tmp_path / "criterion-tests.xml").read_text(encoding="utf-8")
        found = read_report(text, cited, complete=ran_every_case(run.stdout))
        return [item.id.partition("::")[2] for item in found if item.status == "pass"]

    assert outcomes("-q") == ["test_param", "test_param[uno]", "test_uno"]
    for partial in ("-q -k uno", "-qq"):
        assert outcomes(partial) == ["test_param[uno]", "test_uno"]


def test_the_report_is_only_asked_for_when_names_start_at_the_project(
    tmp_path, monkeypatch
) -> None:
    files = ["tests/test_a.py"]
    (tmp_path / "tests").mkdir()
    assert has_plain_report(tmp_path, "pytest -q", files)
    (tmp_path / "pyproject.toml").write_text("[tool.pytest.ini_options]\naddopts = '-q'\n")
    assert has_plain_report(tmp_path, "pytest tests", files)
    nested = tmp_path / "tests/pytest.ini"
    nested.write_text("[pytest]\n")
    assert not has_plain_report(tmp_path, "pytest -q", files)
    assert not has_plain_report(tmp_path, "pytest tests", ["test_b.py"])
    nested.unlink()
    (tmp_path / "pyproject.toml").write_text(
        "[tool.pytest.ini_options]\naddopts = '--junitxml=ci.xml'\n"
    )
    assert not has_plain_report(tmp_path, "pytest -q", files)
    (tmp_path / "pyproject.toml").unlink()
    monkeypatch.setenv("PYTEST_ADDOPTS", "-p no:junitxml")
    assert not has_plain_report(tmp_path, "pytest -q", files)


def test_a_candidate_report_is_never_followed_nor_waited_for(tmp_path) -> None:
    read = SddPipelineOrchestrator._candidate_report
    (tmp_path / "ok").write_text("hola", encoding="utf-8")
    (tmp_path / "link").symlink_to(tmp_path / "ok")
    os.mkfifo(tmp_path / "pipe")
    with (tmp_path / "huge").open("wb") as stream:
        stream.truncate(20_000_001)
    assert [read(tmp_path / n) for n in ("ok", "link", "pipe", "huge", "none")] == [
        "hola", "", "", "", "",
    ]


def test_read_web_report_maps_vitest_results_and_file_errors() -> None:
    report = {
        "testResults": [
            {
                "name": "/ruta/absoluta/web/tests/unit/A.test.tsx",
                "assertionResults": [
                    {"ancestorTitles": ["Grupo"], "title": "hace algo", "status": "passed"},
                    {"ancestorTitles": ["Grupo"], "title": "falla", "status": "failed"},
                    {"ancestorTitles": ["Grupo"], "title": "omite", "status": "skipped"},
                    {"ancestorTitles": ["Grupo"], "title": "pend", "status": "pending"},
                    {"ancestorTitles": ["Grupo"], "title": "todo", "status": "todo"},
                    {"ancestorTitles": ["Grupo"], "title": "disabled", "status": "disabled"},
                ],
            },
            {"name": "/ruta/absoluta/web/tests/unit/Broken.test.tsx", "status": "failed"},
        ]
    }
    cited = (
        "web/tests/unit/A.test.tsx::Grupo > hace algo",
        "web/tests/unit/A.test.tsx::Grupo > falla",
        "web/tests/unit/A.test.tsx::Grupo > omite",
        "web/tests/unit/A.test.tsx::Grupo > pend",
        "web/tests/unit/A.test.tsx::Grupo > todo",
        "web/tests/unit/A.test.tsx::Grupo > disabled",
        "web/tests/unit/A.test.tsx::hace algo",
        "web/tests/unit/Broken.test.tsx::Cualquiera",
        "web/tests/unit/Other.test.tsx::No está",
    )
    assert read_web_reports([json.dumps(report)], cited, ROOTS) == (
        CriterionTest(cited[0], "pass"),
        CriterionTest(cited[1], "fail"),
        CriterionTest(cited[2], "skipped"),
        CriterionTest(cited[3], "skipped"),
        CriterionTest(cited[4], "skipped"),
        CriterionTest(cited[5], "skipped"),
        CriterionTest(cited[6], "pass"),
        CriterionTest(cited[7], "error"),
    )
    assert read_web_reports(["no es json"], cited, ROOTS) is None
    assert read_web_reports(['{"otra": []}'], cited, ROOTS) is None


def test_read_web_report_rejects_ambiguous_leaf_titles() -> None:
    report = {
        "testResults": [
            {
                "name": "/ruta/absoluta/web/tests/unit/A.test.tsx",
                "assertionResults": [
                    {"ancestorTitles": ["Uno"], "title": "repite", "status": "passed"},
                    {"ancestorTitles": ["Dos"], "title": "repite", "status": "failed"},
                ],
            }
        ]
    }
    cited = (
        "web/tests/unit/A.test.tsx::Uno > repite",
        "web/tests/unit/A.test.tsx::repite",
    )
    assert read_web_reports([json.dumps(report)], cited, ROOTS) == (
        CriterionTest(cited[0], "pass"),
        CriterionTest(cited[1], "absent"),
    )


def test_web_results_never_come_from_another_test_file_or_a_retry_that_failed() -> None:
    def file(name: str, *titles: tuple[str, str]) -> dict:
        rows = [
            {"ancestorTitles": t.split(" > ")[:-1], "title": t.split(" > ")[-1], "status": s}
            for t, s in titles
        ]
        return {"name": name, "assertionResults": rows}

    data = {"testResults": [
        file("/r/legacy/web/a.test.ts", ("guarda", "passed")),
        file("/r/web/b.test.ts", ("guarda", "passed"), ("admin > guarda", "skipped")),
    ]}
    cited = ("web/a.test.ts::guarda", "web/b.test.ts::guarda", "web/b.test.ts::admin > guarda",
             "web/tests/e2e/z.spec.ts::no se ejecutó")
    # The first file and the last one are in no report of the project, so nothing is told.
    assert read_web_reports([json.dumps(data)], cited, ROOTS) == (
        CriterionTest(cited[1], "absent"), CriterionTest(cited[2], "skipped"),
    )

    empty = {"testResults": [dict(file("/r/web/a.test.ts"), status="passed")]}
    found = read_web_reports([json.dumps(empty)], cited, ROOTS)
    assert found == (CriterionTest(cited[0], "absent"),)

    # A project with its own folder names the file from another one.
    away = _playwright_report()
    away["config"]["rootDir"] = "/ruta/absoluta/web/tests/otra"
    spec = away["suites"][0]["suites"][0]
    spec["file"] = "../e2e/a.spec.ts"
    spec["specs"][1]["tests"][0].update(projectName="desktop", status="unexpected")
    target = "web/tests/e2e/a.spec.ts::solo mobile"
    texts = [json.dumps(_playwright_report()), json.dumps(away)]
    assert read_web_reports(texts, (target,), ROOTS) == (
        CriterionTest(target, "pass", "mobile"), CriterionTest(target, "fail", "desktop"),
    )

    for expected, tries, outcome in (
        ("passed", ("failed", "passed"), "pass"),
        ("passed", ("failed", "skipped"), "skipped"),
        ("failed", ("timedOut", "failed"), "skipped"),
    ):
        report = _playwright_report()
        spec = report["suites"][0]["suites"][0]["specs"][1]
        spec["tests"][0].update(
            status="flaky", expectedStatus=expected, results=[{"status": s} for s in tries]
        )
        target = "web/tests/e2e/a.spec.ts::solo mobile"
        found = read_web_reports([json.dumps(report)], (target,), ROOTS)
        assert found == (CriterionTest(target, outcome, "mobile"),)


def _playwright_report() -> dict:
    return {
        "config": {"rootDir": "/ruta/absoluta/web/tests/e2e"},
        "suites": [
            {
                "title": "a.spec.ts",
                "file": "a.spec.ts",
                "specs": [],
                "suites": [
                    {
                        "title": "Grupo",
                        "file": "a.spec.ts",
                        "specs": [
                            {
                                "title": "hace algo",
                                "tests": [
                                    {
                                        "projectName": "mobile",
                                        "status": "expected",
                                        "expectedStatus": "passed",
                                        "results": [{"status": "passed"}],
                                    },
                                    {
                                        "projectName": "desktop",
                                        "status": "unexpected",
                                        "expectedStatus": "passed",
                                        "results": [{"status": "failed"}],
                                    },
                                ],
                            },
                            {
                                "title": "solo mobile",
                                "tests": [
                                    {
                                        "projectName": "mobile",
                                        "status": "flaky",
                                        "expectedStatus": "passed",
                                        "results": [{"status": "passed"}],
                                    }
                                ],
                            },
                            {
                                "title": "omitida",
                                "tests": [
                                    {
                                        "projectName": "mobile",
                                        "status": "skipped",
                                        "expectedStatus": "skipped",
                                        "results": [{"status": "skipped"}],
                                    }
                                ],
                            },
                            {
                                "title": "fallo esperado",
                                "tests": [
                                    {
                                        "projectName": "mobile",
                                        "status": "expected",
                                        "expectedStatus": "failed",
                                        "results": [{"status": "failed"}],
                                    }
                                ],
                            },
                        ],
                    },
                    {
                        "title": "Literal",
                        "file": "a.spec.ts",
                        "specs": [
                            {
                                "title": "hace algo [mobile]",
                                "tests": [
                                    {
                                        "projectName": "mobile",
                                        "status": "unexpected",
                                        "expectedStatus": "passed",
                                        "results": [{"status": "failed"}],
                                    },
                                    {
                                        "projectName": "desktop",
                                        "status": "expected",
                                        "expectedStatus": "passed",
                                        "results": [{"status": "passed"}],
                                    },
                                ],
                            }
                        ],
                    },
                ],
            }
        ],
    }


def test_read_web_report_maps_playwright_projects_titles_and_statuses() -> None:
    text = json.dumps(_playwright_report())
    cited = (
        "web/tests/e2e/a.spec.ts::Grupo > hace algo",
        "web/tests/e2e/a.spec.ts::Grupo > hace algo [mobile]",
        "web/tests/e2e/a.spec.ts::solo mobile",
        "web/tests/e2e/a.spec.ts::omitida",
        "web/tests/e2e/a.spec.ts::fallo esperado",
        "web/tests/e2e/a.spec.ts::hace algo [mobile]",
        "web/tests/e2e/a.spec.ts::no existe",
    )
    assert read_web_reports([text], cited, ROOTS) == (
        CriterionTest(cited[0], "pass", "mobile"),
        CriterionTest(cited[0], "fail", "desktop"),
        CriterionTest(cited[1], "pass", "mobile"),
        CriterionTest(cited[2], "pass", "mobile"),
        CriterionTest(cited[3], "skipped", "mobile"),
        CriterionTest(cited[4], "skipped", "mobile"),
        CriterionTest(cited[5], "fail", "mobile"),
        CriterionTest(cited[5], "pass", "desktop"),
        CriterionTest(cited[6], "absent"),
    )


def test_several_web_reports_keep_the_worst_result_and_ignore_the_unreadable() -> None:
    def vitest(status: str) -> str:
        case = {"ancestorTitles": [], "title": "hace algo", "status": status}
        file = {"name": "/r/web/a.test.ts", "assertionResults": [case]}
        return json.dumps({"testResults": [file]})

    cited = ("web/a.test.ts::hace algo", "web/tests/e2e/a.spec.ts::solo mobile")
    playwright = json.dumps(_playwright_report())
    mobile = CriterionTest(cited[1], "pass", "mobile")
    passed, failed = vitest("passed"), vitest("failed")
    assert read_web_reports([passed, playwright], cited, ROOTS) == (
        CriterionTest(cited[0], "pass"), mobile,
    )
    assert read_web_reports([failed, passed], cited[:1], ROOTS) == (
        CriterionTest(cited[0], "fail"),
    )
    # A report cut in the middle is not read by halves.
    broken = json.loads(passed)
    broken["testResults"].append({"name": "/r/web/b.test.ts", "assertionResults": [{}]})
    assert read_web_reports([json.dumps(broken)], cited, ROOTS) is None
    assert read_web_reports([json.dumps(broken), playwright], cited, ROOTS) == (
        mobile,
    )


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


def test_criterion_tests_serialization_keeps_project_only_when_present() -> None:
    contract = CriteriaContract(
        criteria=(_criterion("CA-1", "web/tests/e2e/a.spec.ts::hace algo"),)
    )
    mobile = CriterionTest("web/tests/e2e/a.spec.ts::hace algo", "pass", "mobile")
    plain = CriterionTest(TARGET, "fail")
    evidence = _evidence(contract, (mobile, plain))
    payload = verification_evidence_to_dict(evidence)
    assert payload["criterion_tests"] == [
        {
            "id": "web/tests/e2e/a.spec.ts::hace algo",
            "status": "pass",
            "project": "mobile",
        },
        {"id": TARGET, "status": "fail"},
    ]
    restored = deserialize_verification_evidence(json.dumps(payload))
    assert restored is not None and restored.criterion_tests == (mobile, plain)
    old = dict(payload, criterion_tests=[{"id": TARGET, "status": "pass"}])
    old_restored = deserialize_verification_evidence(json.dumps(old))
    assert old_restored is not None
    assert old_restored.criterion_tests == (CriterionTest(TARGET, "pass"),)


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


def test_cited_test_missing_from_receipt_is_pending_not_absent() -> None:
    target = "tests/test_a.py::test_one, tests/test_b.py::test_two"
    contract = CriteriaContract(criteria=(_criterion("CA-1", target),))
    missing = _evidence(contract, (CriterionTest("tests/test_a.py::test_one", "pass"),))
    projection = project_criterion_evidence(missing)
    assert projection is not None
    item = projection.items[0]
    assert item.state == "pending"
    assert item.detail == "sin resultado concluyente en el informe"
    assert item.linked is False

    skipped_and_missing = _evidence(
        contract, (CriterionTest("tests/test_a.py::test_one", "skipped"),)
    )
    assert project_criterion_evidence(skipped_and_missing).items[0].state == "pending"

    absent_and_missing = _evidence(
        contract, (CriterionTest("tests/test_a.py::test_one", "absent"),)
    )
    assert project_criterion_evidence(absent_and_missing).items[0].state == "absent"

    no_report_contract = CriteriaContract(
        criteria=(_criterion("CA-2", "tests/test_a.py::test_one"),)
    )
    no_report = _evidence(no_report_contract, None)
    assert project_criterion_evidence(no_report).items[0].state == "pending"


def test_criterion_state_severity_order() -> None:
    order = ["fail", "error", "absent", "pending", "skipped", "pass"]
    assert sorted(order, key=STATUS_RANK.__getitem__, reverse=True) == order


def test_playwright_projects_count_worst_and_show_in_pr_row() -> None:
    target = "web/tests/e2e/a.spec.ts::Grupo > hace algo"
    contract = CriteriaContract(criteria=(_criterion("CA-1", target),))
    evidence = _evidence(
        contract,
        (
            CriterionTest(target, "pass", "mobile"),
            CriterionTest(target, "fail", "desktop"),
        ),
    )
    projection = project_criterion_evidence(evidence)
    assert projection is not None
    assert projection.items[0].state == "fail"
    assert projection.items[0].linked is True
    row = _result_row(format_pr_evidence_markdown(evidence), "CA-1")
    assert "mobile: PASS, desktop: FAIL" in row

    one = _evidence(contract, (CriterionTest(target, "pass", "mobile"),))
    one_row = _result_row(format_pr_evidence_markdown(one), "CA-1")
    assert "mobile: PASS" in one_row
    assert "desktop" not in one_row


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
    criterion_target: str = "test_app.py::test_ok",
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
                    f"  Vehículo: new-seam-test (`{criterion_target}`)\n"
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


def test_real_web_report_shows_both_playwright_projects(tmp_path, monkeypatch) -> None:
    target = "web/tests/e2e/a.spec.ts::Grupo > hace algo"
    script = tmp_path / "write_web_report.py"
    script.write_text(
        "import os\n"
        "from pathlib import Path\n"
        "Path(os.environ['COMPASS_ARTIFACTS_DIR'], 'criterion-tests-playwright.json')"
        f".write_text({json.dumps(json.dumps(_playwright_report()))}"
        ".replace('/ruta/absoluta', os.getcwd()), encoding='utf-8')\n",
        encoding="utf-8",
    )
    test_cmd = f'"{sys.executable}" "{script}"'
    evidence, seen_commands, _runs = _run_real_flow(
        tmp_path,
        monkeypatch,
        test_body="def test_ok() -> None:\n    assert ok()\n",
        test_cmd=test_cmd,
        criterion_target=target,
    )
    assert evidence.criterion_tests == (
        CriterionTest(target, "pass", "mobile"),
        CriterionTest(target, "fail", "desktop"),
    )
    assert evidence.checks[0].command == test_cmd
    assert seen_commands == [test_cmd]
    row = _result_row(format_pr_evidence_markdown(evidence), "CA-1")
    assert "mobile: PASS, desktop: FAIL" in row


def test_real_web_target_without_report_stays_pending(tmp_path, monkeypatch) -> None:
    target = "web/tests/e2e/a.spec.ts::Grupo > hace algo"
    command = f'"{sys.executable}" -c "pass"'
    evidence, seen_commands, _runs = _run_real_flow(
        tmp_path,
        monkeypatch,
        test_body="def test_ok() -> None:\n    assert ok()\n",
        test_cmd=command,
        criterion_target=target,
    )
    assert evidence.criterion_tests is None
    assert seen_commands == [command]
    pr = format_pr_evidence_markdown(evidence)
    assert "no hay resultados individuales registrados" in pr.lower()


def test_non_pytest_test_cmd_is_left_unchanged(tmp_path, monkeypatch) -> None:
    command = "python3 -B -c 'import test_app; test_app.test_ok()'"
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


def test_pytest_end_of_options_runs_original_command_once(tmp_path, monkeypatch) -> None:
    command = f"{REAL_PYTEST} --"
    evidence, seen, runs = _run_real_flow(
        tmp_path,
        monkeypatch,
        test_cmd=command,
        test_body=(
            "def test_ok() -> None:\n"
            "    with RUNS.open('a', encoding='utf-8') as stream:\n"
            "        stream.write('run\\n')\n"
            "    assert ok()\n"
        ),
    )
    assert seen == [command]
    assert runs.read_text(encoding="utf-8").splitlines() == ["run"]
    assert evidence.all_checks_passed and evidence.criterion_tests is None
    assert evidence.checks[0].command == command


def test_with_report_and_read_report_support_xdist_loadfile() -> None:
    command = "PYTHONPATH=src pytest -q -n 2 --dist loadfile"
    expected_suffix = (
        ' --junitxml="${COMPASS_ARTIFACTS_DIR:-/tmp}/criterion-tests.xml"'
        " -o junit_family=xunit1"
    )
    assert with_report(command) == f"{command}{expected_suffix}"
    xml = (
        "<testsuite>"
        '<testcase classname="tests.test_app" name="test_ok"/>'
        '<testcase classname="tests.test_app" name="test_skip"><skipped/></testcase>'
        '<testcase classname="tests.test_app" name="test_p[a]"/>'
        '<testcase classname="tests.test_app" name="test_p[b]"><failure/></testcase>'
        "</testsuite>"
    )
    assert read_report(
        xml,
        (
            "tests/test_app.py::test_ok",
            "tests/test_app.py::test_skip",
            "tests/test_app.py::test_p",
        ),
        complete=True,
    ) == (
        CriterionTest("tests/test_app.py::test_ok", "pass"),
        CriterionTest("tests/test_app.py::test_skip", "skipped"),
        CriterionTest("tests/test_app.py::test_p", "fail"),
    )
    assert read_report(
        '<testsuite><testcase classname="tests.test_app" name="test_p[a]"/></testsuite>',
        ("tests/test_app.py::test_p", "tests/test_app.py::test_p[a]"),
        complete=False,
    ) == (CriterionTest("tests/test_app.py::test_p[a]", "pass"),)


@pytest.mark.parametrize(
    ("stdout", "command", "expected"),
    [
        (
            "2722 passed, 103 skipped in 560.35s (0:09:20)\n",
            "PYTHONPATH=src pytest -q -n 2 --dist loadfile",
            True,
        ),
        (
            "2720 passed, 2 deselected in 10.0s\n",
            "PYTHONPATH=src pytest -q -n 2 --dist loadfile",
            False,
        ),
        (
            "!!! Interrupted: 1 error during collection !!!\n1 error in 0.2s\n",
            "pytest -q -n 2 --dist loadfile",
            False,
        ),
        ("1 passed in 0.3s\n", "pytest -q -n 2 --dist loadfile -k uno", False),
        ("1 passed in 0.3s\n", "pytest -q -n 2 --dist loadfile -m fast", False),
        ("1 passed in 0.3s\n", "pytest -q -n 2 --dist loadfile -x", False),
        ("1 passed in 0.3s\n", "pytest -q -n 2 --dist loadfile --maxfail=1", False),
        ("1 passed in 0.3s\n", "pytest -q -n 2 --dist loadfile --lf", False),
        ("1 passed in 0.3s\n", "pytest -q -n 2 --dist loadfile --deselect t.py::test_b", False),
        ("1 passed in 0.3s\n", "pytest -qn2 -k loadfile", False),
        ("1 passed in 0.3s\n", "pytest -q -n 2 --dist loadfile tests/test_a.py::test_p[a]", False),
        ("1 passed in 0.3s\n", "pytest -q -n 2 --dist loadfile @args.txt", False),
        ("1 passed in 0.3s\n", "pytest -q -n 2 --dist loadfile -c custom.ini", False),
        ("1 passed in 0.3s\n", "pytest -q -n 2 --dist loadfile -n", False),
    ],
)
def test_ran_every_case_rejects_xdist_filters_and_cuts(
    monkeypatch, stdout, command, expected
) -> None:
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    assert ran_every_case(stdout, command) is expected


def test_ran_every_case_rejects_filter_in_pytest_addopts(monkeypatch) -> None:
    monkeypatch.setenv("PYTEST_ADDOPTS", "-k uno")
    assert (
        ran_every_case(
            "1 passed in 0.3s\n", "PYTHONPATH=src pytest -q -n 2 --dist loadfile"
        )
        is False
    )
