"""TDD tests for OpenCodeCliRunner and build_default_runner_registry."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from compass_factory.adapters.config_loader import CascadeConfigLoader
from compass_factory.adapters.opencode_runner import OpenCodeCliRunner
from compass_factory.adapters.runner_factory import build_default_runner_registry
from compass_factory.core.models import RunRequest, RunStatus


def _write_executable_stub(script_path: Path, body: str) -> Path:
    content = f"#!{sys.executable}\n{body}"
    script_path.write_text(content, encoding="utf-8")
    script_path.chmod(0o755)
    return script_path


def test_opencode_runner_write_mode_parses_ndjson_with_noise_lines(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    capture_file = tmp_path / "captured_opencode.json"

    stub = _write_executable_stub(
        tmp_path / "opencode_stub.py",
        f"""
import json, os, sys
from pathlib import Path

Path({str(capture_file)!r}).write_text(json.dumps({{
    "argv": sys.argv[1:],
    "cwd": os.getcwd(),
    "stdin": sys.stdin.read(),
}}), encoding="utf-8")

print("INFO starting opencode session...")
print(json.dumps({{"type": "step_start", "part": {{"id": "s1"}}}}))
print(json.dumps({{"type": "text", "part": {{"text": "Step 1 done. "}}}}))
print(json.dumps({{
    "type": "step_finish",
    "part": {{
        "tokens": {{"input": 400, "output": 100, "cache": {{"read": 250}}}},
        "cost": 0.015,
    }},
}}))
print("DEBUG non-json diagnostic line")
print(json.dumps({{"type": "text", "part": {{"text": "Step 2 done."}}}}))
print(json.dumps({{
    "type": "step_finish",
    "part": {{
        "tokens": {{"input": 600, "output": 150, "cache": {{"read": 350}}}},
        "cost": 0.025,
    }},
}}))
""",
    )

    runner = OpenCodeCliRunner(binary=str(stub))
    result = runner.run(
        RunRequest(
            workspace_dir=workspace,
            prompt="review changes",
            model="openai/gpt-5",
            timeout_sec=120,
            read_only=False,
        )
    )

    captured = json.loads(capture_file.read_text(encoding="utf-8"))
    assert captured["argv"] == [
        "run",
        "--format",
        "json",
        "--dir",
        str(workspace),
        "--auto",
        "-m",
        "openai/gpt-5",
        "review changes",
    ]
    assert Path(captured["cwd"]).resolve() == workspace.resolve()
    assert captured["stdin"] == ""

    assert result.status == RunStatus.SUCCESS
    assert result.exit_code == 0
    assert result.output == "Step 1 done. Step 2 done."
    assert result.input_tokens == 1000
    assert result.output_tokens == 250
    assert result.cached_tokens == 600
    assert round(result.cost_usd, 6) == 0.04
    assert result.runner == "opencode"
    assert result.model == "openai/gpt-5"


def test_opencode_runner_read_only_and_default_model_flags(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    capture_file = tmp_path / "captured_opencode_ro.json"

    stub = _write_executable_stub(
        tmp_path / "opencode_ro_stub.py",
        f"""
import json, sys
from pathlib import Path

Path({str(capture_file)!r}).write_text(json.dumps(sys.argv[1:]), encoding="utf-8")
print(json.dumps({{"type": "text", "part": {{"text": "APPROVED"}}}}))
""",
    )

    runner = OpenCodeCliRunner(binary=str(stub))
    result = runner.run(
        RunRequest(
            workspace_dir=workspace,
            prompt="audit repo",
            model="default",
            timeout_sec=60,
            read_only=True,
        )
    )

    argv = json.loads(capture_file.read_text(encoding="utf-8"))
    assert "--auto" not in argv
    assert "-m" not in argv
    assert argv == ["run", "--format", "json", "--dir", str(workspace), "audit repo"]
    assert result.status == RunStatus.SUCCESS
    assert result.output == "APPROVED"


def test_opencode_runner_detects_cooldown_timeout_and_missing_binary(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    cooldown_stub = _write_executable_stub(
        tmp_path / "opencode_429.py",
        """
import sys
sys.stderr.write("429 window exhausted; retry in 90s\\n")
sys.exit(1)
""",
    )
    cooldown_result = OpenCodeCliRunner(binary=str(cooldown_stub)).run(
        RunRequest(workspace_dir=workspace, prompt="run", timeout_sec=10)
    )
    assert cooldown_result.status == RunStatus.COOLDOWN
    assert cooldown_result.retry_after_sec == 90

    timeout_stub = _write_executable_stub(
        tmp_path / "opencode_slow.py",
        """
import time
time.sleep(5)
""",
    )
    timeout_result = OpenCodeCliRunner(binary=str(timeout_stub)).run(
        RunRequest(workspace_dir=workspace, prompt="run", timeout_sec=1)
    )
    assert timeout_result.status == RunStatus.TIMEOUT
    assert timeout_result.exit_code == -1

    missing_result = OpenCodeCliRunner(binary="nonexistent-opencode-cli-xyz").run(
        RunRequest(workspace_dir=workspace, prompt="run", timeout_sec=5)
    )
    assert missing_result.status == RunStatus.ERROR
    assert missing_result.exit_code == 127
    assert missing_result.error is not None
    assert "nonexistent-opencode-cli-xyz" in missing_result.error


def test_build_default_runner_registry_resolves_factory_example_roles(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parent.parent
    example_yaml = repo_root / "factory.example.yaml"

    target_repo = tmp_path / "sample-repo"
    target_repo.mkdir()
    config = CascadeConfigLoader().load(repo_path=target_repo, global_config_path=example_yaml)

    registry = build_default_runner_registry()
    assert registry.list_runners() == ("agy", "claude", "codex", "opencode")

    spec_runner, spec_model = registry.resolve_for_role("spec_writer", config.roles)
    builder_runner, builder_model = registry.resolve_for_role("builder", config.roles)
    auditor_runner, auditor_model = registry.resolve_for_role("auditor", config.roles)

    assert spec_runner.name == "agy"
    assert spec_model == "default"
    assert builder_runner.name == "agy"
    assert builder_model == "default"
    assert auditor_runner.name == "opencode"
    assert auditor_model == "default"
