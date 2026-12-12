"""TDD tests for ClaudeCliRunner, CodexCliRunner, cooldown JSON, and Docker compatibility."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from compass_factory.adapters.claude_runner import ClaudeCliRunner
from compass_factory.adapters.codex_runner import CodexCliRunner
from compass_factory.adapters.docker_runner import DockerAgentRunner
from compass_factory.adapters.runner_common import detect_cooldown
from compass_factory.adapters.runner_factory import build_default_runner_registry
from compass_factory.core.models import DockerRunnerConfig, RunRequest, RunStatus


def _write_executable_stub(script_path: Path, body: str) -> Path:
    content = f"#!{sys.executable}\n{body}"
    script_path.write_text(content, encoding="utf-8")
    script_path.chmod(0o755)
    return script_path


def test_claude_runner_write_mode_flags_cwd_stdin_and_json_parsing(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    capture_file = tmp_path / "captured_claude.json"

    stub = _write_executable_stub(
        tmp_path / "claude_stub.py",
        f"""
import json, os, sys
from pathlib import Path

import pytest

Path({str(capture_file)!r}).write_text(json.dumps({{
    "argv": sys.argv[1:],
    "cwd": os.getcwd(),
    "stdin": sys.stdin.read(),
}}), encoding="utf-8")

print(json.dumps({{
    "type": "result",
    "subtype": "success",
    "is_error": False,
    "result": "Implemented feature via Claude",
    "usage": {{
        "input_tokens": 1500,
        "output_tokens": 420,
        "cache_read_input_tokens": 900,
    }},
    "total_cost_usd": 0.055,
}}))
""",
    )

    runner = ClaudeCliRunner(binary=str(stub))
    result = runner.run(
        RunRequest(
            workspace_dir=workspace,
            prompt="build feature",
            model="claude-sonnet-4-5",
            timeout_sec=120,
            read_only=False,
        )
    )

    captured = json.loads(capture_file.read_text(encoding="utf-8"))
    assert captured["argv"] == [
        "-p",
        "build feature",
        "--output-format",
        "json",
        "--model",
        "claude-sonnet-4-5",
        "--dangerously-skip-permissions",
    ]
    assert Path(captured["cwd"]).resolve() == workspace.resolve()
    assert captured["stdin"] == ""

    assert result.status == RunStatus.SUCCESS
    assert result.exit_code == 0
    assert result.output == "Implemented feature via Claude"
    assert result.input_tokens == 1500
    assert result.output_tokens == 420
    assert result.cached_tokens == 900
    assert round(result.cost_usd, 6) == 0.055
    assert result.runner == "claude"
    assert result.model == "claude-sonnet-4-5"

    # Also test fallback fields: response/cache_read_tokens/cost_usd
    fallback_parsed = runner.parse_stdout(
        json.dumps(
            {
                "response": "Fallback response",
                "usage": {"input_tokens": 10, "output_tokens": 20, "cache_read_tokens": 5},
                "cost_usd": 0.002,
            }
        )
    )
    assert fallback_parsed.output == "Fallback response"
    assert fallback_parsed.cached_tokens == 5
    assert round(fallback_parsed.cost_usd, 6) == 0.002


def test_claude_runner_read_only_default_model_errors_cooldown_timeout_and_missing(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    capture_file = tmp_path / "captured_claude_ro.json"

    ro_error_stub = _write_executable_stub(
        tmp_path / "claude_ro_stub.py",
        f"""
import json, sys
from pathlib import Path

import pytest

Path({str(capture_file)!r}).write_text(json.dumps(sys.argv[1:]), encoding="utf-8")
print(json.dumps({{
    "type": "result",
    "subtype": "error_during_execution",
    "is_error": True,
    "result": "Tool execution denied in plan mode",
    "usage": {{"input_tokens": 25, "output_tokens": 10, "cached_tokens": 3}},
    "total_cost_usd": 0.001,
}}))
""",
    )

    runner = ClaudeCliRunner(binary=str(ro_error_stub))
    ro_result = runner.run(
        RunRequest(
            workspace_dir=workspace,
            prompt="audit codebase",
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
        "audit codebase",
        "--output-format",
        "json",
        "--permission-mode",
        "plan",
    ]
    assert ro_result.status == RunStatus.ERROR
    assert ro_result.exit_code == 1
    assert ro_result.cached_tokens == 3
    assert "Tool execution denied in plan mode" in (ro_result.error or "")

    # Cooldown via JSON is_error=true even when exit_code == 0
    cooldown_json_stub = _write_executable_stub(
        tmp_path / "claude_429_json.py",
        """
