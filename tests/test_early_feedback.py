"""TDD tests for early post-edit feedback (spec 82)."""

from __future__ import annotations

import json
import shlex
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from compass_factory.adapters.claude_ruff_hook import HOOK_SOURCE
from compass_factory.adapters.claude_runner import ClaudeCliRunner
from compass_factory.adapters.config_loader import ConfigLoadError, load_factory_config
from compass_factory.adapters.docker_runner import DockerAgentRunner
from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.core.models import (
    DockerRunnerConfig,
    FactoryConfig,
    PipelineStageConfig,
    PostEditCheck,
    RiskPolicyConfig,
    RoleRoutingConfig,
    RunRequest,
    RunResult,
    RunStatus,
    StageKind,
    TaskStatus,
    TimeoutConfig,
    VerificationCommands,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.core.registry import RunnerRegistry


def _ruff_binary() -> Path:
    candidate = Path(sys.executable).with_name("ruff")
    assert candidate.is_file(), "ruff binary must exist next to the test interpreter"
    return candidate.resolve()


def _run_hook(command: str, payload: dict) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        shlex.split(command),
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        timeout=20,
        check=False,
    )


def _settings_from_command(cmd: list[str]) -> dict:
    index = cmd.index("--settings")
    return json.loads(cmd[index + 1])


def _hook_from_command(cmd: list[str]) -> tuple[str, int, str]:
    settings = _settings_from_command(cmd)
    hook = settings["hooks"]["PostToolUse"][0]
    assert hook["matcher"] == "^(Write|Edit)$"
    entry = hook["hooks"][0]
    assert entry["type"] == "command"
    return entry["command"], entry["timeout"], hook["matcher"]


def _fake_ruff(path: Path, body: str) -> Path:
    path.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
    path.chmod(0o755)
    return path


def _write_global(tmp_path: Path, data: object) -> Path:
    path = tmp_path / "global.yaml"
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return path


def _early_entry(repo: Path, binary: str) -> dict[str, str]:
    return {"repo_path": str(repo), "check": "ruff", "binary": binary}


