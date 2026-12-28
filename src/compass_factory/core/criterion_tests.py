"""Pure helpers for test results cited by acceptance criteria."""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from collections.abc import Iterator, Sequence
from itertools import pairwise

from compass_factory.core.models import CriteriaContract, CriterionTest, VerificationVehicleKind

_WEB_EXTENSIONS = r"(?:tsx|ts|jsx|js|mts|cts|mjs|cjs)"
_TEST_ID_RE = re.compile(
    r"(?<![\w./-])(?:\./)*[\w.-]+(?:/[\w.-]+)*\.py::"
    r"[^\W\d]\w*(?:::[^\W\d]\w*)*"
    r"(?:\[[^\]\n]*\])?"
)
_WEB_PREFIX_RE = re.compile(
    rf"(?<![\w./-])(?:\./)*[\w.-]+(?:/[\w.-]+)*\.{_WEB_EXTENSIONS}::"
)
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
        for match in _WEB_PREFIX_RE.finditer(text)
        if not text[: match.start()].strip() or text[: match.start()].rstrip()[-1] in ",;"
    ]
    return [text[a:b].strip().rstrip(",;") for a, b in pairwise([*starts, len(text)])]


def cited_tests(contract: CriteriaContract) -> tuple[str, ...]:
    """Test identifiers cited by existing-test and new-seam-test criteria."""
    found: list[str] = []
    for criterion in contract.criteria:
        if criterion.vehicle_kind not in _CITED_KINDS:
            continue
        text = criterion.target
        citations = [*_TEST_ID_RE.findall(text.replace("`", "")), *_web_citations(text)]
        for cleaned in map(_clean_identifier, citations):
            if cleaned not in found:
                found.append(cleaned)
    return tuple(found)


def with_report(command: str) -> str | None:
    """Add a JUnit report to a clear pytest command that does not already write one."""
    from compass_factory.core.base_failure import pytest_at  # It imports the evidence module.

    if pytest_at(command) is None or " -- " in command:
        return None
    if "--junitxml" in command or "--junit-xml" in command:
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


def _node_status(node: ET.Element) -> str:
    status = "pass"
    for child in node:
        tag = child.tag.rsplit("}", 1)[-1].lower()
        candidate = {"failure": "fail", "error": "error", "skipped": "skipped"}.get(tag)
        if candidate and STATUS_RANK[candidate] > STATUS_RANK[status]:
            status = candidate
    return status


def read_report(text: str, cited: Sequence[str]) -> tuple[CriterionTest, ...] | None:
    """Read a JUnit report and return the worst outcome of each cited test."""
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
    for raw_id in cited:
        test_id = _clean_identifier(raw_id)
        worst: str | None = None
        for classname, name, status in cases:
            if not _matches(test_id, classname, name):
                continue
            if worst is None or STATUS_RANK[status] > STATUS_RANK[worst]:
                worst = status
        results.append(CriterionTest(test_id, worst or "absent"))
    return tuple(results)


def is_web_test(cited: str) -> bool:
    return not cited.partition("::")[0].endswith(".py")


def _vitest_cases(data: dict) -> Iterator[WebCase]:
    for file in data["testResults"]:
        cases = file.get("assertionResults", ())
        if not cases and file["status"] == "failed":  # The file could not be loaded.
            yield str(file["name"]), None, "", "error"
        for case in cases:
            chain = tuple(map(str, (*case["ancestorTitles"], case["title"])))
            yield str(file["name"]), chain, "", _VITEST_STATUS.get(case["status"], "error")


def _playwright_cases(data: dict) -> Iterator[WebCase]:
    root = data["config"]["rootDir"]

    def walk(suite: dict, chain: tuple[str, ...]) -> Iterator[WebCase]:
        for spec in suite.get("specs", ()):
            for test in spec["tests"]:
                status = {"unexpected": "fail", "flaky": "pass"}.get(test["status"], "skipped")
                if test["status"] == "expected" and test["expectedStatus"] == "passed":
                    status = "pass"
                path = f"{root}/{suite['file']}"
                yield path, (*chain, str(spec["title"])), str(test["projectName"]), status
        for child in suite.get("suites", ()):
            yield from walk(child, (*chain, str(child["title"])) if child["title"] else chain)

    for suite in data["suites"]:  # The first level is the file.
        yield from walk(suite, ())


def _titled(cases: list[WebCase], title: str) -> list[WebCase]:
    """The full title, or the last part when only one test of the file ends with it."""
    exact = [case for case in cases if " > ".join(case[1]) == title]
    short = [case for case in cases if case[1][-1] == title]
    return exact or (short if len({case[1] for case in short}) == 1 else [])


def _find(cases: list[WebCase], cited: str) -> list[WebCase]:
    path, _, title = cited.partition("::")
    cases = [case for case in cases if case[0].endswith(f"/{path}")]
    if broken := [case for case in cases if case[1] is None]:
        return broken
    project = _PROJECT_SUFFIX_RE.match(title)
    found = _titled(cases, title)
    if found or project is None:
        return found
    return [case for case in _titled(cases, project[1]) if case[2] == project[2]]


def read_web_reports(
    texts: Sequence[str], cited: Sequence[str]
) -> tuple[CriterionTest, ...] | None:
    """Worst outcome of each cited test and project. None without a Vitest or Playwright report."""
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
        worst: dict[str, str] = {}
        for _path, _chain, project, status in _find(cases, test_id):
            worst[project] = max(worst.get(project, "pass"), status, key=STATUS_RANK.__getitem__)
        results += [CriterionTest(test_id, status, project) for project, status in worst.items()]
        if not worst:
            results.append(CriterionTest(test_id, "absent"))
    return tuple(results)
