"""Real normalization of a finished CLI process, from its recorded output."""

from pathlib import Path


def break_rule(source: Path) -> None:
    from compass_factory.adapters import runner_common

    runner_common.is_hard_quota_exhausted = lambda text: False


def observe(data: dict) -> str:
    from compass_factory.adapters import runner_common as rules
    from compass_factory.core.models import RunRequest

    outcome = rules.SubprocessOutcome(
        exit_code=data["exit_code"],
        stdout=data.get("stdout", ""),
        stderr=data.get("stderr", ""),
        duration_sec=1.0,
        timed_out=data.get("timed_out", False),
        not_found=False,
        error=None,
    )
    result = rules.normalize_subprocess_outcome(
        outcome=outcome,
        runner_name="cli",
        binary="cli",
        request=RunRequest(workspace_dir=Path.cwd(), prompt=""),
        parser=lambda text: rules.ParsedCliPayload(text, 0, 0, 0, 0.0, False, None),
    )
    if getattr(result, "quota_exhausted", False):
        return "parar"
    return {"cooldown": "esperar", "success": "seguir"}.get(result.status.value, "error")