import json
print(json.dumps({
    "type": "result",
    "subtype": "error_during_execution",
    "is_error": True,
    "result": "API Error: 429 rate limit exceeded, retry in 45s",
}))
""",
    )
    cd_res = ClaudeCliRunner(binary=str(cooldown_json_stub)).run(
        RunRequest(workspace_dir=workspace, prompt="run", timeout_sec=10)
    )
    assert cd_res.status == RunStatus.COOLDOWN
    assert cd_res.retry_after_sec == 45

    # Cooldown via non-zero exit code + stderr 429
    cooldown_stderr_stub = _write_executable_stub(
        tmp_path / "claude_429_stderr.py",
        """
import sys
sys.stderr.write("HTTP 429 Too Many Requests: retry after 60s\\n")
sys.exit(1)
""",
    )
    cd_stderr_res = ClaudeCliRunner(binary=str(cooldown_stderr_stub)).run(
        RunRequest(workspace_dir=workspace, prompt="run", timeout_sec=10)
    )
    assert cd_stderr_res.status == RunStatus.COOLDOWN
    assert cd_stderr_res.exit_code == 1
    assert cd_stderr_res.retry_after_sec == 60

    # Ensure normal success mentioning 429 is NOT treated as cooldown
    assert (
        detect_cooldown(
            stdout=json.dumps({"is_error": False, "result": "Fixed 429 rate limit bug."}),
            stderr="",
            exit_code=0,
        )
        is None
    )

    # Timeout
    timeout_stub = _write_executable_stub(
        tmp_path / "claude_slow.py",
        "import time\ntime.sleep(5)\n",
    )
    to_res = ClaudeCliRunner(binary=str(timeout_stub)).run(
        RunRequest(workspace_dir=workspace, prompt="run", timeout_sec=1)
    )
    assert to_res.status == RunStatus.TIMEOUT
    assert to_res.exit_code == -1

    # Missing binary
    missing_res = ClaudeCliRunner(binary="nonexistent-claude-cli-xyz").run(
        RunRequest(workspace_dir=workspace, prompt="run", timeout_sec=5)
    )
    assert missing_res.status == RunStatus.ERROR
    assert missing_res.exit_code == 127
    assert "nonexistent-claude-cli-xyz" in (missing_res.error or "")


def test_codex_runner_write_mode_flags_cwd_and_ndjson_parsing(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    capture_file = tmp_path / "captured_codex.json"

    stub = _write_executable_stub(
        tmp_path / "codex_stub.py",
        f"""
import json, os, sys
from pathlib import Path

import pytest

Path({str(capture_file)!r}).write_text(json.dumps({{
    "argv": sys.argv[1:],
    "cwd": os.getcwd(),
    "stdin": sys.stdin.read(),
}}), encoding="utf-8")

