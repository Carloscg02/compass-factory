"""Compare failed pytest runs with the untouched base."""

from __future__ import annotations

import os
import re
import shlex
import tomllib
from collections.abc import Callable, Sequence
from dataclasses import dataclass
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
_COLLECTION_SECTION = re.compile(r"^_+ ERROR collecting (\S+\.py) _+$", re.M)
_SUMMARY_HEADER = re.compile(rf"^=+ {_HEADER} =+$", re.M)
_WARNINGS_HEADER = re.compile(r"^=+ warnings summary =+$", re.M)
_MISSING_PACKAGE = r"ModuleNotFoundError: No module named '([a-zA-Z_]\w*)'"
_COLLECTION_ROW = re.compile(rf"ERROR (\S+\.py)(?: - {_MISSING_PACKAGE})?")
_COLLECTION_FOOTER = re.compile(
    r"!+ Interrupted: (?P<count>\d+) errors? during collection !+\n"
    r"(?:=+ )?(?:\d+ warnings?, )?(?P=count) errors?(?:, \d+ warnings?)?"
    r" in \d+(?:\.\d+)?s(?: =+)?"
)
_ANSI_COLOR = re.compile(r"\x1b\[[0-9;]*m")
_SHELL = re.compile(r"[;&|<>$`\n*?~{}\[\]]")
# The dependencies are those of the candidate, so only options that write nothing are repeated.
_CONFIGS = ("pytest.ini", ".pytest.ini", "pytest.toml", ".pytest.toml", "pyproject.toml",
            "tox.ini", "setup.cfg")
_OPTIONS = re.compile(r"\b(?:addopts|log_file|cache_dir)\b")
_VALUED = frozenset({"-k", "-m", "-p", "-n", "-W", "-r"})
_XDIST_DIST_MODES = frozenset(
    {"load", "loadscope", "loadfile", "loadgroup", "worksteal", "each", "no"}
)
_XDIST_WORKERS = re.compile(r"^(?:auto|logical|[0-9]+)$")
_FLAG = re.compile(
    r"-[qvxsl]+|-[kmpWr][^-@].*|-n(?:auto|logical|[0-9]+)"
    r"|--(?:tb|maxfail|color|import-mode|durations)=[^-@].*"
)


@dataclass(frozen=True, slots=True)
class BaseFailures:
    shared: tuple[str, ...] = ()
    missing_packages: tuple[str, ...] = ()


def _collection_blocker(result: CommandCheckResult) -> dict[str, str]:
    """All files failed to collect for a missing package, with no test results."""
    if result.passed or result.exit_code != 2 or result.stderr.strip():
        return {}
    output = _ANSI_COLOR.sub("", result.stdout).strip()
    parts = _SUMMARY_HEADER.split(output)
    if len(parts) != 2:
        return {}
    details, summary = parts
    warnings = _WARNINGS_HEADER.split(details, maxsplit=1)
    sections = _COLLECTION_SECTION.split(warnings[0])
    errors: dict[str, str] = {}
    for name, trace in zip(sections[1::2], sections[2::2], strict=True):
        last_line = trace.rstrip().rpartition("\n")[2]
        missing = re.fullmatch(rf"E +{_MISSING_PACKAGE}", last_line)
        if missing is None or name in errors:
            return {}
        errors[name] = missing[1]
    lines = summary.strip().splitlines()
    footer = _COLLECTION_FOOTER.fullmatch("\n".join(lines[-2:]))
    if not errors or footer is None or footer["count"] != str(len(errors)):
        return {}
    seen: set[str] = set()
    for line in lines[:-2]:
        row = _COLLECTION_ROW.fullmatch(line)
        if row is None or row[1] not in errors or row[1] in seen:
            return {}
        if row[2] is not None and row[2] != errors[row[1]]:
            return {}
        seen.add(row[1])
    return errors if seen == errors.keys() else {}


