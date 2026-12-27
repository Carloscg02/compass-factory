"""Tell a failure of the candidate from one that the untouched base already had."""

from __future__ import annotations

import re
import shlex
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from compass_factory.core.base_red import is_pytest_command
from compass_factory.core.models import CommandCheckResult

PREEXISTING_PREFIX = "Fallo del entorno anterior al cambio:"
_MAX_TARGETS = 50
_MAX_SHOWN = 5
_SUMMARY = re.compile(r"^(?:FAILED|ERROR) (\S+\.py(?:::.*?)?)(?: - (.*))?$", re.M)
_BARE_EXCEPTION = re.compile(r"[\w.]*")
# What no build can repair. A missing file with a path or an extension may be the order itself.
_ENVIRONMENT = re.compile(
    r"No such file or directory: '[\w+-]+'"
    r"|\bNo module named\b"
    r"|\bcommand not found\b"
    r"|\bexecutable (?:file )?not found\b"
    r"|\bis not installed\b"
    r"|\bCannot connect to the Docker daemon\b",
    re.I,
)
_SHELL = re.compile(r"[;&|<>$`\n]")
_VOLATILE = (
    (re.compile(r"0x[0-9a-f]+", re.I), "0x"),
    (re.compile(r"/tmp/\S*?pytest-\d+/"), "<tmp>/"),
    (re.compile(r"\b\d+(?:\.\d+)?\s?(?:ms|s|seconds?)\b"), "<time>"),
)


class FailureOrigin(StrEnum):
    PREEXISTING = "preexisting"  # Everything that fails already failed for the same cause.
    CANDIDATE = "candidate"  # At least one failure does not happen on the base.
    DIFFERENT = "different"  # The same tests fail on the base, but for another cause.
    INTERMITTENT = "intermittent"  # It passes on the base and when repeated on the candidate.
    INCONCLUSIVE = "inconclusive"


@dataclass(frozen=True, slots=True)
class FailureContrast:
    origin: FailureOrigin
    preexisting: tuple[str, ...] = ()
    environment: bool = False  # All of it is missing tooling, so another build is useless.

    @property
    def stops(self) -> bool:
        """A test that was already red may be what the order asks to fix. Tooling is not."""
        return self.origin == FailureOrigin.PREEXISTING and self.environment


def _normalize(text: str, root: Path) -> str:
    text = text.replace(str(root), "<root>")
    for pattern, replacement in _VOLATILE:
        text = pattern.sub(replacement, text)
    return " ".join(text.split())


def _full_reason(reason: str, output: str) -> str:
    """Pytest cuts the reasons of its summary at the width of the terminal."""
    if not reason.endswith("..."):
        return reason
    start = re.escape(reason.removesuffix("..."))
    found = set(re.findall(rf"^E +({start}.*)$", output, re.M))
    return " | ".join(sorted(found)) or reason


def _causes(result: CommandCheckResult, root: Path) -> dict[str, str]:
    """Reason by failing test. Without tests, the whole output is a single cause."""
    output = f"{result.stdout}\n{result.stderr}"
    found = {
        test: _normalize(_full_reason(reason, result.stdout), root)
        for test, reason in _SUMMARY.findall(result.stdout)
    }
    if found or is_pytest_command(result.command):
        return found
    text = _normalize(output, root)
    return {result.command: text} if text else {}


def is_judged(result: CommandCheckResult) -> bool:
    """Timeouts, signals and missing tools say nothing about the code."""
    return result.passed or 0 < result.exit_code < 124


def contrast_command(command: str, tests: Sequence[str]) -> str:
    """Repeat only the failing tests when the command allows it."""
    if not is_pytest_command(command) or _SHELL.search(command):
        return command
    if not 0 < len(tests) <= _MAX_TARGETS:
        return command
    return " ".join([command.strip(), *(shlex.quote(test) for test in tests)])


def _contrast_one(
    failed: CommandCheckResult,
    root: Path,
    base_root: Path,
    run: Callable[[Path, str], CommandCheckResult | None],
) -> FailureContrast:
    inconclusive = FailureContrast(FailureOrigin.INCONCLUSIVE)
    causes = _causes(failed, root)
    if not is_judged(failed) or not causes:
        return inconclusive
    command = contrast_command(failed.command, tuple(causes))
    base = run(base_root, command)
    if base is None or not is_judged(base):
        return inconclusive
    if base.passed:
        # A whole suite is not repeated only to know whether it is intermittent.
        again = run(root, command) if command != failed.command else None
        flaky = again is not None and again.passed
        return FailureContrast(
            FailureOrigin.INTERMITTENT if flaky else FailureOrigin.CANDIDATE
        )
    # Pytest runs nothing when a requested test does not exist, so it belongs to the candidate.
    if base.exit_code == 4 and is_pytest_command(command):
        return FailureContrast(FailureOrigin.CANDIDATE)
    known = _causes(base, base_root)
    if not known:
        return inconclusive
    same = tuple(
        test
        for test, reason in causes.items()
        if known.get(test) == reason and not _BARE_EXCEPTION.fullmatch(reason)
    )
    if len(same) == len(causes):
        environment = all(
            _ENVIRONMENT.search(part) for reason in causes.values() for part in reason.split(" | ")
        )
        return FailureContrast(FailureOrigin.PREEXISTING, same, environment)
    if any(test not in known for test in causes):
        return FailureContrast(FailureOrigin.CANDIDATE, same)
    unclear = any(_BARE_EXCEPTION.fullmatch(causes[test]) for test in causes)
    return FailureContrast(
        FailureOrigin.INCONCLUSIVE if unclear else FailureOrigin.DIFFERENT, same
    )


_WORST_FIRST = (
    FailureOrigin.CANDIDATE,
    FailureOrigin.DIFFERENT,
    FailureOrigin.INCONCLUSIVE,
    FailureOrigin.INTERMITTENT,
    FailureOrigin.PREEXISTING,
)


def contrast_with_base(
    results: Sequence[CommandCheckResult],
    root: Path,
    base_root: Path,
    run: Callable[[Path, str], CommandCheckResult | None],
) -> FailureContrast:
    """Every failed command has to be explained by the base for the failure to be earlier."""
    contrasts = [_contrast_one(r, root, base_root, run) for r in results if not r.passed]
    if not contrasts:
        return FailureContrast(FailureOrigin.INCONCLUSIVE)
    origin = min((c.origin for c in contrasts), key=_WORST_FIRST.index)
    return FailureContrast(
        origin,
        tuple(test for c in contrasts for test in c.preexisting),
        all(c.environment for c in contrasts),
    )


def explain_contrast(contrast: FailureContrast, failure: str) -> str:
    """Prepend what the base shows to the feedback of the check."""
    shown = ", ".join(contrast.preexisting[:_MAX_SHOWN])
    if len(contrast.preexisting) > _MAX_SHOWN:
        shown += f" y {len(contrast.preexisting) - _MAX_SHOWN} más"
    if contrast.stops:
        return (
            f"{PREEXISTING_PREFIX} la base sin modificar falla igual en {shown}. "
            f"Hay que arreglar el entorno y repetir la comprobación.\n{failure}"
        )
    if contrast.preexisting:
        return (
            f"Already failing on the untouched base: {shown}. Fix that only if this order asks "
            f"for it. Otherwise leave the code and its tests as they are.\n{failure}"
        )
    if contrast.origin == FailureOrigin.INTERMITTENT:
        return f"Intermittent: it passes on the base and when repeated alone.\n{failure}"
    return failure