def test_claude_runner_keeps_args_without_check_and_for_read_only(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    runner = ClaudeCliRunner()
    check = PostEditCheck(check="ruff", binary="/opt/bin/ruff")

    plain = runner.build_command(RunRequest(workspace_dir=workspace, prompt="go"))
    assert "--settings" not in plain
    assert plain == [
        "claude",
        "-p",
        "go",
        "--output-format",
        "json",
        "--dangerously-skip-permissions",
    ]

    read_only = runner.build_command(
        RunRequest(workspace_dir=workspace, prompt="go", read_only=True, post_edit_check=check)
    )
    assert "--settings" not in read_only
    assert "--permission-mode" in read_only


def test_claude_runner_builds_write_hook_settings_with_spaced_root(tmp_path: Path) -> None:
    workspace = tmp_path / "work tree with spaces"
    workspace.mkdir()
    check = PostEditCheck(check="ruff", binary="/opt/my tools/ruff")
    cmd = ClaudeCliRunner().build_command(
        RunRequest(workspace_dir=workspace, prompt="go", post_edit_check=check)
    )

    command, timeout, _matcher = _hook_from_command(cmd)
    assert timeout > 5
    parts = shlex.split(command)
    assert parts[:3] == ["/usr/bin/python3", "-I", "-c"]
    assert parts[3] == HOOK_SOURCE
    assert parts[4] == str(workspace.resolve())
    assert parts[5] == check.binary


def test_real_ruff_hook_reports_f821_and_stays_silent_on_clean_or_f401(tmp_path: Path) -> None:
    root = tmp_path / "project"
    root.mkdir()
    target = root / "mod.py"
    target.write_text("def f():\n    return missing_name\n", encoding="utf-8")
    check = PostEditCheck(check="ruff", binary=str(_ruff_binary()))
    cmd = ClaudeCliRunner().build_command(
        RunRequest(workspace_dir=root, prompt="go", post_edit_check=check)
    )
    command, _timeout, _matcher = _hook_from_command(cmd)
    before = target.read_text(encoding="utf-8")

    reported = _run_hook(command, {"tool_input": {"file_path": str(target)}})
    assert reported.returncode == 0
    assert reported.stderr == ""
    payload = json.loads(reported.stdout)
    assert set(payload) == {"hookSpecificOutput"}
    hook_output = payload["hookSpecificOutput"]
    assert hook_output["hookEventName"] == "PostToolUse"
    context = hook_output["additionalContext"]
    assert "F821" in context
    assert "introducid" in context.lower()
    assert len(context) <= 4000
    assert HOOK_SOURCE not in reported.stdout
    assert target.read_text(encoding="utf-8") == before
    assert not (root / ".ruff_cache").exists()

    target.write_text("VALUE = 1\n", encoding="utf-8")
    clean = _run_hook(command, {"tool_input": {"file_path": "mod.py"}})
    assert clean.returncode == 0
    assert clean.stdout == ""
    assert clean.stderr == ""

    target.write_text("import os\n\nVALUE = 1\n", encoding="utf-8")
    transient = _run_hook(command, {"tool_input": {"file_path": str(target)}})
    assert transient.returncode == 0
    assert transient.stdout == ""
    assert transient.stderr == ""


def test_hook_double_gets_exact_ruff_arguments_cwd_and_relative_paths(tmp_path: Path) -> None:
    root = tmp_path / "project"
    root.mkdir()
    target = root / "pkg" / "mod.pyi"
    target.parent.mkdir()
    target.write_text("x: int\n", encoding="utf-8")
    capture = tmp_path / "capture.json"
    fake = _fake_ruff(
        tmp_path / "ruff double",
        f"""
import json, os, sys
from pathlib import Path
Path({str(capture)!r}).write_text(json.dumps({{
    "argv": sys.argv[1:], "cwd": os.getcwd()
}}), encoding="utf-8")
""",
    )
    command = ClaudeCliRunner().build_command(
        RunRequest(
            workspace_dir=root,
            prompt="go",
            post_edit_check=PostEditCheck(check="ruff", binary=str(fake)),
        )
    )
    hook_command, _timeout, _matcher = _hook_from_command(command)
    result = _run_hook(hook_command, {"tool_input": {"file_path": "pkg/mod.pyi"}})
    assert result.returncode == 0
    assert result.stdout == ""
    assert result.stderr == ""
    captured = json.loads(capture.read_text(encoding="utf-8"))
    assert captured["cwd"] == str(root.resolve())
    assert captured["argv"] == [
        "check",
        "--no-fix",
        "--no-fix-only",
        "--no-cache",
        "--force-exclude",
        "--extend-ignore",
        "F401",
        "--output-format",
        "concise",
        "--",
        str(target.resolve()),
    ]


def test_hook_ignores_outside_links_extensions_and_missing_without_running_ruff(
    tmp_path: Path,
) -> None:
    root = tmp_path / "project"
    root.mkdir()
    outside = tmp_path / "outside.py"
    outside.write_text("x = missing\n", encoding="utf-8")
    link = root / "link.py"
    link.symlink_to(outside)
    text_file = root / "notes.txt"
    text_file.write_text("x\n", encoding="utf-8")
    marker = tmp_path / "invoked"
    fake = _fake_ruff(
        tmp_path / "ruff-marker",
        f"from pathlib import Path\nPath({str(marker)!r}).write_text('yes')\n",
    )
    command = ClaudeCliRunner().build_command(
        RunRequest(
            workspace_dir=root,
            prompt="go",
            post_edit_check=PostEditCheck(check="ruff", binary=str(fake)),
        )
    )
    hook_command, _timeout, _matcher = _hook_from_command(command)

    for file_path in (outside, link, text_file, root / "missing.py"):
        result = _run_hook(hook_command, {"tool_input": {"file_path": str(file_path)}})
        assert result.returncode == 0
        assert result.stdout == ""
        assert result.stderr == ""
    assert not marker.exists()


def test_hook_truncates_diagnostics_and_hides_infrastructure_failures(tmp_path: Path) -> None:
    root = tmp_path / "project"
    root.mkdir()
    target = root / "mod.py"
    target.write_text("x = 1\n", encoding="utf-8")

    noisy = _fake_ruff(
        tmp_path / "noisy-ruff",
        "import sys\nsys.stdout.write('x' * 12000)\n"
        "sys.stderr.write('PRIVATE_SECRET')\nsys.exit(1)\n",
    )
    command = ClaudeCliRunner().build_command(
        RunRequest(
            workspace_dir=root,
            prompt="go",
            post_edit_check=PostEditCheck(check="ruff", binary=str(noisy)),
        )
    )
    hook_command, _timeout, _matcher = _hook_from_command(command)
    result = _run_hook(hook_command, {"tool_input": {"file_path": str(target)}})
    assert result.returncode == 0
    assert result.stderr == ""
    context = json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]
    assert len(context) <= 4000
    assert "introducid" in context.lower()
    assert "PRIVATE_SECRET" not in result.stdout

    broken = _fake_ruff(
        tmp_path / "broken-ruff",
        "import sys\nsys.stderr.write('PRIVATE_SECRET')\nsys.exit(2)\n",
    )
    bad_cmd = ClaudeCliRunner().build_command(
        RunRequest(
            workspace_dir=root,
            prompt="go",
            post_edit_check=PostEditCheck(check="ruff", binary=str(broken)),
        )
    )
    bad_hook, _timeout, _matcher = _hook_from_command(bad_cmd)
    failed = _run_hook(bad_hook, {"tool_input": {"file_path": str(target)}})
    assert failed.returncode == 1
    assert failed.stdout == ""
    assert failed.stderr.strip() != ""
    assert len(failed.stderr) <= 200
    assert "PRIVATE_SECRET" not in failed.stderr
    assert "Traceback" not in failed.stderr

    missing_cmd = ClaudeCliRunner().build_command(
        RunRequest(
            workspace_dir=root,
            prompt="go",
            post_edit_check=PostEditCheck(check="ruff", binary=str(tmp_path / "nope")),
        )
    )
    missing_hook, _timeout, _matcher = _hook_from_command(missing_cmd)
    missing = _run_hook(missing_hook, {"tool_input": {"file_path": str(target)}})
    assert missing.returncode == 1
    assert missing.stdout == ""
    assert missing.stderr.strip() != ""
    assert str(tmp_path / "nope") not in missing.stderr

    slow = _fake_ruff(tmp_path / "slow-ruff", "import time\ntime.sleep(10)\n")
    slow_cmd = ClaudeCliRunner().build_command(
        RunRequest(
            workspace_dir=root,
            prompt="go",
            post_edit_check=PostEditCheck(check="ruff", binary=str(slow)),
        )
    )
    slow_hook, _timeout, _matcher = _hook_from_command(slow_cmd)
    timed_out = _run_hook(slow_hook, {"tool_input": {"file_path": str(target)}})
    assert timed_out.returncode == 1
    assert timed_out.stdout == ""
    assert timed_out.stderr.strip() != ""


