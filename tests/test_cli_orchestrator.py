"""TDD tests for CLI commands `factory run`, `factory resume`, and `factory logs`."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from typer.testing import CliRunner

from compass_factory.cli import app

runner = CliRunner()


def _init_git_repo(repo_path: Path) -> None:
    """Create a real Git repository with a baseline commit and factory.yaml."""
    repo_path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.name", "Test User"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )
    (repo_path / "README.md").write_text("# Demo Repo\n", encoding="utf-8")
    test_cmd_line = json.dumps(f'"{sys.executable}" -c "print(123)"')
    (repo_path / "factory.yaml").write_text(
        f"""
commands:
  test_cmd: {test_cmd_line}
  lint_cmd: "N/A"
  e2e_cmd: "N/A"
stage_overrides:
  check:
    commands: ["test_cmd"]
""",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "Initial commit"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )


def _write_executable(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
    path.chmod(0o755)
    return path


def _install_stub_runners(
    bin_dir: Path,
    state_file: Path,
    *,
    cooldown_on_build_once: bool = False,
    always_fail_build: bool = False,
) -> None:
    _write_executable(
        bin_dir / "agy",
        f"""
import json, sys
from pathlib import Path

if "--version" in sys.argv[1:]:
    print("agy 0.0.0")
    sys.exit(0)

prompt = sys.argv[2] if len(sys.argv) > 2 else ""
state_path = Path({str(state_file)!r})
count = int(state_path.read_text()) + 1 if state_path.exists() else 1
state_path.write_text(str(count))

if {always_fail_build!r} and "Stage: build" in prompt:
    sys.stderr.write("build fatal error\\n")
    sys.exit(1)

if {cooldown_on_build_once!r} and "Stage: build" in prompt and count == 2:
    sys.stderr.write("429 RESOURCE_EXHAUSTED retry in 60s\\n")
    sys.exit(1)

if "Stage: build" in prompt:
    Path("built.py").write_text("BUILT = True\\n", encoding="utf-8")

print(json.dumps({{
    "status": "OK",
    "response": "Stage completed",
    "usage": {{"input_tokens": 50, "output_tokens": 20, "cache_read_tokens": 10}},
    "cost_usd": 0.005,
}}))
""",
    )
    _write_executable(
        bin_dir / "opencode",
        """
