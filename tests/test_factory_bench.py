"""Spec 39: frozen real cases judge two versions of the rules. No inference or network."""

from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path

import pytest
from typer.testing import CliRunner

from compass_factory.adapters.factory_bench_runner import BenchError, _probe, run_bench
from compass_factory.cli import app
from compass_factory.core.factory_bench import build_report, judge_case, validate_case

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
        "audit-with-extra-checks",
        "failure-already-on-base",
        "frontend-checks-omitted",
        "incremental-review",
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


BROKEN = [
    (
        "audit-with-extra-checks",
        "core/audit_findings.py",
        'if discarded and verdict != "REQUEST_CHANGES":', "if discarded:",
    ),
    (
        "failure-already-on-base",
        "core/base_failure.py", "        shared += [test for test in tests if test in known]\n", "",
    ),
    (  # The candidate judged against itself.
        "failure-already-on-base",
        "core/base_failure.py", "base = run(base_root, command)", "base = run(root, command)",
    ),
    (  # The right number of failures, and the wrong ones.
        "failure-already-on-base",
        "core/base_failure.py",
        "shared += [test for test in tests if test in known]", "shared += tests[: len(known)][::-1]"
        "\n        shared = ([*tests[1:]] if 0 < len(known) < len(tests) else shared)",
    ),
    (
        "quota-hard-vs-transient",
        "core/quota.py", "    return bool(HARD_QUOTA_SIGNAL_RE.search(text))", "    return False",
    ),
    (
        "review-loop-3-2",
        "core/review_breaker.py", "    if not reasons:\n        return None", "    return None",
    ),
    (
        "risk-by-size",
        "core/risk_gate.py", "if _matches_protected_path(file_path, pattern):", "if False:",
    ),
]


@pytest.mark.parametrize(("case_id", "name", "old", "new"), BROKEN)
def test_regression_in_the_candidate_fails_only_its_case(clone, case_id, name, old, new):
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
        "import socket; socket.gethostbyname('localhost')",
        "import socket; socket.socket(socket.AF_INET, socket.SOCK_DGRAM)",
        "import multiprocessing as m; m.get_context('spawn').Process(target=print).start()",
        "import sqlite3; sqlite3.connect('OUT/new.db')",
        "import sqlite3; sqlite3.connect('file:OUT/queue.db', uri=True)",
        "import sqlite3; sqlite3.connect('file://OUT/queue.db?mode=ro', uri=True)",
        "import sqlite3; sqlite3.connect('in.db').execute(\"ATTACH 'OUT/queue.db' AS q\")",
        "from sqlite3 import dbapi2 as d; d.connect('in').execute(\"ATTACH 'OUT/queue.db' AS q\")",
        "open('OUT/new.txt', 'w')",
        "import os; os.mkdir('OUT/new')",
        "import os; open('in', 'w').close(); os.replace('in', 'OUT/new')",
        "import os; os.replace('OUT/queue.db', 'in')",
        "import shutil; open('in', 'w').close(); shutil.move('in', 'OUT/new')",
        "import shutil; shutil.rmtree('OUT')",
        "import os; open('in', 'w').close(); os.link('in', 'OUT/new')",
        "import os; os.symlink('in', 'OUT/new')",
        "import os; os.truncate('OUT/queue.db', 0)",
        "import os; os.chmod('OUT/queue.db', 0)",
        "import os; os.utime('OUT/queue.db', (0, 0))",
    ],
)
def test_rules_cannot_leave_the_sandbox_even_when_they_hide_it(tmp_path, action):
    outside = tmp_path / "outside"
    outside.mkdir()
    queue = outside / "queue.db"
    with closing(sqlite3.connect(queue)) as db, db:
        db.execute("CREATE TABLE tasks (id)")
    before = queue.read_bytes(), queue.stat().st_mtime_ns, queue.stat().st_mode
    action = action.replace("OUT", str(outside))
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
    assert list(outside.iterdir()) == [queue]
    assert (queue.read_bytes(), queue.stat().st_mtime_ns, queue.stat().st_mode) == before


def test_rules_can_use_files_and_a_queue_inside_the_sandbox(tmp_path):
    probe = tmp_path / "probe.py"
    probe.write_text(
        "import os, shutil\n"
        "from pathlib import Path\n"
        "def observe(data):\n"
        "    from compass_factory.adapters.sqlite_store import SqliteTaskStore\n"
        "    os.mkdir('a'); open('a/f', 'w').close(); os.replace('a/f', 'g'); shutil.rmtree('a')\n"
        "    store = SqliteTaskStore(Path('q.db').absolute()); store.initialize()\n"
        "    return str(store.delivery_records())\n"
    )
    result = _probe(BENCH, probe, ROOT, [{"id": "x", "input": {}}], False)
    assert result["x"] == {"observed": "[]"}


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


