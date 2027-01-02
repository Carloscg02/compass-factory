"""Pure helpers for test results cited by acceptance criteria."""

from __future__ import annotations

import json
import os
import re
import shlex
import xml.etree.ElementTree as ET
from collections.abc import Collection, Iterator, Sequence
from itertools import pairwise
from posixpath import normpath

from compass_factory.core.models import CriteriaContract, CriterionTest, VerificationVehicleKind

_WEB_EXTENSIONS = r"(?:tsx|ts|jsx|js|mts|cts|mjs|cjs)"
_TEST_ID_RE = re.compile(
    r"(?<![\w./-])(?:\./)*[\w.-]+(?:/[\w.-]+)*\.py::"
    # Read whole or not at all: half a name could be the name of another test.
    r"(?>[^\W\d]\w*(?:::[^\W\d]\w*)*)"
    r"(?:\[[^\n]*?\])?(?=[\s,;)'\"]|[.:](?!\S)|$)"
)
_WEB_PREFIX_RE = re.compile(
    rf"(?<![\w./-])(?:\./)*[\w.-]+(?:/[\w.-]+)*\.{_WEB_EXTENSIONS}::"
)
_ANY_PREFIX_RE = re.compile(rf"(?<![\w./-])[\w./-]+\.(?:py|{_WEB_EXTENSIONS})::")
_SUMMARY_RE = re.compile(r"^.*\b\d+ \w+.* in \d+[.\d]*s.*$", re.M)
_CUT_SHORT_RE = re.compile(r"^!{3,} .* !{3,}$", re.M)
_BACKTICK_SPAN_RE = re.compile(r"`([^`\n]+)`")
_PROJECT_SUFFIX_RE = re.compile(r"^(.*?)\s*\[([^\[\]]+)\]\s*$")
_CITED_KINDS = frozenset(
    {VerificationVehicleKind.EXISTING_TEST, VerificationVehicleKind.NEW_SEAM_TEST}
)
STATUS_RANK = {"pass": 0, "skipped": 1, "pending": 2, "absent": 3, "error": 4, "fail": 5}
# Absolute path, titles from the outermost group, project and outcome.
WebCase = tuple[str, tuple[str, ...] | None, str, str]
_VITEST_STATUS = {
    "passed": "pass",
    "failed": "fail",
    "skipped": "skipped",
    "pending": "skipped",
    "todo": "skipped",
    "disabled": "skipped",
}


def _clean_identifier(raw: str) -> str:
    cleaned = raw.replace("`", "").strip()
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned


def _web_citations(text: str) -> list[str]:
    """Titles have spaces and commas, so each one ends at its backtick or at the next citation."""
    if "`" in text:
        spans = _BACKTICK_SPAN_RE.findall(text)
        return [s.strip() for s in spans if _WEB_PREFIX_RE.match(s.strip())]
    starts = [
        match.start()
        for match in _ANY_PREFIX_RE.finditer(text)
        if not text[: match.start()].strip() or text[: match.start()].rstrip()[-1] in ",;"
    ]
    parts = [text[a:b].strip().rstrip(",;") for a, b in pairwise([*starts, len(text)])]
    return [part for part in parts if _WEB_PREFIX_RE.match(part)]


def _citations(text: str) -> list[str]:
    return [*_TEST_ID_RE.findall(text.replace("`", " ")), *_web_citations(text)]


def cited_tests(contract: CriteriaContract) -> tuple[str, ...]:
    """Test identifiers cited by existing-test and new-seam-test criteria."""
    found: list[str] = []
    for criterion in contract.criteria:
        if criterion.vehicle_kind not in _CITED_KINDS:
            continue
        if criterion.target_literal:
            if "::" in criterion.target and criterion.target not in found:
                found.append(criterion.target)
            continue
        for cleaned in map(_clean_identifier, _citations(criterion.target)):
            if cleaned not in found:
                found.append(cleaned)
    return tuple(found)


def has_unread_citation(target: str) -> bool:
    """Whether it names a test that could not be read. The others alone would prove too much."""
    return len(_ANY_PREFIX_RE.findall(target)) > len(_citations(target))


