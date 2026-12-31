"""TDD tests for AgyCliRunner using real executable stub scripts in tmp_path."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from compass_factory.adapters.agy_runner import AgyCliRunner
from compass_factory.core.models import RunRequest, RunStatus


def _write_executable_stub(script_path: Path, body: str) -> Path:
    content = f"#!{sys.executable}\n{body}"
    script_path.write_text(content, encoding="utf-8")
    script_path.chmod(0o755)
    return script_path


def test_agy_runner_write_mode_flags_cwd_stdin_and_json_parsing(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    capture_file = tmp_path / "captured_args.json"

    stub = _write_executable_stub(
        tmp_path / "agy_stub.py",
        f"""
import json, os, sys
from pathlib import Path

Path({str(capture_file)!r}).write_text(json.dumps({{
    "argv": sys.argv[1:],
    "cwd": os.getcwd(),
    "stdin": sys.stdin.read(),
}}), encoding="utf-8")

print(json.dumps({{
    "status": "OK",
    "response": "Implemented feature X",
    "usage": {{
        "input_tokens": 1200,
        "output_tokens": 350,
        "cache_read_tokens": 800,
    }},
    "cost_usd": 0.042,
}}))
""",
    )

    runner = AgyCliRunner(binary=str(stub))
    result = runner.run(
        RunRequest(
            workspace_dir=workspace,
            prompt="build task",
            model="claude-sonnet",
            timeout_sec=120,
            read_only=False,
        )
    )

    captured = json.loads(capture_file.read_text(encoding="utf-8"))
    argv = captured["argv"]
    assert argv == [
        "-p",
        "build task",
        "--model",
        "claude-sonnet",
        "--output-format",
        "json",
        "--print-timeout",
        "120s",
        "--dangerously-skip-permissions",
    ]
    assert Path(captured["cwd"]).resolve() == workspace.resolve()
    assert captured["stdin"] == ""

    assert result.status == RunStatus.SUCCESS
    assert result.exit_code == 0
    assert result.output == "Implemented feature X"
    assert result.input_tokens == 1200
    assert result.output_tokens == 350
    assert result.cached_tokens == 800
    assert result.cost_usd == 0.042
    assert result.runner == "agy"
    assert result.model == "claude-sonnet"


def test_agy_runner_read_only_sandbox_and_default_model_and_json_error(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    capture_file = tmp_path / "captured_ro.json"

    stub = _write_executable_stub(
        tmp_path / "agy_ro_stub.py",
        f"""
import json, sys
from pathlib import Path

Path({str(capture_file)!r}).write_text(json.dumps(sys.argv[1:]), encoding="utf-8")
print(json.dumps({{
    "status": "ERROR",
    "error": "Tool failure inside sandbox",
    "usage": {{"input_tokens": 10, "output_tokens": 5, "cached_tokens": 2}},
}}))
""",
    )

    runner = AgyCliRunner(binary=str(stub))
    result = runner.run(
        RunRequest(
            workspace_dir=workspace,
            prompt="audit diff",
            model="default",
            timeout_sec=60,
            read_only=True,
        )
    )

    argv = json.loads(capture_file.read_text(encoding="utf-8"))
    assert "--dangerously-skip-permissions" not in argv
    assert "--model" not in argv
    assert argv == [
        "-p",
        "audit diff",
        "--output-format",
        "json",
        "--print-timeout",
        "60s",
        "--sandbox",
    ]

    assert result.status == RunStatus.ERROR
    assert result.error == "Tool failure inside sandbox"
    assert result.cached_tokens == 2


def test_agy_runner_detects_cooldown_timeout_and_missing_binary(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    cooldown_stub = _write_executable_stub(
        tmp_path / "agy_429.py",
        """
import sys
sys.stderr.write("429 RESOURCE_EXHAUSTED: try again in 3 minutes\\n")
sys.exit(1)
""",
    )
    cooldown_result = AgyCliRunner(binary=str(cooldown_stub)).run(
        RunRequest(workspace_dir=workspace, prompt="hello", timeout_sec=10)
    )
    assert cooldown_result.status == RunStatus.COOLDOWN
    assert cooldown_result.retry_after_sec == 180
    assert cooldown_result.exit_code == 1

    timeout_stub = _write_executable_stub(
        tmp_path / "agy_slow.py",
        """
import time
time.sleep(5)
""",
    )
    timeout_result = AgyCliRunner(binary=str(timeout_stub)).run(
        RunRequest(workspace_dir=workspace, prompt="hello", timeout_sec=1)
    )
    assert timeout_result.status == RunStatus.TIMEOUT
    assert timeout_result.exit_code == -1

    missing_result = AgyCliRunner(binary="nonexistent-agy-cli-xyz").run(
        RunRequest(workspace_dir=workspace, prompt="hello", timeout_sec=5)
    )
    assert missing_result.status == RunStatus.ERROR
    assert missing_result.exit_code == 127
    assert missing_result.error is not None
    assert "nonexistent-agy-cli-xyz" in missing_result.error


def test_a_read_only_turn_in_the_container_relies_on_the_mount(tmp_path: Path) -> None:
    from compass_factory.adapters.docker_runner import DockerAgentRunner
    from compass_factory.core.models import DockerRunnerConfig

    docker = DockerAgentRunner(AgyCliRunner(), DockerRunnerConfig(enabled=True, image="runner"))
    for read_only, mode in ((True, "ro"), (False, "rw")):
        request = RunRequest(workspace_dir=tmp_path, prompt="look", read_only=read_only)
        cmd = docker.build_docker_command(request, container_name="c")
        assert f"{tmp_path}:/workspace:{mode}" in cmd
        assert "--dangerously-skip-permissions" in cmd and "--sandbox" not in cmd