print("DEBUG initializing codex sandbox")
print(json.dumps({{"type": "thread.started", "thread_id": "t-1"}}))
print(json.dumps({{"type": "turn.started"}}))
print(json.dumps({{
    "type": "item.completed",
    "item": {{"id": "i1", "type": "agent_message", "text": "Implemented part 1."}},
}}))
print(json.dumps({{
    "type": "item.completed",
    "item": {{
        "id": "i2",
        "type": "message",
        "content": [{{"type": "output_text", "text": "Implemented part 2."}}],
    }},
}}))
print(json.dumps({{
    "type": "turn.completed",
    "usage": {{
        "input_tokens": 2200,
        "output_tokens": 510,
        "cached_input_tokens": 1100,
    }},
    "cost_usd": 0.031,
}}))
""",
    )

    runner = CodexCliRunner(binary=str(stub))
    result = runner.run(
        RunRequest(
            workspace_dir=workspace,
            prompt="--implement endpoint",
            model="gpt-5-codex",
            timeout_sec=120,
            read_only=False,
        )
    )

    captured = json.loads(capture_file.read_text(encoding="utf-8"))
    assert captured["argv"] == [
        "exec",
        "--json",
        "--ephemeral",
        "-C",
        str(workspace),
        "--sandbox",
        "workspace-write",
        "-m",
        "gpt-5-codex",
        "--",
        "--implement endpoint",
    ]
    assert Path(captured["cwd"]).resolve() == workspace.resolve()
    assert captured["stdin"] == ""

    assert result.status == RunStatus.SUCCESS
    assert result.exit_code == 0
    assert result.output == "Implemented part 2."
    assert result.input_tokens == 2200
    assert result.output_tokens == 510
    assert result.cached_tokens == 1100
    assert round(result.cost_usd, 6) == 0.031
    assert result.runner == "codex"
    assert result.model == "gpt-5-codex"


def test_codex_runner_read_only_default_model_turn_failed_cooldown_timeout_and_missing(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    capture_file = tmp_path / "captured_codex_ro.json"

    ro_stub = _write_executable_stub(
        tmp_path / "codex_ro_stub.py",
        f"""
import json, sys
from pathlib import Path

import pytest

Path({str(capture_file)!r}).write_text(json.dumps(sys.argv[1:]), encoding="utf-8")
print(json.dumps({{
    "type": "item.completed",
    "item": {{"type": "agent_message", "text": "VERDICT: APPROVED"}},
}}))
""",
    )

    runner = CodexCliRunner(binary=str(ro_stub))
    ro_result = runner.run(
        RunRequest(
            workspace_dir=workspace,
            prompt="audit diff",
            model="default",
            timeout_sec=60,
            read_only=True,
        )
    )
    argv = json.loads(capture_file.read_text(encoding="utf-8"))
    assert "-m" not in argv
    assert argv == [
        "exec",
        "--json",
        "--ephemeral",
        "-C",
        str(workspace),
        "--sandbox",
        "read-only",
        "--",
        "audit diff",
    ]
    assert ro_result.status == RunStatus.SUCCESS
    assert ro_result.output == "VERDICT: APPROVED"

    # turn.failed with 429 even at exit_code == 0 -> COOLDOWN
    cooldown_stub = _write_executable_stub(
        tmp_path / "codex_429.py",
        """
import json
print(json.dumps({
    "type": "turn.failed",
    "error": {"message": "429 Too Many Requests; retry after 90s"},
}))
""",
    )
    cd_res = CodexCliRunner(binary=str(cooldown_stub)).run(
        RunRequest(workspace_dir=workspace, prompt="run", timeout_sec=10)
    )
    assert cd_res.status == RunStatus.COOLDOWN
    assert cd_res.retry_after_sec == 90
    assert "429" in (cd_res.error or "")

    # error event without 429 at exit_code == 0 -> ERROR
    err_stub = _write_executable_stub(
        tmp_path / "codex_err.py",
        """
import json
print(json.dumps({"type": "error", "message": "sandbox violation"}))
""",
    )
    err_res = CodexCliRunner(binary=str(err_stub)).run(
        RunRequest(workspace_dir=workspace, prompt="run", timeout_sec=10)
    )
    assert err_res.status == RunStatus.ERROR
    assert err_res.exit_code == 1
    assert "sandbox violation" in (err_res.error or "")

    # Timeout
    timeout_stub = _write_executable_stub(
        tmp_path / "codex_slow.py",
        "import time\ntime.sleep(5)\n",
    )
    to_res = CodexCliRunner(binary=str(timeout_stub)).run(
        RunRequest(workspace_dir=workspace, prompt="run", timeout_sec=1)
    )
    assert to_res.status == RunStatus.TIMEOUT
    assert to_res.exit_code == -1

    # Missing binary
    missing_res = CodexCliRunner(binary="nonexistent-codex-cli-xyz").run(
        RunRequest(workspace_dir=workspace, prompt="run", timeout_sec=5)
    )
    assert missing_res.status == RunStatus.ERROR
    assert missing_res.exit_code == 127
    assert "nonexistent-codex-cli-xyz" in (missing_res.error or "")


def test_default_registry_and_docker_wrapping_for_claude_and_codex(tmp_path: Path) -> None:
    native_reg = build_default_runner_registry()
    assert native_reg.list_runners() == ("agy", "claude", "codex", "opencode")
    assert isinstance(native_reg.get("claude"), ClaudeCliRunner)
    assert isinstance(native_reg.get("codex"), CodexCliRunner)

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    capture_file = tmp_path / "docker_calls.jsonl"

    docker_stub = _write_executable_stub(
        tmp_path / "docker_stub.py",
        f"""
