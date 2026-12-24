"""TDD tests for CLI governance commands and `factory worker`."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from compass_factory.cli import app

runner = CliRunner()


def _init_git_repo(repo_path: Path, *, marker_name: str = "README.md") -> None:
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
    (repo_path / marker_name).write_text("# Demo Repo\n", encoding="utf-8")
    test_cmd_line = json.dumps(
        f'"{sys.executable}" -c "from pathlib import Path; assert Path({marker_name!r}).exists()"'
    )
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


def _install_stub_runners(bin_dir: Path, prompt_log: Path) -> None:
    _write_executable(
        bin_dir / "agy",
        f"""
import json, sys
from pathlib import Path

prompt = sys.argv[2] if len(sys.argv) > 2 else ""
with Path({str(prompt_log)!r}).open("a", encoding="utf-8") as fh:
    fh.write(prompt + "\\n---\\n")

if "Stage: build" in prompt:
    Path("built.py").write_text("BUILT = True\\n", encoding="utf-8")

print(json.dumps({{
    "status": "OK",
    "response": "Stage completed",
    "usage": {{"input_tokens": 20, "output_tokens": 10, "cache_read_tokens": 0}},
    "cost_usd": 0.001,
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
        "tokens": {"input": 10, "output": 5, "cache": {"read": 0}},
        "cost": 0.001,
    },
}))
""",
    )


def test_cli_pause_after_spec_feedback_approve_and_cancel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    db_path = tmp_path / "factory.db"
    wt_dir = tmp_path / "worktrees"
    events_file = tmp_path / "events.jsonl"
    global_cfg = tmp_path / "global.yaml"
    global_cfg.write_text(f"worktree_base_dir: {str(wt_dir)!r}\n", encoding="utf-8")

    bin_dir = tmp_path / "bin"
    prompt_log = tmp_path / "prompts.log"
    _install_stub_runners(bin_dir, prompt_log)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")

    run_res = runner.invoke(
        app,
        [
            "run",
            "--repo",
            str(repo),
            "--task",
            "Build landing",
            "--task-id",
            "cli-gov-1",
            "--global-config",
            str(global_cfg),
            "--db",
            str(db_path),
            "--pause-after-spec",
            "--json",
        ],
    )
    assert run_res.exit_code == 0, run_res.output
    run_payload = json.loads(run_res.stdout)
    assert run_payload["status"] == "AWAITING_APPROVAL"
    assert run_payload["current_stage"] == "spec"

    fb_res = runner.invoke(
        app,
        [
            "feedback",
            "cli-gov-1",
            "--message",
            "Usa diseno minimalista",
            "--repo",
            str(repo),
            "--global-config",
            str(global_cfg),
            "--db",
            str(db_path),
            "--events-file",
            str(events_file),
            "--json",
        ],
    )
    assert fb_res.exit_code == 0, fb_res.output
    fb_payload = json.loads(fb_res.stdout)
    assert fb_payload["status"] == "QUEUED"
    assert fb_payload["current_stage"] == "spec"

    # Error when trying to approve a QUEUED task
    bad_approve = runner.invoke(
        app,
        [
            "approve",
            "cli-gov-1",
            "--repo",
            str(repo),
            "--db",
            str(db_path),
        ],
    )
    assert bad_approve.exit_code == 1

    # Resume spec checkpoint with feedback injected, then approve -> queued at build
    resume_spec = runner.invoke(
        app,
        [
            "resume",
            "cli-gov-1",
            "--repo",
            str(repo),
            "--global-config",
            str(global_cfg),
            "--db",
            str(db_path),
            "--json",
        ],
    )
    # Wait: resume needs --pause-after-spec? No, or if factory.yaml didn't set require_approval,
    # Wait: if we approve directly on AWAITING_APPROVAL or cancel a second task:
    assert resume_spec.exit_code == 0, resume_spec.output
    assert "Usa diseno minimalista" in prompt_log.read_text(encoding="utf-8")

    # Test approve & cancel on an enqueued task with require_approval in factory.yaml
    (repo / "factory.yaml").write_text(
        (repo / "factory.yaml").read_text(encoding="utf-8")
        + "  spec:\n    require_approval: true\n",
        encoding="utf-8",
    )
    run2 = runner.invoke(
        app,
        [
            "run",
            "--repo",
            str(repo),
            "--task",
            "Second task",
            "--task-id",
            "cli-gov-2",
            "--global-config",
            str(global_cfg),
            "--db",
            str(db_path),
            "--json",
        ],
    )
    assert run2.exit_code == 0, run2.output
    assert json.loads(run2.stdout)["status"] == "AWAITING_APPROVAL"

    app_res = runner.invoke(
        app,
        [
            "approve",
            "cli-gov-2",
            "--repo",
            str(repo),
            "--global-config",
            str(global_cfg),
            "--db",
            str(db_path),
            "--note",
            "Spec approved",
            "--events-file",
            str(events_file),
            "--json",
        ],
    )
    assert app_res.exit_code == 0, app_res.output
    app_payload = json.loads(app_res.stdout)
    assert app_payload["status"] == "QUEUED"
    assert app_payload["current_stage"] == "build"

    cancel_res = runner.invoke(
        app,
        [
            "cancel",
            "cli-gov-2",
            "--repo",
            str(repo),
            "--global-config",
            str(global_cfg),
            "--db",
            str(db_path),
            "--reason",
            "Aborted by operator",
            "--cleanup-worktree",
            "--events-file",
            str(events_file),
            "--json",
        ],
    )
    assert cancel_res.exit_code == 0, cancel_res.output
    cancel_payload = json.loads(cancel_res.stdout)
    assert cancel_payload["status"] == "CANCELLED"
    assert not (wt_dir / "cli-gov-2").exists()

    # Missing task returns exit code 1
    missing_res = runner.invoke(app, ["cancel", "does-not-exist", "--db", str(db_path)])
    assert missing_res.exit_code == 1

    # Events file contains valid JSONL lines for feedback, approve, cancel
    event_types = [
        json.loads(line)["event_type"]
        for line in events_file.read_text(encoding="utf-8").splitlines()
    ]
    assert event_types == ["task_feedback", "task_approved", "task_cancelled"]


def test_cli_worker_once_and_max_tasks_writes_events_jsonl(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo_a = tmp_path / "repo_a"
    repo_b = tmp_path / "repo_b"
    _init_git_repo(repo_a, marker_name="MARKER_A.md")
    _init_git_repo(repo_b, marker_name="MARKER_B.md")

    db_path = tmp_path / "factory.db"
    wt_dir = tmp_path / "worktrees"
    events_file = tmp_path / "worker_events.jsonl"
    global_cfg = tmp_path / "global.yaml"
    global_cfg.write_text(
        f"worktree_base_dir: {str(wt_dir)!r}\n"
        "budget: {max_order_calls: 20, max_month_calls: 100}\n", encoding="utf-8"
    )

    bin_dir = tmp_path / "bin"
    _install_stub_runners(bin_dir, tmp_path / "prompts.log")
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")

    for tid, target_repo in (("w-1", repo_a), ("w-2", repo_b), ("w-3", repo_a)):
        enq = runner.invoke(
            app,
            [
                "run",
                "--repo",
                str(target_repo),
                "--task",
                f"Task {tid}",
                "--task-id",
                tid,
                "--global-config",
                str(global_cfg),
                "--db",
                str(db_path),
                "--enqueue-only",
            ],
        )
        assert enq.exit_code == 0, enq.output

    worker_once = runner.invoke(
        app,
        [
            "worker",
            "--repo",
            str(repo_a),
            "--global-config",
            str(global_cfg),
            "--db",
            str(db_path),
            "--once",
            "--events-file",
            str(events_file),
            "--json",
        ],
    )
    assert worker_once.exit_code == 0, worker_once.output
    once_payload = json.loads(worker_once.stdout)
    assert once_payload["processed_tasks"] == 1
    assert once_payload["completed_tasks"] == 1
    assert once_payload["last_task_id"] == "w-1"

    worker_two = runner.invoke(
        app,
        [
            "worker",
            "--repo",
            str(repo_a),
            "--global-config",
            str(global_cfg),
            "--db",
            str(db_path),
            "--max-tasks",
            "2",
            "--poll-interval",
            "0.0",
            "--events-file",
            str(events_file),
            "--json",
        ],
    )
    assert worker_two.exit_code == 0, worker_two.output
    two_payload = json.loads(worker_two.stdout)
    assert two_payload["processed_tasks"] == 2
    assert two_payload["completed_tasks"] == 2
    assert two_payload["last_task_id"] == "w-3"

    events = [
        json.loads(line) for line in events_file.read_text(encoding="utf-8").splitlines()
    ]
    completed_events = [e for e in events if e["event_type"] == "task_completed"]
    assert [e["task_id"] for e in completed_events] == ["w-1", "w-2", "w-3"]
    assert any(e["event_type"] == "stage_started" for e in events)

    # Human summary table on empty queue & invalid feedback exit code 1
    idle_human = runner.invoke(
        app,
        [
            "worker",
            "--repo",
            str(repo_a),
            "--global-config",
            str(global_cfg),
            "--db",
            str(db_path),
            "--once",
            "--no-recover-running",
        ],
    )
    assert idle_human.exit_code == 0, idle_human.output
    assert "Worker Run Summary" in idle_human.output

    bad_fb = runner.invoke(
        app,
        [
            "feedback",
            "w-1",
            "--message",
            "Try again",
            "--db",
            str(db_path),
        ],
    )
    assert bad_fb.exit_code == 1
