"""Contrast a failed verification with the untouched base. Pytest is answered from a recording."""

from pathlib import Path


def break_rule(source: Path) -> None:
    from compass_factory.core import base_failure

    assert base_failure.can_contrast
    base_failure.can_contrast = lambda result, root: False


def observe(data: dict) -> str:
    from compass_factory.core.base_failure import failures_on_base
    from compass_factory.core.models import CommandCheckResult

    def pytest(command: str, failing: list[str]) -> CommandCheckResult:
        lines = [f"FAILED {name} - AssertionError" for name in failing]
        summary = "\n".join(["= short test summary info =", *lines])
        return CommandCheckResult(command, int(bool(failing)), summary, "", 1.0, not failing)

    candidate, base = Path("candidate"), Path("base")
    for root in (candidate, base):
        (root / "tests").mkdir(parents=True, exist_ok=True)
        for name in data["files"]:
            (root / name).write_text("", encoding="utf-8")
    failed = pytest("pytest -q", data["candidate"])
    shared = failures_on_base(
        [failed], candidate, base, lambda root, command: pytest(command, data["base"])
    )
    own = [name for name in data["candidate"] if name not in shared]
    return f"ya fallaba: {len(shared)}; de la entrega: {len(own)}"
