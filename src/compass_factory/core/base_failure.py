"""Tell a failure of the candidate from one that the untouched base already had."""

from __future__ import annotations

import re
import shlex
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path, PurePosixPath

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
# What no build can repair, as its exception says it. The same words in an assertion may be the
# order itself, and so may a missing file with a path or an extension.
_ENVIRONMENT = re.compile(
    r"FileNotFoundError: \[Errno 2\] No such file or directory: '[\w+-]+'"
    r"|(?:ModuleNotFoundError|ImportError): No module named\b"
    r"|RuntimeError: bwrap is required\b"
    r"|(?!AssertionError)[\w.]+: .*\bCannot connect to the Docker daemon\b"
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
    seconds: float = 0.0  # Spent repeating commands.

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
    """What the section of a test says. Nothing without one or if several say something else."""
    path, _, name = test.partition("::")
    titles = list(_SECTION.finditer(output))
    texts = {
        tuple(re.findall(r"^E +(.+)$", output[title.end() : end.start() if end else None], re.M))
        for title, end in zip(titles, [*titles[1:], None], strict=False)
        if title[1] and _OF_TEST.sub("", title[1]) == (name.replace("::", ".") or path)
    }
    return texts.pop() if len(texts) == 1 else ()


def _reasons(test: str, reason: str, output: str) -> tuple[str, ...]:
    """Pytest cuts or omits the reasons of its summary to fit the terminal."""
    if reason and not reason.endswith("..."):
        return (reason,)
    start = reason.removesuffix("...")
    found = [line for line in _section_reasons(test, output) if line.startswith(start)]
    if reason and len(found) != 1:
        return ("",)
    return tuple(found) or ("",)


def _pytest_at(command: str) -> int | None:
    """Position of pytest when it is all the command runs. None for any other command."""
    if not is_pytest_command(command) or _SHELL.search(command):
        return None
    try:
        words = shlex.split(command)
    except ValueError:  # The shell may still understand it.
        return None
    start = next((i for i, w in enumerate(words) if not re.match(r"\w+=", w)), len(words))
    # Quoting an assignment again would no longer assign a variable.
    if any(shlex.quote(word) != word for word in words[:start]):
        return None
    if re.fullmatch(r"python[\d.]*", PurePosixPath(words[start]).name):
        start += 1
        while start < len(words) and re.fullmatch(r"-[BEIsSu]+", words[start]):
            start += 1
        start += words[start : start + 1] == ["-m"]
    return start if PurePosixPath(words[start]).name == "pytest" else None


def _causes(result: CommandCheckResult, root: Path) -> dict[str, tuple[str, ...]]:
    """Reasons by failing test."""
    found: dict[str, list[str]] = {}
    for test, reason in _SUMMARY.findall(result.stdout):  # A test may also fail in its teardown.
        reasons = _reasons(test, reason, result.stdout)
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


def can_contrast(result: CommandCheckResult) -> bool:
    """Only pytest is repeated. The base shares the installed dependencies of the candidate, and
    anything else, like an installation, could change them."""
    return not result.passed and is_judged(result) and _pytest_at(result.command) is not None


def contrast_command(command: str, tests: Sequence[str]) -> str:
    """Repeat only the failing tests, unless it is not clear what the command collects."""
    start = _pytest_at(command)
    if start is None or not 0 < len(tests) <= _MAX_TARGETS:
        return command
    words = shlex.split(command)
    kept, rest = words[: start + 1], iter(words[start + 1 :])
    for word in rest:
        if word in _VALUED:
            kept += [word, next(rest, "")]
        elif _FLAG.fullmatch(word):
            kept.append(word)
        elif word.startswith("-"):
            return command  # The next word may be its value.
    return shlex.join([*kept, *tests])


def _contrast_one(
    failed: CommandCheckResult,
    root: Path,
    base_root: Path,
    run: Callable[[Path, str], CommandCheckResult | None],
) -> FailureContrast:
    inconclusive = FailureContrast(FailureOrigin.INCONCLUSIVE)
    causes = _causes(failed, root)
    if not can_contrast(failed) or not causes:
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
    if base.exit_code == 4:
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
        environment = _lists_every_failure(failed) and all(
            _ENVIRONMENT.match(reason) for reasons in causes.values() for reason in reasons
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
