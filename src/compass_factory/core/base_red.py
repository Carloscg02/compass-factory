"""Pure domain logic for Base-Red shadow verification and Auditor test-diff contrast."""

from __future__ import annotations

import re
import shlex
from collections.abc import Sequence
from pathlib import PurePosixPath

from compass_factory.core.models import (
    BaseRedReceipt,
    BaseRedStatus,
    CommandCheckResult,
    FileDiffDetail,
)
from compass_factory.core.verification import is_test_path

_ERROR_EXCERPT_LIMIT = 500
_DEFAULT_TEST_DIFF_MAX_CHARS = 8000

_TIMEOUT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\btimed?\s*out\b", re.IGNORECASE),
    re.compile(r"\btimeout\s+expired\b", re.IGNORECASE),
)

_ENV_OR_DEP_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bModuleNotFoundError\b"),
    re.compile(r"\bNo module named\b", re.IGNORECASE),
    re.compile(r"\bcommand not found\b", re.IGNORECASE),
    re.compile(r"\bNo such file or directory\b", re.IGNORECASE),
    re.compile(r"\bPermissionError\b"),
    re.compile(r"\bPermission denied\b", re.IGNORECASE),
    re.compile(r"\bCannot connect to the Docker daemon\b", re.IGNORECASE),
    re.compile(r"\bERROR:\s+file or directory not found\b", re.IGNORECASE),
    re.compile(r"\bINTERNALERROR>"),
)


def _normalize_rel_path(path: str) -> str:
    cleaned = path.replace("\\", "/").strip()
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned


def _bound_excerpt(text: str | None, limit: int = _ERROR_EXCERPT_LIMIT) -> str | None:
    if not text:
        return None
    cleaned = text.strip()
    if not cleaned:
        return None
    if len(cleaned) <= limit:
        return cleaned
    return f"...{cleaned[-limit:]}"


def select_candidate_test_files(diff_details: Sequence[FileDiffDetail]) -> tuple[str, ...]:
    """Return sorted unique non-deleted test paths from a candidate diff."""
    selected: set[str] = set()
    for detail in diff_details:
        status = detail.status.strip().upper()
        if status == "D":
            continue
        norm = _normalize_rel_path(detail.path)
        if not norm:
            continue
        if is_test_path(norm):
            selected.add(norm)
    return tuple(sorted(selected))


def is_pytest_command(cmd: str) -> bool:
    try:
        tokens = shlex.split(cmd)
    except ValueError:
        tokens = cmd.split()
    for idx, token in enumerate(tokens):
        base = PurePosixPath(token.replace("\\", "/")).name.lower()
        if base == "pytest":
            return True
        if token == "-m" and idx + 1 < len(tokens) and tokens[idx + 1].lower() == "pytest":
            return True
    return False


_IGNORED_PYTEST_DIRS = frozenset({"fixtures", "fixture", "helpers", "helper", "__pycache__"})


def _is_pytest_target_file(path: str) -> bool:
    posix = PurePosixPath(path)
    if posix.suffix.lower() != ".py":
        return False
    name = posix.name.lower()
    if name in {"conftest.py", "__init__.py"}:
        return False
    if any(part.lower() in _IGNORED_PYTEST_DIRS for part in posix.parts[:-1]):
        return False
    return name.startswith("test_") or name.endswith("_test.py")


def build_base_red_test_command(
    base_test_cmd: str,
    test_files: Sequence[str],
) -> str | None:
    """Build a targeted deterministic test command for Base-Red shadow execution."""
    cleaned_cmd = base_test_cmd.strip()
    if not cleaned_cmd or cleaned_cmd.upper() == "N/A":
        return None
    normalized_files = [_normalize_rel_path(f) for f in test_files if _normalize_rel_path(f)]
    if not normalized_files:
        return None

    if is_pytest_command(cleaned_cmd):
        py_targets = [f for f in normalized_files if _is_pytest_target_file(f)]
        if not py_targets:
            return None
        quoted = " ".join(shlex.quote(path) for path in py_targets)
        return f"{cleaned_cmd} {quoted}"

    return cleaned_cmd