def test_broken_check_is_never_a_pass_even_when_pending_or_only_in_the_base():
    healthy = {"bad": {"observed": "stop"}, "good": {"observed": "go"}}
    fault = {"bad": {"observed": "stop"}, "good": {"observed": "stop"}}
    checks = [
        dict(id="bad", kind="defect", expected="stop", pending="later"),
        dict(id="good", kind="valid", expected="go"),
    ]
    case = dict(id="case", title="Case", checks=checks)
    for broken in ({"error": "boom"}, {"error": "denied subprocess.Popen"}, {}):
        for before in ({"observed": "go"}, {"observed": "stop"}):
            result = judge_case(case, {**healthy, "bad": before}, {**healthy, "bad": broken}, fault)
            assert result["status"] == "inconclusive"
        result = judge_case(case, {**healthy, "bad": broken}, healthy, fault)
        assert (result["status"], result["baseline_inconclusive"]) == ("inconclusive", 1)
    # A rule that the base did not have yet is a legitimate difference.
    result = judge_case(case, {**healthy, "bad": {"absent": True}}, healthy, fault)
    assert result["status"] == "pass"


@pytest.mark.parametrize(
    ("before", "after", "status"),
    [
        ({"observed": "stop"}, {"absent": True}, "fail"),
        ({"observed": "go"}, {"absent": True}, "fail"),
        ({"absent": True}, {"absent": True}, "pending"),
        ({"absent": True}, {"observed": "go"}, "pending"),
        ({"absent": True}, {"observed": "stop"}, "pass"),
    ],
)
def test_pending_check_may_lack_its_rule_only_when_the_base_lacks_it_too(before, after, status):
    good = {"good": {"observed": "go"}}
    checks = [
        dict(id="bad", kind="defect", expected="stop", pending="later"),
        dict(id="good", kind="valid", expected="go"),
    ]
    case = dict(id="case", title="Case", checks=checks)
    fault = {"bad": {"observed": "stop"}, "good": {"observed": "stop"}}
    result = judge_case(case, {**good, "bad": before}, {**good, "bad": after}, fault)
    assert (result["status"], result["inconclusive"]) == (status, 0)


@pytest.mark.parametrize(
    "missing", ["core.missing import x", "core.models import RenamedPolicy"]
)
def test_broken_import_in_a_pending_check_never_ends_in_success(clone, missing):
    path = clone / "src" / "compass_factory" / "core" / "risk_gate.py"
    text = path.read_text(encoding="utf-8")
    start = '    """Classify a changeset as LOW_RISK or HIGH_RISK without I/O."""\n'
    broken = (
        "    if any(p.endswith('.sql') for p in changed_files):\n"
        f"        from compass_factory.{missing}\n"
    )
    path.write_text(text.replace(start, start + broken), encoding="utf-8")
    args = ["bench", "--repo", str(ROOT), "--candidate", str(clone), "--baseline", str(ROOT)]
    assert CliRunner().invoke(app, args).exit_code == 1


@pytest.mark.parametrize("broken", ["candidate", "baseline"])
def test_rule_that_crashes_never_ends_in_success(clone, broken):
    path = clone / "src" / "compass_factory" / "core" / "risk_gate.py"
    text = path.read_text(encoding="utf-8")
    start = '    """Classify a changeset as LOW_RISK or HIGH_RISK without I/O."""\n'
    assert start in text
    crash = "    if any(p.endswith('.sql') for p in changed_files):\n        open('missing')\n"
    path.write_text(text.replace(start, start + crash), encoding="utf-8")
    sides = {"candidate": ROOT, "baseline": ROOT, broken: clone}
    args = ["bench", "--repo", str(ROOT), "--json"]
    args += ["--candidate", str(sides["candidate"]), "--baseline", str(sides["baseline"])]
    results = [CliRunner().invoke(app, args) for _ in range(2)]
    assert [result.exit_code for result in results] == [2, 2]
    first, second = (json.loads(result.stdout) for result in results)
    assert first["digest"] == second["digest"]


def test_digest_covers_the_inputs():
    case = load("quota-hard-vs-transient")
    results = {check["id"]: {"observed": check["expected"]} for check in case["checks"]}
    history = dict(changes=1, baseline=None, candidate=dict(inconclusive=0))
    digests = set()
    for text in ("one", "two"):
        case["checks"][0]["input"]["stderr"] = text
        judged_case = judge_case(dict(case, id="quota"), results, results, {})
        digests.add(build_report([judged_case], history)["digest"])
    assert len(digests) == 2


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


def _edit(path: Path, change) -> None:
    data = json.loads(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(json.dumps(data), encoding="utf-8")


@pytest.mark.parametrize(
    "damage",
    [
        lambda bench: (bench / "cases/queue-dependencies/case.json").unlink(),
        lambda bench: (bench / "history/diffs.json").unlink(),
        lambda bench: (bench / "history/diffs.json").write_text("[]"),
        lambda bench: _edit(bench / "history/diffs.json", lambda d: d["changes"].clear()),
        lambda bench: _edit(bench / "history/diffs.json", lambda d: d.pop("changes")),
        lambda bench: _edit(
            bench / "cases/queue-dependencies/case.json", lambda d: d["checks"][0].update(id=[])
        ),
        lambda bench: _edit(
            bench / "cases/queue-dependencies/case.json", lambda d: d["checks"][0].update(kind=[])
        ),
    ],
)
def test_damaged_bench_is_a_preparation_error(clone, damage):
    damage(clone / "evals" / "factory-bench")
    result = CliRunner().invoke(app, ["bench", "--repo", str(clone)])
    assert result.exit_code == 2 and "Error" in result.output


def test_missing_git_is_a_preparation_error(monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(BenchError, match="Git"):
        run_bench(ROOT)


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
