"""Pure helpers for pytest results cited by acceptance criteria."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Sequence

from compass_factory.core.models import CriteriaContract, CriterionTest, VerificationVehicleKind

_TEST_ID_RE = re.compile(
    r"(?<![\w./-])(?:\./)*[\w.-]+(?:/[\w.-]+)*\.py::"
    r"[^\W\d]\w*(?:::[^\W\d]\w*)*"
    r"(?:\[[^\]\n]*\])?"
)
_CITED_KINDS = frozenset(
    {VerificationVehicleKind.EXISTING_TEST, VerificationVehicleKind.NEW_SEAM_TEST}
)
STATUS_RANK = {"pass": 0, "skipped": 1, "absent": 2, "error": 3, "fail": 4}


def _clean_identifier(raw: str) -> str:
    cleaned = raw.replace("`", "").strip()
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned


def cited_tests(contract: CriteriaContract) -> tuple[str, ...]:
    """Test identifiers cited by existing-test and new-seam-test criteria."""
    found: list[str] = []
    for criterion in contract.criteria:
        if criterion.vehicle_kind not in _CITED_KINDS:
            continue
        text = criterion.target.replace("`", "")
        for match in _TEST_ID_RE.findall(text):
            cleaned = _clean_identifier(match)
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