def classify_base_red_result(
    *,
    base_ref: str,
    test_files: Sequence[str],
    command: str,
    base_result: CommandCheckResult | None,
    candidate_passed: bool,
    setup_error: str | None = None,
    timed_out: bool = False,
) -> BaseRedReceipt:
    """Deterministically classify a shadow Base-Red execution without affecting regular checks."""
    files_tuple = tuple(test_files)
    if not candidate_passed:
        return BaseRedReceipt(
            mode="shadow",
            status=BaseRedStatus.SKIPPED,
            base_ref=base_ref,
            test_files=files_tuple,
            command=command,
            base_exit_code=None,
            candidate_passed=False,
            duration_sec=0.0,
            reason="Candidate checks did not pass; Base-Red skipped.",
        )

    if setup_error is not None:
        return BaseRedReceipt(
            mode="shadow",
            status=BaseRedStatus.INCONCLUSIVE,
            base_ref=base_ref,
            test_files=files_tuple,
            command=command,
            base_exit_code=None,
            candidate_passed=True,
            duration_sec=0.0,
            reason="Base-Red isolated checkout or setup failed.",
            error_excerpt=_bound_excerpt(setup_error),
        )

    if base_result is None:
        return BaseRedReceipt(
            mode="shadow",
            status=BaseRedStatus.INCONCLUSIVE,
            base_ref=base_ref,
            test_files=files_tuple,
            command=command,
            base_exit_code=None,
            candidate_passed=True,
            duration_sec=0.0,
            reason="Base-Red checker returned no result.",
        )

    combined_output = "\n".join(part for part in (base_result.stderr, base_result.stdout) if part)
    excerpt = _bound_excerpt(base_result.stderr.strip() or base_result.stdout.strip())
    duration = max(0.0, float(base_result.duration_sec))

    has_timeout_text = any(pattern.search(combined_output) for pattern in _TIMEOUT_PATTERNS)
    if (
        timed_out
        or base_result.exit_code in {124, -9, 137}
        or (base_result.exit_code < 0 and has_timeout_text)
    ):
        return BaseRedReceipt(
            mode="shadow",
            status=BaseRedStatus.INCONCLUSIVE,
            base_ref=base_ref,
            test_files=files_tuple,
            command=command,
            base_exit_code=base_result.exit_code,
            candidate_passed=True,
            duration_sec=duration,
            reason="Base-Red execution timed out.",
            error_excerpt=excerpt,
        )

    if base_result.exit_code == 0 and base_result.passed:
        return BaseRedReceipt(
            mode="shadow",
            status=BaseRedStatus.PASS_THEN_PASS,
            base_ref=base_ref,
            test_files=files_tuple,
            command=command,
            base_exit_code=0,
            candidate_passed=True,
            duration_sec=duration,
            reason=(
                "New/modified tests already pass on base_ref "
                "(pure refactor or additive coverage)."
            ),
        )

    if base_result.exit_code in {126, 127}:
        return BaseRedReceipt(
            mode="shadow",
            status=BaseRedStatus.INCONCLUSIVE,
            base_ref=base_ref,
            test_files=files_tuple,
            command=command,
            base_exit_code=base_result.exit_code,
            candidate_passed=True,
            duration_sec=duration,
            reason="Base-Red test runner command unavailable in isolated checkout.",
            error_excerpt=excerpt,
        )

    if base_result.exit_code == 5 and is_pytest_command(command):
        return BaseRedReceipt(
            mode="shadow",
            status=BaseRedStatus.INCONCLUSIVE,
            base_ref=base_ref,
            test_files=files_tuple,
            command=command,
            base_exit_code=5,
            candidate_passed=True,
            duration_sec=duration,
            reason="No tests were collected on base_ref.",
            error_excerpt=excerpt,
        )

    if base_result.exit_code >= 2 or any(
        pattern.search(combined_output) for pattern in _ENV_OR_DEP_PATTERNS
    ):
        return BaseRedReceipt(
            mode="shadow",
            status=BaseRedStatus.INCONCLUSIVE,
            base_ref=base_ref,
            test_files=files_tuple,
            command=command,
            base_exit_code=base_result.exit_code,
            candidate_passed=True,
            duration_sec=duration,
            reason=(
                "Base-Red encountered an environment, dependency, "
                "or collection error on base_ref."
            ),
            error_excerpt=excerpt,
        )

    if base_result.exit_code == 1 and not base_result.passed:
        return BaseRedReceipt(
            mode="shadow",
            status=BaseRedStatus.FAIL_THEN_PASS,
            base_ref=base_ref,
            test_files=files_tuple,
            command=command,
            base_exit_code=1,
            candidate_passed=True,
            duration_sec=duration,
            reason="Candidate tests failed on base_ref and passed on candidate.",
            error_excerpt=excerpt,
        )

    return BaseRedReceipt(
        mode="shadow",
        status=BaseRedStatus.INCONCLUSIVE,
        base_ref=base_ref,
        test_files=files_tuple,
        command=command,
        base_exit_code=base_result.exit_code,
        candidate_passed=True,
        duration_sec=duration,
        reason="Base-Red ended with an unclassified exit status.",
        error_excerpt=excerpt,
    )


def format_auditor_test_diff_context(
    test_diff: str,
    *,
    test_files: Sequence[str] = (),
    base_red: BaseRedReceipt | None = None,
    max_chars: int = _DEFAULT_TEST_DIFF_MAX_CHARS,
) -> str:
    """Format bounded candidate test diff and contrast guidance for the clean Auditor."""
    cleaned_diff = test_diff.strip()
    files_list = tuple(test_files)
    if not cleaned_diff and not files_list and base_red is None:
        return ""

    lines = [
        "Candidate Test Diff & Criteria Contrast (0 extra LLM calls):",
        (
            "Audit Guidance: Contrast the test assertions below against the Criteria Verification "
            "Contract. Verify that assertions test the requested observable behavior at public "
            "seams, without tautologies, mocking away the unit under test, or brittle "
            "overspecification of internal details."
        ),
    ]
    if files_list:
        lines.append("Modified/Added Test Files: " + ", ".join(files_list))
    if base_red is not None:
        lines.append(
            f"Base-Red Shadow Signal: status={base_red.status.value} "
            f"(base_ref={base_red.base_ref or 'HEAD'}, "
            f"base_exit_code={base_red.base_exit_code}, "
            f"reason={base_red.reason or 'n/a'})"
        )

    if cleaned_diff:
        budget = max(120, max_chars)
        if len(cleaned_diff) > budget:
            marker = "\n... [test diff truncated]"
            keep = max(0, budget - len(marker))
            cleaned_diff = cleaned_diff[:keep].rstrip() + marker
        lines.append("```diff")
        lines.append(cleaned_diff)
        lines.append("```")
    else:
        lines.append("Test Diff: no test file changes detected against base_ref.")

    return "\n".join(lines)