def test_config_global_early_feedback_selects_resolved_repo_and_preserves_other_yaml(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo with spaces"
    repo.mkdir()
    link = tmp_path / "repo-link"
    link.symlink_to(repo)
    binary = "/opt/does-not-exist/ruff"
    global_cfg = _write_global(
        tmp_path,
        {
            "timeouts": {"agent_timeout_sec": 123},
            "early_feedback": {
                "mi-app": {
                    "repo_path": str(link),
                    "check": "ruff",
                    "binary": binary,
                }
            },
        },
    )
    config = load_factory_config(repo, global_config_path=global_cfg)
    assert config.post_edit_check == PostEditCheck(check="ruff", binary=binary)
    assert config.timeouts.agent_timeout_sec == 123
    assert load_factory_config(repo).post_edit_check is None


@pytest.mark.parametrize(
    "entry",
    [
        {"repo_path": "relative/repo", "check": "ruff", "binary": "/opt/ruff"},
        {"repo_path": "/tmp/repo", "check": "flake8", "binary": "/opt/ruff"},
        {"repo_path": "/tmp/repo", "check": "ruff", "binary": "ruff"},
        {"repo_path": "/tmp/repo", "check": "ruff", "binary": "/opt/ruff", "extra": 1},
    ],
)
def test_config_rejects_invalid_early_feedback_entries(tmp_path: Path, entry: dict) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    global_cfg = _write_global(tmp_path, {"early_feedback": {"mi-app": entry}})
    with pytest.raises(ConfigLoadError):
        load_factory_config(repo, global_config_path=global_cfg)


def test_config_rejects_binary_inside_project_and_invalid_other_entry(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    binary_inside = str(repo / "bin" / "ruff")
    global_cfg = _write_global(
        tmp_path,
        {"early_feedback": {"mi-app": _early_entry(repo, binary_inside)}},
    )
    with pytest.raises(ConfigLoadError):
        load_factory_config(repo, global_config_path=global_cfg)

    invalid_other = _write_global(
        tmp_path,
        {
            "early_feedback": {
                "mi-app": _early_entry(repo, "/opt/ruff"),
                "other": {"repo_path": "/other", "check": "ruff", "binary": "ruff"},
            }
        },
    )
    with pytest.raises(ConfigLoadError):
        load_factory_config(repo, global_config_path=invalid_other)


def test_config_rejects_empty_alias_duplicates_and_local_key_even_null(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    other = tmp_path / "other"
    other.mkdir()

    for alias in ("", "   "):
        global_cfg = _write_global(
            tmp_path,
            {"early_feedback": {alias: _early_entry(repo, "/opt/ruff")}},
        )
        with pytest.raises(ConfigLoadError):
            load_factory_config(repo, global_config_path=global_cfg)

    duplicate_path = _write_global(
        tmp_path,
        {
            "early_feedback": {
                "a": _early_entry(repo, "/opt/ruff"),
                "b": _early_entry(repo, "/opt/other-ruff"),
            }
        },
    )
    with pytest.raises(ConfigLoadError):
        load_factory_config(repo, global_config_path=duplicate_path)

    duplicate_alias = tmp_path / "duplicate-alias.yaml"
    duplicate_alias.write_text(
        "early_feedback:\n"
        "  mi-app:\n"
        f'    repo_path: "{repo}"\n'
        '    check: "ruff"\n'
        '    binary: "/opt/ruff"\n'
        "  mi-app:\n"
        f'    repo_path: "{other}"\n'
        '    check: "ruff"\n'
        '    binary: "/opt/ruff2"\n',
        encoding="utf-8",
    )
    with pytest.raises(ConfigLoadError):
        load_factory_config(repo, global_config_path=duplicate_alias)

    for local_text in ("early_feedback: null\n", "early_feedback:\n  mi-app: {}\n"):
        (repo / "factory.yaml").write_text(local_text, encoding="utf-8")
        with pytest.raises(ConfigLoadError):
            load_factory_config(repo)


def test_config_rejects_cyclic_non_string_and_ambiguous_early_feedback_keys(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    other = tmp_path / "other"
    other.mkdir()

    cyclic = tmp_path / "cyclic.yaml"
    cyclic.write_text("early_feedback: &loop {x: *loop}\n", encoding="utf-8")
    with pytest.raises(ConfigLoadError):
        load_factory_config(repo, global_config_path=cyclic)

    non_string_key = tmp_path / "non-string-key.yaml"
    non_string_key.write_text(
        "early_feedback:\n"
        "  mi-app:\n"
        f'    repo_path: "{repo}"\n'
        '    check: "ruff"\n'
        '    binary: "/opt/ruff"\n'
        "    123: true\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigLoadError):
        load_factory_config(repo, global_config_path=non_string_key)

    ambiguous_alias = tmp_path / "ambiguous-alias.yaml"
    ambiguous_alias.write_text(
        "early_feedback:\n"
        "  app:\n"
        f'    repo_path: "{repo}"\n'
        '    check: "ruff"\n'
        '    binary: "/opt/ruff"\n'
        '  " app ":\n'
        f'    repo_path: "{other}"\n'
        '    check: "ruff"\n'
        '    binary: "/opt/ruff2"\n',
        encoding="utf-8",
    )
    with pytest.raises(ConfigLoadError):
        load_factory_config(repo, global_config_path=ambiguous_alias)


def test_hook_rejects_ruff_binary_inside_root_including_symlink(tmp_path: Path) -> None:
    root = tmp_path / "project"
    root.mkdir()
    target = root / "mod.py"
    target.write_text("x = missing\n", encoding="utf-8")
    marker = tmp_path / "invoked"
    (root / "bin").mkdir()
    inside = _fake_ruff(
        root / "bin" / "ruff",
        f"from pathlib import Path\nPath({str(marker)!r}).write_text('yes')\n",
    )
    link = tmp_path / "ruff-link"
    link.symlink_to(inside)

    for binary in (inside, link):
        cmd = ClaudeCliRunner().build_command(
            RunRequest(
                workspace_dir=root,
                prompt="go",
                post_edit_check=PostEditCheck(check="ruff", binary=str(binary)),
            )
        )
        hook_command, _timeout, _matcher = _hook_from_command(cmd)
        result = _run_hook(hook_command, {"tool_input": {"file_path": str(target)}})
        assert result.returncode == 1
        assert result.stdout == ""
        assert result.stderr.strip() != ""
        assert str(root) not in result.stderr
    assert not marker.exists()


def test_claude_runner_keeps_workspace_path_unresolved_in_hook_settings(tmp_path: Path) -> None:
    workspace = tmp_path / "real workspace"
    workspace.mkdir()
    link = tmp_path / "workspace-link"
    link.symlink_to(workspace)
    check = PostEditCheck(check="ruff", binary="/opt/ruff")
    cmd = ClaudeCliRunner().build_command(
        RunRequest(workspace_dir=link, prompt="go", post_edit_check=check)
    )
    command, _timeout, _matcher = _hook_from_command(cmd)
    parts = shlex.split(command)
    assert parts[4] == str(link.absolute())
    assert parts[4] != str(workspace.resolve())


def test_docker_command_uses_container_root_and_no_extra_mounts_or_env(tmp_path: Path) -> None:
    workspace = tmp_path / "host workspace"
    workspace.mkdir()
    check = PostEditCheck(check="ruff", binary="/opt/ruff")
    docker = DockerAgentRunner(
        ClaudeCliRunner(),
        DockerRunnerConfig(enabled=True, image="runner-image"),
        docker_binary="docker",
    )
    cmd = docker.build_docker_command(
        RunRequest(workspace_dir=workspace, prompt="go", post_edit_check=check),
        container_name="c1",
    )
    settings_index = cmd.index("--settings")
    settings = json.loads(cmd[settings_index + 1])
    hook_command = settings["hooks"]["PostToolUse"][0]["hooks"][0]["command"]
    parts = shlex.split(hook_command)
    assert parts[4] == "/workspace"
    assert parts[5] == check.binary
    assert str(workspace.resolve()) not in str(settings)
    assert cmd.count("-v") == 1
    assert "-e" not in cmd


class _CaptureRunner:
    name = "fake"

    def __init__(self) -> None:
        self.requests: list[RunRequest] = []

    def run(self, request: RunRequest) -> RunResult:
        self.requests.append(request)
        for line in request.prompt.splitlines():
            if line.startswith("Stage: "):
                stage = line.split(": ", 1)[1].strip()
                if stage == "build":
                    (request.workspace_dir / "feature.py").write_text(
                        "VALUE = 1\n", encoding="utf-8"
                    )
                elif stage == "implement":
                    (request.workspace_dir / "worker.py").write_text(
                        "VALUE = 2\n", encoding="utf-8"
                    )
                break
        return RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output="Looks clean.\nVERDICT: APPROVED",
        )


def _init_git_repo(repo_path: Path) -> None:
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
    (repo_path / "app.py").write_text("VALUE = 0\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "Initial commit"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )


def test_orchestrator_passes_check_only_to_main_writing_builder_and_worker(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    check = PostEditCheck(check="ruff", binary="/opt/ruff")
    stages = (
        PipelineStageConfig(id="spec", kind=StageKind.AGENT, role="builder", max_retries=1),
        PipelineStageConfig(id="build", kind=StageKind.AGENT, role="builder", max_retries=1),
        PipelineStageConfig(id="implement", kind=StageKind.AGENT, role="worker", max_retries=1),
        PipelineStageConfig(
            id="code_audit",
            kind=StageKind.AGENT,
            role="auditor",
            read_only=True,
            max_retries=1,
        ),
        PipelineStageConfig(
            id="consolidate", kind=StageKind.AGENT, role="builder", max_retries=1
        ),
        PipelineStageConfig(id="risk_gate", kind=StageKind.GATE, read_only=True, max_retries=1),
    )
    config = FactoryConfig(
        db_path=tmp_path / "factory.db",
        worktree_base_dir=tmp_path / "worktrees",
        brain_path=None,
        commands=VerificationCommands(test_cmd="true", lint_cmd="N/A", e2e_cmd="N/A"),
        roles={
            role: RoleRoutingConfig("fake", "m")
            for role in ("spec_writer", "builder", "worker", "auditor")
        },
        stages=stages,
        timeouts=TimeoutConfig(agent_timeout_sec=30, command_timeout_sec=30),
        risk_policy=RiskPolicyConfig(auto_merge_low_risk=True),
        post_edit_check=check,
    )
    runner = _CaptureRunner()
    registry = RunnerRegistry()
    registry.register("fake", runner)
    store = SqliteTaskStore(config.db_path)
    store.initialize()
    orch = SddPipelineOrchestrator(
        store,
        GitWorktreeManager(config.worktree_base_dir),
        registry,
        SubprocessChecker(),
    )
    orch.enqueue_task(repo, "feedback", config, task_id="early-01")
    final = orch.run_task("early-01", repo, config)
    assert final.status == TaskStatus.COMPLETED

    by_stage = {}
    for request in runner.requests:
        for line in request.prompt.splitlines():
            if line.startswith("Stage: "):
                by_stage[line.split(": ", 1)[1].strip()] = request
                break
    assert by_stage["build"].post_edit_check == check
    assert by_stage["implement"].post_edit_check == check
    assert by_stage["spec"].post_edit_check is None
    assert by_stage["code_audit"].post_edit_check is None
    assert by_stage["code_audit"].read_only is True
    assert by_stage["consolidate"].post_edit_check is None
