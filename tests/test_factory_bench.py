"""Spec 39: frozen real cases judge two versions of the rules. No inference or network."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from compass_factory.adapters.factory_bench_runner import BenchError, _probe, run_bench
from compass_factory.cli import app
from compass_factory.core.factory_bench import judge_case, validate_case

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "evals" / "factory-bench"
CASES = sorted(path.parent.name for path in BENCH.glob("cases/*/case.json"))


def load(case_id: str) -> dict:
    return json.loads((BENCH / "cases" / case_id / "case.json").read_text(encoding="utf-8"))


@pytest.fixture
def clone(tmp_path: Path) -> Path:
    """A checkout with the working files and no history, as an archive download would be."""
    target = tmp_path / "clone"
    ignore = shutil.ignore_patterns("__pycache__")
    shutil.copytree(ROOT / "src", target / "src", ignore=ignore)
    shutil.copytree(BENCH, target / "evals" / "factory-bench", ignore=ignore)
    return target


@pytest.fixture(scope="module")
def report() -> dict:
    return run_bench(ROOT)


def by_id(report: dict) -> dict:
    return {case["id"]: case for case in report["cases"]}


def test_real_cases_pass_and_every_control_is_detected(report):
    cases = by_id(report)
    assert set(cases) == {
        "frontend-checks-omitted",
        "pwa-without-javascript",
        "queue-dependencies",
        "quota-hard-vs-transient",
        "review-loop-3-2",
        "risk-by-size",
    }
    assert {case["status"] for case in cases.values()} == {"pass", "pending"}
    assert cases["risk-by-size"]["status"] == report["status"] == "pending"
    assert all(case["control_detected"] for case in cases.values())
    assert not any(case["regressions"] for case in cases.values())
    assert set(report["duration_sec"]) == {*cases, "history"}


def test_pending_policy_stays_visible_without_blocking(report):
    risk = by_id(report)["risk-by-size"]
    waiting = {row["id"]: row["candidate"]["outcome"] for row in risk["checks"] if row["pending"]}
    assert waiting == {
        "cambio-de-401-lineas": "wrong_block",
        "1500-lineas-de-tests-nuevos": "wrong_block",
        "migracion-de-una-linea": "missed",
    }


def test_same_input_gives_the_same_verdict(report):
    again = run_bench(ROOT)
    assert again["digest"] == report["digest"]
    assert again["cases"] == report["cases"] and again["history"] == report["history"]


@pytest.mark.parametrize("case_id", CASES)
def test_origin_evidence_exists_and_frozen_base_matches_history(case_id, report):
    case = load(case_id)
    assert all((ROOT / path).exists() for path in case["evidence"])
    if case["base_version"] in report["frozen_baselines"]:
        pytest.skip("this clone does not have the base revision")
    frozen = {check["id"]: check["frozen"] for check in case["checks"]}
    live = {row["id"]: row["baseline"].get("observed") for row in by_id(report)[case_id]["checks"]}
    assert live == frozen


def test_clone_without_history_uses_frozen_bases_and_says_so(clone):
    result = CliRunner().invoke(app, ["bench", "--repo", str(clone), "--json"])
    assert result.exit_code == 0, result.output
    report = json.loads(result.stdout)
    assert report["status"] == "pending"
    assert report["frozen_baselines"] == sorted({load(name)["base_version"] for name in CASES})
    assert report["history"]["baseline"] is None and report["history"]["changed"] is None
    assert by_id(report)["quota-hard-vs-transient"]["detected"] == dict(baseline=0, candidate=2)


BROKEN = {
    "quota-hard-vs-transient": (
        "core/quota.py", "    return bool(HARD_QUOTA_SIGNAL_RE.search(text))", "    return False",
    ),
    "review-loop-3-2": (
        "core/review_breaker.py", "    if not reasons:\n        return None", "    return None",
    ),
    "risk-by-size": (
        "core/risk_gate.py", "if _matches_protected_path(file_path, pattern):", "if False:",
    ),
}


@pytest.mark.parametrize("case_id", BROKEN)
def test_regression_in_the_candidate_fails_only_its_case(clone, case_id):
    name, old, new = BROKEN[case_id]
    path = clone / "src" / "compass_factory" / name
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new), encoding="utf-8")
    before = path.read_bytes()

    result = CliRunner().invoke(
        app,
        ["bench", "--repo", str(ROOT), "--candidate", str(clone), "--baseline", str(ROOT)],
    )
    assert result.exit_code == 1, result.output
    assert result.stdout.startswith("FALLO")
    assert f"FALLO {case_id}" in result.stdout and result.stdout.count("FALLO ") == 2
    assert path.read_bytes() == before


def test_missing_rule_in_the_candidate_is_a_failure(clone):
    (clone / "src" / "compass_factory" / "core" / "acceptance.py").unlink()
    report = run_bench(ROOT, clone, str(ROOT))
    case = by_id(report)["pwa-without-javascript"]
    assert (report["status"], case["status"], case["regressions"]) == ("fail", "fail", 3)


@pytest.mark.parametrize(
    "action",
    [
        "import socket; socket.create_connection(('127.0.0.1', 9))",
        "import subprocess; subprocess.run(['true'])",
        "import sqlite3; sqlite3.connect('/tmp/factory-bench-outside.db')",
        "open('/tmp/factory-bench-outside.txt', 'w')",
        "import os; os.mkdir('/tmp/factory-bench-outside')",
    ],
)
def test_rules_cannot_leave_the_sandbox_even_when_they_hide_it(tmp_path, action):
    probe = tmp_path / "probe.py"
    probe.write_text(
        "def observe(data):\n"
        "    import compass_factory\n"
        "    try:\n"
        f"        exec({action!r})\n"
        "    except Exception:\n"
        "        pass\n"
        "    return 'ok'\n"
    )
    result = _probe(BENCH, probe, ROOT, [{"id": "x", "input": {}}], False)
    assert "denied" in result["x"]["error"]
    assert not list(Path("/tmp").glob("factory-bench-outside*"))


def test_probe_gets_no_credentials_and_never_the_expected_result(tmp_path, monkeypatch):
    monkeypatch.setenv("SOME_API_KEY", "not-a-real-key")
    probe = tmp_path / "probe.py"
    probe.write_text(
        "import os\n"
        "def observe(data):\n"
        "    import compass_factory\n"
        "    return ' '.join(sorted([*os.environ, *data]))\n"
    )
    check = {"id": "x", "input": {"given": 1}, "expected": "secret", "frozen": "secret"}
    seen = _probe(BENCH, probe, ROOT, [check], False)["x"]["observed"].split()
    assert set(seen) - {"LC_CTYPE"} == {"HOME", "PATH", "TMPDIR", "given"}


def judged(candidate: dict, faulty: dict | None = None, pending: str | None = None) -> dict:
    case = dict(
        id="case",
        title="Case",
        checks=[
            dict(id="bad", kind="defect", expected="stop", pending=pending),
            dict(id="good", kind="valid", expected="go"),
        ],
    )
    healthy = {"bad": {"observed": "stop"}, "good": {"observed": "go"}}
    fault = faulty or {"bad": {"observed": "stop"}, "good": {"observed": "stop"}}
    return judge_case(case, healthy, {**healthy, **candidate}, fault)


def test_verdict_separates_misses_wrong_blocks_and_doubt():
    assert judged({})["status"] == "pass"
    missed = judged({"bad": {"observed": "go"}})
    assert (missed["status"], missed["regressions"], missed["wrong_blocks"]) == ("fail", 1, 0)
    blocked = judged({"good": {"observed": "stop"}})
    assert (blocked["status"], blocked["wrong_blocks"]) == ("fail", 1)
    doubt = judged({"bad": {"error": "boom"}})
    assert (doubt["status"], doubt["inconclusive"], doubt["regressions"]) == ("inconclusive", 1, 0)
    assert judged({"bad": {}})["status"] == "inconclusive"


def test_pending_never_hides_a_regression():
    assert judged({"bad": {"observed": "go"}}, pending="later")["status"] == "fail"


def test_case_whose_control_is_not_detected_proves_nothing():
    healthy = {"bad": {"observed": "stop"}, "good": {"observed": "go"}}
    assert judged({}, faulty=healthy)["status"] == "inconclusive"
    crashed = {"bad": {"error": "x"}, "good": {"error": "x"}}
    assert judged({}, faulty=crashed)["status"] == "inconclusive"


@pytest.mark.parametrize("missing", ["origin", "base_version", "fault", "evidence", "checks"])
def test_incomplete_case_is_rejected(missing):
    case = load("quota-hard-vs-transient")
    del case[missing]
    with pytest.raises(ValueError):
        validate_case("quota", case)


def test_case_needs_an_enforced_defect_and_an_enforced_valid_control():
    case = load("quota-hard-vs-transient")
    for check in case["checks"]:
        if check["kind"] == "valid":
            check["pending"] = "later"
    with pytest.raises(ValueError, match="valid"):
        validate_case("quota", case)


def test_unknown_baseline_or_missing_cases_is_not_a_verdict(clone, tmp_path):
    for args in (["--repo", str(tmp_path)], ["--repo", str(clone), "--baseline", "no-such-rev"]):
        result = CliRunner().invoke(app, ["bench", *args])
        assert result.exit_code == 2 and "Error" in result.output
    with pytest.raises(BenchError):
        run_bench(ROOT, baseline="--output=/tmp/x")


def test_history_is_described_and_never_used_as_truth(report):
    history = report["history"]
    recorded = json.loads((BENCH / "history" / "diffs.json").read_text(encoding="utf-8"))
    assert history["changes"] == len(recorded["changes"]) == 30
    assert history["truth"] is None and len(history["absent"]) == 3
    side = history["candidate"]
    assert sum(side["decisions"].values()) == 30 and side["inconclusive"] == 0


def test_history_reports_decisions_that_a_new_policy_changes(clone):
    path = clone / "src" / "compass_factory" / "core" / "models.py"
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace("max_diff_lines: int = 400", "max_diff_lines: int = 10**6"))
    report = run_bench(ROOT, clone, str(ROOT))
    changed = report["history"]["changed"]
    assert changed and all("max_diff_lines" in row["baseline"]["reasons"] for row in changed)
    # Decisions that differ are information. They do not fail the bench by themselves.
    assert report["status"] in {"pass", "pending"}


def test_history_can_be_collected_again(report, tmp_path):
    recorded = json.loads((BENCH / "history" / "diffs.json").read_text(encoding="utf-8"))
    change = recorded["changes"][-1]
    known = subprocess.run(
        ["git", "-C", str(ROOT), "cat-file", "-e", f"{change['revision']}~1"], capture_output=True
    )
    if known.returncode:
        pytest.skip("this clone does not have the recorded revisions")
    script = str(BENCH / "history" / "collect.py")
    out = subprocess.run(
        ["python3", script, change["revision"], change["revision"]],
        cwd=ROOT, check=True, capture_output=True, text=True,
    ).stdout
    assert json.loads(out)["changes"] == [change]