import json
print(json.dumps({"type": "text", "part": {"text": "Audit ok.\\nVERDICT: APPROVED"}}))
print(json.dumps({
    "type": "step_finish",
    "part": {
        "tokens": {"input": 30, "output": 10, "cache": {"read": 0}},
        "cost": 0.002,
    },
}))
""",
    )


def test_cli_run_enqueue_only_and_end_to_end_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    db_path = tmp_path / "factory.db"
    wt_dir = tmp_path / "worktrees"
    global_cfg = tmp_path / "global.yaml"
    global_cfg.write_text(
        f"worktree_base_dir: {str(wt_dir)!r}\n",
        encoding="utf-8",
    )

    bin_dir = tmp_path / "bin"
    _install_stub_runners(bin_dir, tmp_path / "calls.txt")
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")

    enqueue_res = runner.invoke(
        app,
        [
            "run",
            "--repo",
            str(repo),
            "--task",
            "Queued only task",
            "--task-id",
            "cli-q1",
            "--global-config",
            str(global_cfg),
            "--db",
            str(db_path),
            "--enqueue-only",
            "--json",
        ],
    )
    assert enqueue_res.exit_code == 0, enqueue_res.output
    enqueued_payload = json.loads(enqueue_res.stdout)
    assert enqueued_payload["task_id"] == "cli-q1"
    assert enqueued_payload["status"] == "QUEUED"

    run_res = runner.invoke(
        app,
        [
            "run",
            "--repo",
            str(repo),
            "--task",
            "Build feature X",
            "--task-id",
            "cli-run-1",
            "--global-config",
            str(global_cfg),
            "--db",
            str(db_path),
            "--json",
        ],
    )
    assert run_res.exit_code == 0, run_res.output
    payload = json.loads(run_res.stdout)
    assert payload["task_id"] == "cli-run-1"
    assert payload["status"] == "COMPLETED"
    assert payload["branch_name"] == "factory/cli-run-1"
    assert [s["stage_id"] for s in payload["steps"]] == [
        "spec",
        "build",
        "check",
        "code_audit",
        "consolidate",
        "risk_gate",
    ]


def test_cli_resume_and_logs_and_failure_exit_codes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    db_path = tmp_path / "factory.db"
    wt_dir = tmp_path / "worktrees"
    global_cfg = tmp_path / "global.yaml"
    global_cfg.write_text(
        f"worktree_base_dir: {str(wt_dir)!r}\n",
        encoding="utf-8",
    )

    bin_dir = tmp_path / "bin"
    _install_stub_runners(bin_dir, tmp_path / "calls.txt", cooldown_on_build_once=True)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")

    paused_res = runner.invoke(
        app,
        [
            "run",
            "--repo",
            str(repo),
            "--task",
            "Cooldown flow",
            "--task-id",
            "cli-cd-1",
            "--global-config",
            str(global_cfg),
            "--db",
            str(db_path),
            "--json",
        ],
    )
    assert paused_res.exit_code == 0, paused_res.output
    paused_payload = json.loads(paused_res.stdout)
    assert paused_payload["status"] == "PAUSED_COOLDOWN"
    assert paused_payload["paused_from_stage"] == "build"

    future_iso = (datetime.now(UTC) + timedelta(minutes=10)).isoformat()
    resume_res = runner.invoke(
        app,
        [
            "resume",
            "--repo",
            str(repo),
            "--global-config",
            str(global_cfg),
            "--db",
            str(db_path),
            "--now",
            future_iso,
            "--json",
        ],
    )
    assert resume_res.exit_code == 0, resume_res.output
    resumed_payload = json.loads(resume_res.stdout)
    assert resumed_payload["task_id"] == "cli-cd-1"
    assert resumed_payload["status"] == "COMPLETED"

    logs_json = runner.invoke(app, ["logs", "cli-cd-1", "--db", str(db_path), "--json"])
    assert logs_json.exit_code == 0, logs_json.output
    logs_payload = json.loads(logs_json.stdout)
    assert logs_payload["task_id"] == "cli-cd-1"
    assert len(logs_payload["steps"]) == 7

    logs_human = runner.invoke(app, ["logs", "cli-cd-1", "--db", str(db_path)])
    assert logs_human.exit_code == 0
    assert "cli-cd-1" in logs_human.stdout
    assert "Step Runs" in logs_human.stdout

    missing_logs = runner.invoke(app, ["logs", "nonexistent-task", "--db", str(db_path)])
    assert missing_logs.exit_code == 1

    # Empty queue resume exits 0 with clear message
    empty_resume = runner.invoke(
        app,
        [
            "resume",
            "--repo",
            str(repo),
            "--global-config",
            str(global_cfg),
            "--db",
            str(db_path),
        ],
    )
    assert empty_resume.exit_code == 0
    assert "No runnable tasks in queue." in empty_resume.stdout

    # Explicit task_id resume on queued task runs and completes with human table output
    queued_res = runner.invoke(
        app,
        [
            "run",
            "--repo",
            str(repo),
            "--task",
            "Explicit resume task",
            "--task-id",
            "cli-explicit-1",
            "--global-config",
            str(global_cfg),
            "--db",
            str(db_path),
            "--enqueue-only",
        ],
    )
    assert queued_res.exit_code == 0
    explicit_resume = runner.invoke(
        app,
        [
            "resume",
            "cli-explicit-1",
            "--repo",
            str(repo),
            "--global-config",
            str(global_cfg),
            "--db",
            str(db_path),
        ],
    )
    assert explicit_resume.exit_code == 0
    assert "COMPLETED" in explicit_resume.stdout

    # Failed task run returns exit code 1
    fail_bin = tmp_path / "fail-bin"
    _install_stub_runners(fail_bin, tmp_path / "fail-calls.txt", always_fail_build=True)
    monkeypatch.setenv("PATH", f"{fail_bin}{os.pathsep}{os.environ.get('PATH', '')}")

    fail_res = runner.invoke(
        app,
        [
            "run",
            "--repo",
            str(repo),
            "--task",
            "Failing task",
            "--task-id",
            "cli-fail-1",
            "--global-config",
            str(global_cfg),
            "--db",
            str(db_path),
            "--json",
        ],
    )
    assert fail_res.exit_code == 1
    fail_payload = json.loads(fail_res.stdout)
    assert fail_payload["status"] == "FAILED"