def _failing(result: CommandCheckResult) -> tuple[str, ...]:
    """What the final summary lists. Before it, the program under test may print anything."""
    if result.exit_code not in {1, 2}:  # Failed tests, or files that could not be collected.
        return ()
    _, header, summary = _ANSI_COLOR.sub("", result.stdout).rpartition(_HEADER)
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
    if any(not file or file.startswith(("-", "@")) for file in files):
        return None
    words = shlex.split(command)
    args = words[start + 1 :]
    if any(word.startswith("@") for word in args):
        return None
    kept, rest = words[: start + 1], iter(args)
    for word in rest:
        if word in _VALUED:
            value = next(rest, None)
            if not value or value.startswith(("-", "@")):
                return None
            if word == "-n" and not _XDIST_WORKERS.fullmatch(value):
                return None
            kept += [word, value]
        elif word == "--dist":
            mode = next(rest, None)
            if mode not in _XDIST_DIST_MODES:
                return None
            kept += [word, mode]
        elif word.startswith("--dist="):
            if word.partition("=")[2] not in _XDIST_DIST_MODES:
                return None
            kept.append(word)
        elif _FLAG.fullmatch(word):
            kept.append(word)
        elif word.startswith(("-", "@")) or "::" in word:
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


def _imports_candidate(command: str, root: Path, base_root: Path) -> bool:
    """The base can inherit or explicitly receive a path that imports candidate code."""
    pythonpath = os.environ.get("PYTHONPATH", "")
    for word in shlex.split(command)[:pytest_at(command)]:
        if word.startswith("PYTHONPATH="):
            pythonpath = word.partition("=")[2]
    candidate_root = root.resolve()
    return any(
        (base_root / part).resolve().is_relative_to(candidate_root)
        for part in pythonpath.split(os.pathsep)
    )


def _declared_packages(root: Path, base_root: Path) -> set[str]:
    """Only blame the environment for external imports declared in an unchanged manifest."""
    source = base_root / "pyproject.toml"
    candidate = root / "pyproject.toml"
    if any(p.is_symlink() or not p.is_file() or p.stat().st_size > 512_000
           for p in (source, candidate)):
        return set()
    raw = source.read_bytes()
    if raw != candidate.read_bytes():
        return set()
    try:
        project = tomllib.loads(raw.decode())["project"]
        groups = [project.get("dependencies", [])]
        groups.extend(project.get("optional-dependencies", {}).values())
    except (ValueError, KeyError, TypeError, AttributeError):
        return set()
    return {
        match[0].lower().replace("-", "_")
        for group in groups if isinstance(group, list)
        for requirement in group if isinstance(requirement, str)
        if (match := re.match(r"[a-zA-Z0-9._-]+", requirement))
    }


def failures_on_base(
    results: Sequence[CommandCheckResult],
    root: Path,
    base_root: Path,
    run: Callable[[Path, str], CommandCheckResult | None],
) -> tuple[str, ...]:
    """Failing tests of the candidate that fail on the base too, whatever the reason."""
    return compare_base_failures(results, root, base_root, run).shared


def compare_base_failures(
    results: Sequence[CommandCheckResult],
    root: Path,
    base_root: Path,
    run: Callable[[Path, str], CommandCheckResult | None],
) -> BaseFailures:
    """Compare pytest on the base, including a blocker only when it is the sole failure."""
    shared: list[str] = []
    missing_packages: tuple[str, ...] = ()
    failed_count = sum(not result.passed for result in results)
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
        if command and _imports_candidate(failed.command, root, base_root):
            continue
        base = run(base_root, command) if command else None
        known = set(_failing(base)) if base is not None else set()
        shared += [test for test in tests if test in known]
        if failed_count == 1 and base is not None:
            blocker = _collection_blocker(failed)
            if (
                blocker and blocker.keys() == files.keys()
                and blocker == _collection_blocker(base)
                and set(blocker.values()) <= _declared_packages(root, base_root)
            ):
                missing_packages = tuple(sorted(set(blocker.values())))
    return BaseFailures(tuple(dict.fromkeys(shared)), missing_packages)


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


def explain_collection_blocker(packages: Sequence[str], failure: str) -> str:
    displayed = ", ".join(packages)
    return (
        f"{BASE_NOTICE} pytest stopped during collection with missing packages ({displayed}). "
        "Restore the dependencies in the check environment and retry verification.\n"
        f"{failure}"
    )
