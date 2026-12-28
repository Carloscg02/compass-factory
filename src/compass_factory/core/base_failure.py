"""Tell which failing tests also fail on the untouched base. It informs and decides nothing."""

from __future__ import annotations

import os
import re
import shlex
from collections.abc import Callable, Sequence
from pathlib import Path, PurePosixPath

from compass_factory.core.base_red import is_pytest_command
from compass_factory.core.models import CommandCheckResult

BASE_NOTICE = "Also failing on the untouched base:"
_MAX_SHOWN, _MAX_NAME = 5, 200
_HEADER = "short test summary info"
# The values between brackets may contain the same dash that separates the reason. With another
# bracket after them it is not clear where the name ends, and the line is not read.
_SUMMARY = re.compile(
    r"^(?:FAILED|ERROR) (\S+\.py(?:::[^\[\n]*?(?:\[[^\]\n]*\](?=$| - [^\]\n]*$))?)?)(?: - .*)?$",
    re.M,
)
_SHELL = re.compile(r"[;&|<>$`\n*?~{}\[\]]")
# The dependencies are those of the candidate, so only options that write nothing are repeated.
_CONFIGS = ("pytest.ini", ".pytest.ini", "pytest.toml", ".pytest.toml", "pyproject.toml",
            "tox.ini", "setup.cfg")
_OPTIONS = re.compile(r"\b(?:addopts|log_file|cache_dir)\b")
_VALUED = frozenset({"-k", "-m", "-p", "-n", "-W", "-r"})
_FLAG = re.compile(r"-[qvxsl]+|-[kmpnWr].+|--(?:tb|maxfail|color|import-mode|durations)=.*")


def _failing(result: CommandCheckResult) -> tuple[str, ...]:
    """What the final summary lists. Before it, the program under test may print anything."""
    if result.exit_code not in {1, 2}:  # Failed tests, or files that could not be collected.
        return ()
    _, header, summary = result.stdout.rpartition(_HEADER)
    return tuple(dict.fromkeys(_SUMMARY.findall(summary))) if header else ()


def _belongs(name: str, root: Path) -> bool:
    """The candidate printed the name, so it may point anywhere."""
    path = PurePosixPath(name)
    if path.is_absolute() or ".." in path.parts or name.startswith("-"):
        return False
    target = (root / path).resolve()
    return target.is_file() and target.is_relative_to(root.resolve())


def pytest_at(command: str) -> int | None:
    """Position of pytest when it is all the command runs. None for any other command."""
    if not is_pytest_command(command) or _SHELL.search(command):
        return None
    try:
        words = shlex.split(command)
    except ValueError:  # The shell may still understand it.
        return None
    start = next((i for i, w in enumerate(words) if not re.match(r"\w+=", w)), len(words))
    # Quoting an assignment again would no longer assign a variable.
    if start == len(words) or any(shlex.quote(word) != word for word in words[:start]):
        return None
    if any(word.startswith("PYTEST_") for word in words[:start]):
        return None
    if re.fullmatch(r"python[\d.]*", PurePosixPath(words[start]).name):
        start += 1
        while start < len(words) and re.fullmatch(r"-[BEIsSu]+", words[start]):
            start += 1
        start += words[start : start + 1] == ["-m"]
    return start if words[start:] and PurePosixPath(words[start]).name == "pytest" else None


def base_command(command: str, files: Sequence[str]) -> str | None:
    """The same pytest over other files. None if it is not clear what the command does."""
    start = pytest_at(command)
    if start is None or not files:
        return None
    words = shlex.split(command)
    kept, rest = words[: start + 1], iter(words[start + 1 :])
    for word in rest:
        if word in _VALUED:
            kept += [word, next(rest, "")]
        elif _FLAG.fullmatch(word):
            kept.append(word)
        elif word.startswith("-") or "::" in word:
            return None  # The next word may be its value, or the rest of the file is left out.
    # What failed last time is the memory of the candidate, and it may live in a shared folder.
    return shlex.join([*kept, "-p", "no:cacheprovider", *files])


