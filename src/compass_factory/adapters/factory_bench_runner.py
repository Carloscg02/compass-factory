"""Run frozen cases in disposable copies, without network, providers or real queues."""

from __future__ import annotations

import io
import json
import shutil
import subprocess
import sys
import tarfile
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from compass_factory.core.factory_bench import (
    build_report,
    frozen_results,
    judge_case,
    summarize_history,
    validate_case,
    validate_history,
)

BENCH_DIR = Path("evals") / "factory-bench"
_PACKAGE = Path("src") / "compass_factory"
_TIMEOUT_SEC = 60


class BenchError(ValueError):
    """The bench cannot be prepared. Never confused with a rule that fails."""


def _export(repo: Path, revision: str, target: Path) -> bool:
    """Extract the rules of one revision. False when this clone does not have it."""
    if revision.startswith("-"):
        raise BenchError("Versión no válida.")
    try:
        result = subprocess.run(
            ["git", "-C", str(repo), "archive", "--format=tar", f"{revision}^{{commit}}", "--",
             _PACKAGE.as_posix()],
            capture_output=True,
            check=False,
        )
    except OSError as exc:
        raise BenchError("No se puede ejecutar Git.") from exc
    if result.returncode:
        return False
    with tarfile.open(fileobj=io.BytesIO(result.stdout)) as archive:
        archive.extractall(target, filter="data")
    return True


def _copy(checkout: Path, target: Path) -> Path:
    if not (checkout / _PACKAGE).is_dir():
        raise BenchError(f"No hay reglas en {checkout / _PACKAGE}.")
    shutil.copytree(
        checkout / _PACKAGE,
        target / _PACKAGE,
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    return target


def _probe(bench: Path, probe: Path, rules: Path, checks: list[dict], fault: bool) -> dict:
    """Send inputs only. Expected results stay on this side of the process."""
    payload = json.dumps([{"id": check["id"], "input": check["input"]} for check in checks])
    with TemporaryDirectory(prefix="factory-bench-") as sandbox:
        try:
            result = subprocess.run(
                [
                    sys.executable, "-I", "-B", str(bench / "harness.py"), str(probe),
                    str(rules / "src"), "fault" if fault else "rules",
                ],
                input=payload,
                capture_output=True,
                text=True,
                encoding="utf-8",
                cwd=sandbox,
                env={"HOME": sandbox, "TMPDIR": sandbox, "PATH": "/usr/bin:/bin"},
                timeout=_TIMEOUT_SEC,
                check=False,
            )
            data = json.loads(result.stdout) if result.returncode == 0 else None
        except (subprocess.TimeoutExpired, ValueError):
            data = None
    if not isinstance(data, dict):
        return {check["id"]: {"error": "probe did not finish"} for check in checks}
    return data


def _load(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise BenchError(f"No se puede leer {path}.") from exc


def run_bench(repo: Path, candidate: Path | None = None, baseline: str | None = None) -> dict:
    """Judge the rules of a checkout with the frozen cases of a trusted one."""
    repo = repo.resolve()
    bench = repo / BENCH_DIR
    # Folders, not files: a case that lost its definition must not disappear in silence.
    folders = sorted(
        path for path in (bench / "cases").glob("*")
        if path.is_dir() and path.name != "__pycache__"
    )
    if not folders:
        raise BenchError(f"No hay casos en {bench / 'cases'}.")
    try:
        cases = [validate_case(path.name, _load(path / "case.json")) for path in folders]
        history = validate_history(_load(bench / "history" / "diffs.json"))
    except ValueError as exc:
        raise BenchError(str(exc)) from exc

    durations, absent, judged = {}, [], []
    with TemporaryDirectory(prefix="factory-bench-rules-") as folder:
        root = Path(folder)
        healthy = _copy((candidate or repo).resolve(), root / "candidate")
        exported: dict[str, Path | None] = {}

        def base_rules(revision: str) -> Path | None:
            if revision not in exported:
                target = root / f"base-{len(exported)}"
                if baseline and Path(baseline).is_dir():
                    exported[revision] = _copy(Path(baseline).resolve(), target)
                else:
                    exported[revision] = target if _export(repo, revision, target) else None
                if baseline and exported[revision] is None:
                    raise BenchError(f"No existe la versión base {baseline}.")
            return exported[revision]

        for case in cases:
            started = time.monotonic()
            probe, checks = bench / "cases" / case["id"] / "probe.py", case["checks"]
            rules = base_rules(baseline or case["base_version"])
            if rules is None:
                absent.append(case["base_version"])
                before = frozen_results(case)
            else:
                before = _probe(bench, probe, rules, checks, False)
            after = _probe(bench, probe, healthy, checks, False)
            broken = _copy(healthy, root / f"fault-{case['id']}")
            faulty = _probe(bench, probe, broken, checks, True)
            judged.append(judge_case(case, before, after, faulty))
            durations[case["id"]] = round(time.monotonic() - started, 3)

        started = time.monotonic()
        probe = bench / "history" / "probe.py"
        checks = [{"id": c["revision"], "input": {"files": c["files"]}} for c in history["changes"]]
        after = _probe(bench, probe, healthy, checks, False)
        rules = base_rules(baseline or history["base_version"])
        if rules is None:
            absent.append(history["base_version"])
        before = _probe(bench, probe, rules, checks, False) if rules else None
        summary = summarize_history(history, before, after)
        durations["history"] = round(time.monotonic() - started, 3)

    report = build_report(judged, summary)
    return dict(
        report,
        baseline=baseline or "per-case",
        frozen_baselines=sorted(set(absent)),
        duration_sec=durations,
    )