def with_report(command: str) -> str | None:
    """Add a JUnit report to a clear pytest command that does not choose its own report or root."""
    from compass_factory.core.base_failure import pytest_at  # It imports the evidence module.

    start = pytest_at(command)
    if start is None or "junit" in command:
        return None
    # After -- even a valid JUnit option becomes a path. Inspect the same tokens as pytest_at.
    for arg in shlex.split(command)[start + 1:]:
        if arg == "--" or arg.startswith(("--rootdir", "--config-file", "-c")):
            return None
    return (
        f'{command} --junitxml="${{COMPASS_ARTIFACTS_DIR:-/tmp}}/criterion-tests.xml"'
        " -o junit_family=xunit1"
    )


def _matches(cited: str, classname: str, name: str) -> bool:
    """Pytest builds `classname` from the identifier; `file` may name where a test was imported."""
    path, *classes, function = cited.split("::")
    module = path.removesuffix(".py").replace("/", ".")
    if classname != ".".join([module, *classes]):
        return False
    return name == function or name.partition("[")[0] == function


_VALUED_LONG_SAFE = frozenset(
    {"--numprocesses", "--dist", "--tb", "--color", "--durations", "--import-mode"}
)
_PARTIAL_LONG = frozenset(
    {
        "--deselect", "--lf", "--last-failed", "--ff", "--failed-first", "--nf", "--new-first",
        "--lfnf", "--last-failed-no-failures", "--sw", "--stepwise", "--stepwise-skip",
        "--exitfirst", "--maxfail", "--ignore", "--ignore-glob", "--override-ini",
    }
)
_VALUED_SHORT_SAFE = frozenset("npWr")
_PARTIAL_SHORT = frozenset("kmxoc")


def _has_partial_selection(tokens: Sequence[str]) -> bool:
    """Return True when pytest args may filter, deselect, or stop the suite early."""
    if any(not tok or tok.startswith("@") for tok in tokens):
        return True
    it = iter(tokens)
    for token in it:
        if token == "--":
            return any(
                rest.startswith("@") or ("::" in rest and "[" in rest) for rest in it
            )
        if token.startswith("--"):
            opt = token.partition("=")[0]
            if opt in _PARTIAL_LONG:
                return True
            if opt in _VALUED_LONG_SAFE and "=" not in token:
                val = next(it, None)
                if not val or val.startswith("-"):
                    return True
            continue
        if token.startswith("-") and len(token) > 1:
            for i, ch in enumerate(token[1:]):
                if ch in _PARTIAL_SHORT:
                    return True
                if ch in _VALUED_SHORT_SAFE:
                    if i + 1 == len(token[1:]):
                        val = next(it, None)
                        if not val or val.startswith("-"):
                            return True
                    break
            continue
        if "::" in token and "[" in token:
            return True
    return False


def ran_every_case(stdout: str, command: str = "") -> bool:
    """The report leaves out the cases of a test that were deselected or never reached."""
    from compass_factory.core.base_failure import pytest_at

    summary = _SUMMARY_RE.findall(stdout)
    if not (
        bool(summary)
        and "deselected" not in summary[-1]
        and not _CUT_SHORT_RE.search(stdout)
    ):
        return False
    addopts = os.environ.get("PYTEST_ADDOPTS", "").strip()
    if addopts:
        try:
            if _has_partial_selection(shlex.split(addopts)):
                return False
        except ValueError:
            return False
    if not command.strip():
        return True
    start = pytest_at(command)
    if start is None:
        return False
    try:
        words = shlex.split(command)
    except ValueError:
        return False
    return not _has_partial_selection(words[start + 1 :])


def _node_status(node: ET.Element) -> str:
    status = "pass"
    for child in node:
        tag = child.tag.rsplit("}", 1)[-1].lower()
        candidate = {"failure": "fail", "error": "error", "skipped": "skipped"}.get(tag)
        if candidate and STATUS_RANK[candidate] > STATUS_RANK[status]:
            status = candidate
    return status


