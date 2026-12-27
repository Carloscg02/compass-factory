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
# Something else went wrong, like the minimum coverage. A captured log line has no colon there.
_UNLISTED = re.compile(r"^(?:FAIL |ERROR: )", re.M)
_TALLY = re.compile(r"^.*\b\d+ (?:failed|errors?|passed)\b.* in \d.*$", re.M)
_BARE_EXCEPTION = re.compile(r"[\w.]*")
# What no build can repair. A missing file with a path or an extension may be the order itself.
_ENVIRONMENT = re.compile(
    r"No such file or directory: '[\w+-]+'"
    r"|\bNo module named\b"
    r"|\bcommand not found\b"
    r"|\bexecutable (?:file )?not found\b"
    r"|\bis not installed\b"
    r"|\bbwrap is required\b"
    r"|\bCannot connect to the Docker daemon\b",
    re.I,
)
_SHELL = re.compile(r"[;&|<>$`\n*?~{}\[\]]")
# Options of pytest whose value is the next word, and flags that never have one.
_VALUED = frozenset({"-k", "-m", "-p", "-c", "-n", "-o", "-W", "-r"})
_FLAG = re.compile(r"-[qvxsl]+|--?[\w-]+=.*|-[kmpcnoWr].+")
# A long title leaves one underscore at each side. `_ _ _` only separates chained tracebacks.
_SECTION = re.compile(r"^_+ (?=.*[^_ \n])(.+?) _+$|^={3,} .* ={3,}$", re.M)
_OF_TEST = re.compile(r"^ERROR (?:collecting|at (?:setup|teardown) of) ")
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


def _section_reasons(test: str, output: str) -> tuple[str, ...]:
    """What the section of a test says. Nothing if there is no section or more than one."""
    path, _, name = test.partition("::")
    titles = list(_SECTION.finditer(output))
    texts = [
        output[title.end() : following.start() if following else None]
        for title, following in zip(titles, [*titles[1:], None], strict=True)
        if title[1] and _OF_TEST.sub("", title[1]) == (name.replace("::", ".") or path)
    ]
    return tuple(re.findall(r"^E +(.+)$", texts[0], re.M)) if len(texts) == 1 else ()


def _full_reasons(test: str, reason: str, output: str) -> tuple[str, ...]:
    """Pytest cuts or omits the reasons of its summary to fit the terminal."""
    if not reason:
        return _section_reasons(test, output) or ("",)
    if not reason.endswith("..."):
        return (reason,)
    start = re.escape(reason.removesuffix("..."))
    return tuple(set(re.findall(rf"^E +({start}.*)$", output, re.M))) or ("",)


def _is_simple_pytest(command: str) -> bool:
    return is_pytest_command(command) and not _SHELL.search(command)


def _causes(result: CommandCheckResult, root: Path) -> dict[str, tuple[str, ...]]:
    """Reasons by failing test. For anything but pytest, the whole output is a single cause."""
    if not _is_simple_pytest(result.command):
        text = _normalize(f"{result.stdout}\n{result.stderr}", root)
        return {result.command: (text,)} if text else {}
    found: dict[str, list[str]] = {}
    for test, reason in _SUMMARY.findall(result.stdout):  # A test may also fail in its teardown.
        reasons = _full_reasons(test, reason, result.stdout)
        found.setdefault(test, []).extend(_normalize(item, root) for item in reasons)
    return {test: tuple(sorted(reasons)) for test, reasons in found.items()}


def _lists_every_failure(result: CommandCheckResult) -> bool:
    """Whether the failures that were read are all that pytest counted."""
    tallies = _TALLY.findall(result.stdout)
    if not tallies or _UNLISTED.search(f"{result.stdout}\n{result.stderr}"):
        return False
    counted = sum(int(n) for n in re.findall(r"(\d+) (?:failed|errors?)\b", tallies[-1]))
    return counted == len(_SUMMARY.findall(result.stdout))


def _vague(reasons: tuple[str, ...]) -> bool:
    return any(_BARE_EXCEPTION.fullmatch(reason) for reason in reasons)


def is_judged(result: CommandCheckResult) -> bool:
    """Timeouts, signals and missing tools say nothing about the code."""
    return result.passed or 0 < result.exit_code < 124


def _without_targets(command: str) -> list[str] | None:
    """The words of a pytest command without what it collects. None if they are not clear."""
    words = shlex.split(command)
    start = next(i for i, w in enumerate(words) if is_pytest_command(w)) + 1
    if any("=" in word and shlex.quote(word) != word for word in words[:start]):
        return None  # Quoting it again would no longer assign a variable.
    kept, rest = words[:start], iter(words[start:])
    for word in rest:
        if word in _VALUED:
            kept += [word, next(rest, "")]
        elif _FLAG.fullmatch(word):
            kept.append(word)
        elif word.startswith("-"):
            return None  # The next word may be its value.
    return kept


def contrast_command(command: str, tests: Sequence[str]) -> str:
    """Repeat only the failing tests when the command allows it."""
    if not _is_simple_pytest(command):
        return command
    if not 0 < len(tests) <= _MAX_TARGETS:
        return command
    words = _without_targets(command)
    return command if words is None else shlex.join([*words, *tests])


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
        for test, reasons in causes.items()
        if known.get(test) == reasons and not _vague(reasons)
    )
    if len(same) == len(causes):
        environment = _is_simple_pytest(failed.command) and _lists_every_failure(failed) and all(
            _ENVIRONMENT.search(reason) for reasons in causes.values() for reason in reasons
        )
        return FailureContrast(FailureOrigin.PREEXISTING, same, environment)
    if any(test not in known for test in causes):
        return FailureContrast(FailureOrigin.CANDIDATE, same)
    unclear = any(_vague(reasons) for reasons in causes.values())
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