def _has_own_options(root: Path, files: Sequence[str]) -> bool:
    """They choose what runs and where it writes, and the base shares folders with the candidate.
    Pytest looks for its configuration from the requested files up."""
    folders = {root, *root.resolve().parents}
    folders |= {root / parent for file in files for parent in PurePosixPath(file).parents}
    found = (folder / name for folder in folders for name in _CONFIGS)
    return any(p.is_file() and _OPTIONS.search(p.read_text("utf-8", "replace")) for p in found)


def _configures_pytest(folder: Path) -> bool:
    found = [folder / name for name in _CONFIGS if (folder / name).is_file()]
    return any("pytest" in p.name or "pytest" in p.read_text("utf-8", "replace") for p in found)


def has_plain_report(root: Path, command: str, files: Sequence[str]) -> bool:
    """Whether pytest would name its tests from `root`, and nobody else asked for a report.

    A configuration closer to the tests, or above the project, moves the folder they are named from.
    """
    words = [word.partition("::")[0] for word in shlex.split(command)]
    asked = [word for word in words if not word.startswith("-") and (root / word).is_dir()]
    parents = {root / parent for file in files for parent in PurePosixPath(file).parents}
    parents |= {root / part for word in asked for part in (word, *PurePosixPath(word).parents)}
    above = root.resolve().parents
    if any(_configures_pytest(p) or (p / "setup.py").is_file() for p in parents - {root}):
        return False
    if re.search("junit|rootdir", os.environ.get("PYTEST_ADDOPTS", "")):
        return False
    configs = [folder / name for folder in (root, *above) for name in _CONFIGS]
    if any(p.is_file() and "junit" in p.read_text("utf-8", "replace") for p in configs):
        return False
    return _configures_pytest(root) or not any(map(_configures_pytest, above))


def can_contrast(result: CommandCheckResult, root: Path) -> bool:
    """Only pytest is repeated. The base shares the installed dependencies of the candidate, and
    anything else, like an installation, could change them. A command that names the candidate
    would test it again."""
    return (
        not result.passed
        and not any(str(path) in result.command for path in (root, root.resolve()))
        and base_command(result.command, _failing(result)) is not None
    )


def failures_on_base(
    results: Sequence[CommandCheckResult],
    root: Path,
    base_root: Path,
    run: Callable[[Path, str], CommandCheckResult | None],
) -> tuple[str, ...]:
    """Failing tests of the candidate that fail on the base too, whatever the reason."""
    shared: list[str] = []
    for failed in results:
        if not can_contrast(failed, root):
            continue
        tests = _failing(failed)
        # Whole files: pytest runs nothing at all if one of the requested tests does not exist.
        files = dict.fromkeys(test.partition("::")[0] for test in tests)
        known_files = [file for file in files if _belongs(file, base_root)]
        if _has_own_options(base_root, known_files):
            continue
        command = base_command(failed.command, known_files)
        base = run(base_root, command) if command else None
        known = set(_failing(base)) if base is not None else set()
        shared += [test for test in tests if test in known]
    return tuple(dict.fromkeys(shared))


def explain_base_failures(shared: Sequence[str], failure: str) -> str:
    """Prepend what the base shows to the feedback of the check."""
    if not shared:
        return failure
    names = (n if len(n) <= _MAX_NAME else f"{n[:_MAX_NAME]}…" for n in shared[:_MAX_SHOWN])
    shown = ", ".join(names)
    if len(shared) > _MAX_SHOWN:
        shown += f" and {len(shared) - _MAX_SHOWN} more"
    return (
        f"{BASE_NOTICE} {shown}. Fix that only if this order asks for it "
        f"or your change makes it worse. Otherwise leave that code and its tests as they are.\n"
        f"{failure}"
    )