import json, sys
from pathlib import Path

import pytest

argv = sys.argv[1:]
with Path({str(capture_file)!r}).open("a", encoding="utf-8") as fh:
    fh.write(json.dumps(argv) + "\\n")

if argv[0] == "run":
    if "claude" in argv:
        print(json.dumps({{
            "is_error": False,
            "result": "Claude in Docker OK",
            "usage": {{"input_tokens": 100, "output_tokens": 25, "cache_read_input_tokens": 40}},
            "total_cost_usd": 0.012,
        }}))
    elif "codex" in argv:
        print(json.dumps({{
            "type": "item.completed",
            "item": {{"type": "agent_message", "text": "Codex in Docker OK"}},
        }}))
        print(json.dumps({{
            "type": "turn.completed",
            "usage": {{"input_tokens": 200, "output_tokens": 50, "cached_input_tokens": 80}},
            "cost_usd": 0.008,
        }}))
""",
    )

    docker_cfg = DockerRunnerConfig(
        enabled=True,
        image="compass-runner:test",
        workdir_container="/workspace",
    )
    docker_reg = build_default_runner_registry(
        docker_config=docker_cfg,
        docker_binary=str(docker_stub),
    )
    assert docker_reg.list_runners() == ("agy", "claude", "codex", "opencode")

    claude_runner = docker_reg.get("claude")
    codex_runner = docker_reg.get("codex")
    assert isinstance(claude_runner, DockerAgentRunner)
    assert isinstance(codex_runner, DockerAgentRunner)
    assert claude_runner.name == "claude"
    assert codex_runner.name == "codex"
    assert isinstance(claude_runner.inner, ClaudeCliRunner)
    assert isinstance(codex_runner.inner, CodexCliRunner)

    claude_res = claude_runner.run(
        RunRequest(
            workspace_dir=workspace,
            prompt="write code",
            model="claude-opus-4",
            read_only=False,
        )
    )
    assert claude_res.status == RunStatus.SUCCESS
    assert claude_res.output == "Claude in Docker OK"
    assert claude_res.cached_tokens == 40
    assert round(claude_res.cost_usd, 6) == 0.012

    codex_res = codex_runner.run(
        RunRequest(
            workspace_dir=workspace,
            prompt="audit code",
            model="gpt-5-codex",
            read_only=True,
        )
    )
    assert codex_res.status == RunStatus.SUCCESS
    assert codex_res.output == "Codex in Docker OK"
    assert codex_res.cached_tokens == 80
    assert round(codex_res.cost_usd, 6) == 0.008

    calls = [json.loads(line) for line in capture_file.read_text(encoding="utf-8").splitlines()]
    assert len(calls) == 2
    claude_argv, codex_argv = calls
    assert f"{workspace.resolve()}:/workspace:rw" in claude_argv
    assert "--dangerously-skip-permissions" in claude_argv
    assert f"{workspace.resolve()}:/workspace:ro" in codex_argv
    assert "--sandbox" in codex_argv and "read-only" in codex_argv
    # Container workspace path translated to /workspace
    c_idx = codex_argv.index("-C")
    assert codex_argv[c_idx + 1] == "/workspace"


def test_claude_runner_parses_json_event_list_cache_creation_and_list_error(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    list_stub = _write_executable_stub(
        tmp_path / "claude_list_stub.py",
        """
import json

