"""TDD tests for IssueTrackerPort, GhIssueTracker, and CascadeConfigLoader issues: section."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from compass_factory.adapters.config_loader import CascadeConfigLoader, ConfigLoadError
from compass_factory.adapters.gh_issue_tracker import GhIssueTracker
from compass_factory.cli import app
from compass_factory.core.models import IssueTriggerConfig
from compass_factory.ports.issue_tracker import IssueTrackerError, IssueTrackerPort

cli_runner = CliRunner()


def _write_executable_stub(script_path: Path, body: str) -> Path:
    content = f"#!{sys.executable}\n{body}"
    script_path.write_text(content, encoding="utf-8")
    script_path.chmod(0o755)
    return script_path


def test_gh_issue_tracker_list_edit_comment_and_validation(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    capture_file = tmp_path / "gh_calls.jsonl"

    gh_stub = _write_executable_stub(
        tmp_path / "gh_stub.py",
        f"""
import json, os, sys
from pathlib import Path

argv = sys.argv[1:]
with Path({str(capture_file)!r}).open("a", encoding="utf-8") as fh:
    fh.write(json.dumps({{"argv": argv, "cwd": os.getcwd()}}) + "\\n")

if argv[:2] == ["issue", "list"]:
    print(json.dumps([
        {{
            "number": 42,
            "title": "Second issue",
            "body": "Body 42",
            "url": "https://example.invalid/org/repo/issues/42",
            "labels": [{{"name": "send-to-factory"}}, {{"name": "bug"}}],
            "state": "OPEN",
            "author": {{"login": "alice"}},
        }},
        {{
            "number": 7,
            "title": "First issue",
            "body": "Body 7",
            "url": "https://example.invalid/org/repo/issues/7",
            "labels": ["send-to-factory"],
            "state": "OPEN",
            "author": {{"login": "bob"}},
        }},
    ]))
elif argv[:2] == ["issue", "edit"]:
    print("updated")
elif argv[:2] == ["issue", "comment"]:
    print("commented")
else:
    sys.stderr.write(f"unexpected args: {{argv}}\\n")
    sys.exit(2)
""",
    )

    tracker = GhIssueTracker(gh_binary=str(gh_stub))
    assert isinstance(tracker, IssueTrackerPort)

    issues = tracker.list_open_issues(repo, label="send-to-factory", limit=25)
    assert [issue.number for issue in issues] == [7, 42]
    assert issues[0].title == "First issue"
    assert issues[0].labels == ("send-to-factory",)
    assert issues[0].author == "bob"
    assert issues[1].labels == ("send-to-factory", "bug")
    assert issues[1].author == "alice"

    tracker.update_labels(
        repo,
        42,
        add_labels=["factory-queued"],
        remove_labels=["send-to-factory"],
    )
    tracker.add_comment(repo, 42, "Queued as task-123")

    calls = [json.loads(line) for line in capture_file.read_text(encoding="utf-8").splitlines()]
    assert len(calls) == 3
    assert Path(calls[0]["cwd"]).resolve() == repo.resolve()
    assert calls[0]["argv"] == [
        "issue",
        "list",
        "--state",
        "open",
        "--label",
        "send-to-factory",
        "--limit",
        "25",
        "--json",
        "number,title,body,url,labels,state,author",
    ]
    assert calls[1]["argv"] == [
        "issue",
        "edit",
        "42",
        "--add-label",
        "factory-queued",
        "--remove-label",
        "send-to-factory",
    ]
    assert calls[2]["argv"] == [
        "issue",
        "comment",
        "42",
        "--body",
        "Queued as task-123",
    ]

    # Empty label or flag-like label must be rejected
    with pytest.raises(IssueTrackerError):
        tracker.list_open_issues(repo, label="")
    with pytest.raises(IssueTrackerError):
        tracker.list_open_issues(repo, label="--malicious")
    with pytest.raises(IssueTrackerError):
        tracker.update_labels(repo, 42, add_labels=["-bad"])
    with pytest.raises(IssueTrackerError):
        tracker.list_open_issues(repo, label="send-to-factory", limit=0)


def test_gh_issue_tracker_propagates_errors_and_invalid_json(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()

    missing_tracker = GhIssueTracker(gh_binary="nonexistent-gh-cli-xyz")
    with pytest.raises(IssueTrackerError):
        missing_tracker.list_open_issues(repo, label="send-to-factory")

    bad_json_stub = _write_executable_stub(
        tmp_path / "gh_bad_json.py",
        'print("{not valid json")\n',
    )
    with pytest.raises(IssueTrackerError):
        GhIssueTracker(gh_binary=str(bad_json_stub)).list_open_issues(
            repo, label="send-to-factory"
        )

    fail_stub = _write_executable_stub(
        tmp_path / "gh_fail.py",
        'import sys\nsys.stderr.write("auth required")\nsys.exit(1)\n',
    )
    with pytest.raises(IssueTrackerError, match="auth required"):
        GhIssueTracker(gh_binary=str(fail_stub)).add_comment(repo, 10, "hi")


def test_cascade_config_loader_issues_defaults_cascade_and_validation(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    global_yaml = tmp_path / "global.yaml"
    global_yaml.write_text(
        """
issues:
  enabled: true
  trigger_label: "bot-go"
  limit: 30
  workflow: "odd"
""",
        encoding="utf-8",
    )
    (repo / "factory.yaml").write_text(
        """
issues:
  queued_label: "bot-queued"
  remove_trigger_label: true
  comment_on_enqueue: false
  pause_after_spec: true
""",
        encoding="utf-8",
    )

    default_only = tmp_path / "default_repo"
    default_only.mkdir()
    default_cfg = CascadeConfigLoader().load(repo_path=default_only)
    assert default_cfg.issues == IssueTriggerConfig()
    assert default_cfg.issues.trigger_label == "send-to-factory"
    assert default_cfg.issues.queued_label == "factory-queued"

    cfg = CascadeConfigLoader().load(repo_path=repo, global_config_path=global_yaml)
    assert cfg.issues.enabled is True
    assert cfg.issues.trigger_label == "bot-go"
    assert cfg.issues.queued_label == "bot-queued"
    assert cfg.issues.remove_trigger_label is True
    assert cfg.issues.comment_on_enqueue is False
    assert cfg.issues.limit == 30
    assert cfg.issues.pause_after_spec is True
    assert cfg.issues.workflow == "odd"

    # CLI `factory config` renders issues.* settings
    res = cli_runner.invoke(
        app,
        ["config", "--repo", str(repo), "--global-config", str(global_yaml)],
    )
    assert res.exit_code == 0, res.output
    assert "issues.enabled" in res.stdout
    assert "issues.trigger_label" in res.stdout
    assert "bot-go" in res.stdout
    assert "bot-queued" in res.stdout

    # Validation errors
    bad_repo = tmp_path / "bad_repo"
    bad_repo.mkdir()
    (bad_repo / "factory.yaml").write_text(
        'issues:\n  trigger_label: "--bad-flag"\n', encoding="utf-8"
    )
    with pytest.raises(ConfigLoadError):
        CascadeConfigLoader().load(repo_path=bad_repo)

    (bad_repo / "factory.yaml").write_text("issues:\n  limit: 0\n", encoding="utf-8")
    with pytest.raises(ConfigLoadError):
        CascadeConfigLoader().load(repo_path=bad_repo)

    (bad_repo / "factory.yaml").write_text(
        'issues:\n  workflow: "../bad"\n', encoding="utf-8"
    )
    with pytest.raises(ConfigLoadError):
        CascadeConfigLoader().load(repo_path=bad_repo)