def read_report(
    text: str, cited: Sequence[str], *, complete: bool = True
) -> tuple[CriterionTest, ...] | None:
    """Worst outcome of each cited test. Without all its cases, a good one is not told."""
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return None
    cases = [
        (
            node.get("classname") or "",
            node.get("name") or "",
            _node_status(node),
        )
        for node in root.iter()
        if node.tag.rsplit("}", 1)[-1].lower() == "testcase"
    ]
    results: list[CriterionTest] = []
    for test_id in cited:
        found = [case for case in cases if _matches(test_id, case[0], case[1])]
        worst = max((case[2] for case in found), key=STATUS_RANK.__getitem__, default="absent")
        partial = not complete and "[" not in test_id and any("[" in case[1] for case in found)
        if not (partial and worst in {"pass", "skipped"}):
            results.append(CriterionTest(test_id, worst))
    return tuple(results)


def is_web_test(cited: str) -> bool:
    return not cited.partition("::")[0].endswith(".py")


def _vitest_cases(data: dict) -> Iterator[WebCase]:
    for file in data["testResults"]:
        cases = file.get("assertionResults", ())
        if not cases and file["status"] == "failed":  # The file could not be loaded.
            yield str(file["name"]), None, "", "error"
        elif not cases:
            yield str(file["name"]), ("",), "", "absent"
        for case in cases:
            chain = tuple(map(str, (*case["ancestorTitles"], case["title"])))
            yield str(file["name"]), chain, "", _VITEST_STATUS.get(case["status"], "error")


def _playwright_cases(data: dict) -> Iterator[WebCase]:
    root = data["config"]["rootDir"]

    def walk(suite: dict, chain: tuple[str, ...]) -> Iterator[WebCase]:
        for spec in suite.get("specs", ()):
            for test in spec["tests"]:
                status = "fail" if test["status"] == "unexpected" else "skipped"
                passed = any(result["status"] == "passed" for result in test["results"])
                if status == "skipped" and test["expectedStatus"] == "passed" and passed:
                    status = "pass"  # Also when it needed another try.
                path = f"{root}/{suite['file']}"
                yield path, (*chain, str(spec["title"])), str(test["projectName"]), status
        for child in suite.get("suites", ()):
            yield from walk(child, (*chain, str(child["title"])) if child["title"] else chain)

    for suite in data["suites"]:  # The first level is the file.
        yield from walk(suite, ())


def _titled(cases: list[WebCase], title: str) -> list[WebCase]:
    """The full title, or its last part. Nothing when it could be more than one test."""
    found = [case for case in cases if " > ".join(case[1]) == title]
    if all(len(case[1]) == 1 for case in found):
        found = [case for case in cases if case[1][-1] == title]
    return found if len({case[1] for case in found}) == 1 else []


def _find(cases: list[WebCase], title: str) -> list[WebCase]:
    if broken := [case for case in cases if case[1] is None]:
        return broken
    project = _PROJECT_SUFFIX_RE.match(title)
    literal = any(title in (case[1][-1], " > ".join(case[1])) for case in cases)
    if literal or project is None:
        return _titled(cases, title)
    return [case for case in _titled(cases, project[1]) if case[2] == project[2]]


def read_web_reports(
    texts: Sequence[str], cited: Sequence[str], roots: Collection[str]
) -> tuple[CriterionTest, ...] | None:
    """Worst outcome of each cited test and project. None without a Vitest or Playwright report.

    Nothing is told about a file that no report includes: its tool may not have run.
    """
    cases: list[WebCase] = []
    readable = False
    for text in texts:
        try:
            data = json.loads(text)
            read = _vitest_cases if "testResults" in data else _playwright_cases
            cases += list(read(data))  # All or nothing.
            readable = True
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            continue  # The candidate writes the report, so it may hold anything.
    if not readable:
        return None
    results: list[CriterionTest] = []
    for test_id in cited:
        path, _, title = test_id.partition("::")
        names = {normpath(f"{root}/{path}") for root in roots}
        in_file = [case for case in cases if normpath(case[0]) in names]
        if not in_file:
            continue
        worst: dict[str, str] = {}
        for _path, _chain, project, status in _find(in_file, title):
            worst[project] = max(worst.get(project, "pass"), status, key=STATUS_RANK.__getitem__)
        results += [CriterionTest(test_id, status, project) for project, status in worst.items()]
        if not worst:
            results.append(CriterionTest(test_id, "absent"))
    return tuple(results)