print(json.dumps([
    {"type": "system", "subtype": "init"},
    {
        "type": "result",
        "subtype": "success",
        "is_error": False,
        "result": "ok",
        "usage": {
            "input_tokens": 100,
            "output_tokens": 20,
            "cache_read_input_tokens": 50,
            "cache_creation_input_tokens": 30,
        },
        "total_cost_usd": 0.01,
    },
]))
""",
    )

    res = ClaudeCliRunner(binary=str(list_stub)).run(
        RunRequest(workspace_dir=workspace, prompt="inspect", timeout_sec=30)
    )
    assert res.status == RunStatus.SUCCESS
    assert res.output == "ok"
    assert res.input_tokens == 100
    assert res.output_tokens == 20
    assert res.cached_tokens == 80
    assert round(res.cost_usd, 6) == 0.01

    err_list_stub = _write_executable_stub(
        tmp_path / "claude_err_list_stub.py",
        """
import json

print(json.dumps([
    {"type": "system", "subtype": "init"},
    {"type": "result", "is_error": True, "result": "429 rate limit exceeded"},
]))
""",
    )

    cd_res = ClaudeCliRunner(binary=str(err_list_stub), default_cooldown_sec=45).run(
        RunRequest(workspace_dir=workspace, prompt="inspect", timeout_sec=30)
    )
    assert cd_res.status == RunStatus.COOLDOWN
    assert cd_res.retry_after_sec == 45
    assert "429" in (cd_res.error or "")


def test_codex_final_response_excludes_progress_and_recovered_errors(tmp_path: Path) -> None:
    stub = _write_executable_stub(
        tmp_path / "codex_progress.py",
        """
import json
print(json.dumps({"type": "error", "message": "Reconnecting... 1/5"}))
for text in ["Checking the diff", "VERDICT: APPROVED"]:
    print(json.dumps({
        "type": "item.completed",
        "item": {"type": "agent_message", "text": text},
    }))
print(json.dumps({"type": "turn.completed"}))
""",
    )
    result = CodexCliRunner(binary=str(stub)).run(
        RunRequest(workspace_dir=tmp_path, prompt="audit", timeout_sec=10)
    )
    assert result.status == RunStatus.SUCCESS
    assert result.output == "VERDICT: APPROVED"
    assert "Checking the diff" in result.raw_stdout


def test_codex_progress_only_is_not_a_valid_response(tmp_path: Path) -> None:
    stub = _write_executable_stub(
        tmp_path / "codex_incomplete.py",
        """
import json
print(json.dumps({
    "type": "item.completed",
    "item": {"type": "agent_message", "phase": "commentary", "text": "Checking"},
}))
""",
    )
    result = CodexCliRunner(binary=str(stub)).run(
        RunRequest(workspace_dir=tmp_path, prompt="audit", timeout_sec=10)
    )
    assert result.status == RunStatus.ERROR
    assert result.output == ""


def test_codex_reconnect_cannot_mask_permanent_error() -> None:
    result = CodexCliRunner().parse_stdout(
        """
{"type":"error","message":"Model unavailable"}
{"type":"error","message":"Reconnecting... 1/5"}
{"type":"item.completed","item":{"type":"agent_message","text":"Done"}}
{"type":"turn.completed"}
"""
    )
    assert result.is_error
    assert result.error_message == "Model unavailable"


@pytest.mark.parametrize(
    ("model", "options"),
    [
        ("default", []),
        ("gpt-6-luna", ["-m", "gpt-6-luna"]),
        ("gpt-6-luna@preview", ["-m", "gpt-6-luna@preview"]),
        ("default@low", ["-c", 'model_reasoning_effort="low"']),
        ("default@medium", ["-c", 'model_reasoning_effort="medium"']),
        ("gpt-6-luna@high", ["-c", 'model_reasoning_effort="high"', "-m", "gpt-6-luna"]),
        ("gpt-6-sol@xhigh", ["-c", 'model_reasoning_effort="xhigh"', "-m", "gpt-6-sol"]),
    ],
)
def test_codex_reasoning_effort(tmp_path: Path, model: str, options: list[str]) -> None:
    command = CodexCliRunner().build_command(
        RunRequest(workspace_dir=tmp_path, prompt="inspect", model=model)
    )
    assert command[command.index("--sandbox") + 2 :] == [*options, "--", "inspect"]
