"""TDD tests for RunnerRegistry, execution models, detect_cooldown, and execute_subprocess."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from compass_factory.adapters.runner_common import (
    DEFAULT_COOLDOWN_SEC,
    detect_cooldown,
    execute_subprocess,
)
from compass_factory.core.models import (
    RoleRoutingConfig,
    RunRequest,
    RunResult,
    RunStatus,
)
from compass_factory.core.registry import (
    RunnerRegistry,
    UnknownRoleError,
    UnknownRunnerError,
)
from compass_factory.ports.agent_runner import AgentRunnerPort


class _FakeRunner:
    def __init__(self, name: str) -> None:
        self.name = name

    def run(self, request: RunRequest) -> RunResult:
        return RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output=f"ran:{request.prompt}",
            runner=self.name,
            model=request.model,
        )


def test_execution_models_defaults_and_immutability(tmp_path: Path) -> None:
    req = RunRequest(workspace_dir=tmp_path, prompt="implement feature")
    assert req.model == "default"
    assert req.timeout_sec == 900
    assert req.read_only is False
    assert req.env_overrides is None

    res = RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok")
    assert res.input_tokens == 0
    assert res.output_tokens == 0
    assert res.cached_tokens == 0
    assert res.cost_usd == 0.0
    assert res.retry_after_sec is None
    assert res.error is None
    assert RunStatus.COOLDOWN == "cooldown"


def test_runner_registry_registers_lists_and_resolves_roles() -> None:
    registry = RunnerRegistry()
    agy_stub: AgentRunnerPort = _FakeRunner("agy")
    opencode_stub: AgentRunnerPort = _FakeRunner("opencode")

    registry.register("agy", agy_stub)
    registry.register("opencode", opencode_stub)

    assert registry.list_runners() == ("agy", "opencode")
    assert registry.get("agy") is agy_stub

    roles = {
        "spec_writer": RoleRoutingConfig(runner="agy", model="sonnet"),
        "auditor": RoleRoutingConfig(runner="opencode", model="gpt-5"),
    }
    runner, model = registry.resolve_for_role("auditor", roles)
    assert runner is opencode_stub
    assert model == "gpt-5"


def test_runner_registry_raises_on_unknown_role_or_unknown_runner() -> None:
    registry = RunnerRegistry()
    registry.register("agy", _FakeRunner("agy"))

    roles = {"builder": RoleRoutingConfig(runner="missing-runner", model="default")}

    with pytest.raises(UnknownRoleError):
        registry.resolve_for_role("nonexistent", roles)

    with pytest.raises(UnknownRunnerError):
        registry.resolve_for_role("builder", roles)

    with pytest.raises(UnknownRunnerError):
        registry.get("missing-runner")


@pytest.mark.parametrize(
    ("stdout", "stderr", "exit_code", "expected"),
    [
        ("", "HTTP 429 Too Many Requests\nRetry-After: 120", 1, 120),
        ("Error: RESOURCE_EXHAUSTED. Try again in 5 minutes.", "", 1, 300),
        ("", "rate limit hit, reset in 2h", 1, 7200),
        ("", "quota exceeded; retry in 45s", 1, 45),
        ("", "window exhausted", 1, DEFAULT_COOLDOWN_SEC),
        (
            "Discussing HTTP 429 rate limit handling in docs without failing.",
            "",
            0,
            None,
        ),
        (
            json.dumps({"status": "ERROR", "error": "429 RESOURCE_EXHAUSTED, retry in 30s"}),
            "",
            0,
            30,
        ),
        ("normal failure without quota signal", "syntax error", 2, None),
    ],
)
def test_detect_cooldown_parses_durations_and_avoids_false_positives(
    stdout: str,
    stderr: str,
    exit_code: int,
    expected: int | None,
) -> None:
    assert detect_cooldown(stdout=stdout, stderr=stderr, exit_code=exit_code) == expected


def test_execute_subprocess_handles_success_env_timeout_and_missing_binary(
    tmp_path: Path,
) -> None:
    # Success with cwd, stdin closed, and env_overrides
    outcome = execute_subprocess(
        cmd=[
            sys.executable,
            "-c",
            "import os, sys; print(os.getcwd()); print(os.environ['CF_TEST_ENV']); "
            "print(repr(sys.stdin.read()))",
        ],
        cwd=tmp_path,
        timeout_sec=5,
        env_overrides={"CF_TEST_ENV": "value-123"},
    )
    assert outcome.exit_code == 0
    assert not outcome.timed_out
    assert not outcome.not_found
    lines = outcome.stdout.strip().splitlines()
    assert Path(lines[0]).resolve() == tmp_path.resolve()
    assert lines[1] == "value-123"
    assert lines[2] == "''"

    # Timeout cleans up process group cleanly
    timeout_outcome = execute_subprocess(
        cmd=[sys.executable, "-c", "import time; time.sleep(5)"],
        cwd=tmp_path,
        timeout_sec=1,
    )
    assert timeout_outcome.timed_out is True
    assert timeout_outcome.exit_code == -1

    # Missing binary returns not_found and exit_code 127
    missing_outcome = execute_subprocess(
        cmd=["definitely-nonexistent-binary-xyz-12345"],
        cwd=tmp_path,
        timeout_sec=5,
    )
    assert missing_outcome.not_found is True
    assert missing_outcome.exit_code == 127
