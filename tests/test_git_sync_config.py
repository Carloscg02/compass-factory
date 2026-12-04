from __future__ import annotations

import json
from dataclasses import is_dataclass
from pathlib import Path

import pytest
from typer.testing import CliRunner

from compass_factory.adapters.config_loader import ConfigLoadError, load_factory_config
from compass_factory.cli import app
from compass_factory.core.models import (
    GitSyncConfig,
    GitSyncResult,
    MergeSyncResult,
    MergeSyncStatus,
    PruneItem,
    PruneReport,
)

cli_runner = CliRunner()


def test_git_sync_config_defaults_and_model_shapes(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()

    cfg = load_factory_config(repo)
    assert is_dataclass(cfg.git_sync)
    assert isinstance(cfg.git_sync, GitSyncConfig)
    assert cfg.git_sync == GitSyncConfig()
    assert cfg.git_sync.fetch_before_worktree is True
    assert cfg.git_sync.remote == "origin"
    assert cfg.git_sync.default_branch is None
    assert cfg.git_sync.merge_before_push is True
    assert cfg.git_sync.max_conflict_resolve_attempts == 1
    assert cfg.git_sync.conflict_resolver_role == "builder"
    assert cfg.git_sync.auto_prune_after_complete is False
    assert cfg.git_sync.prune_retention_days == 7

    assert MergeSyncStatus.SKIPPED_NO_REMOTE == "SKIPPED_NO_REMOTE"
    assert MergeSyncStatus.UP_TO_DATE == "UP_TO_DATE"
    assert MergeSyncStatus.MERGED == "MERGED"
    assert MergeSyncStatus.CONFLICT == "CONFLICT"

    sync_res = GitSyncResult(
        remote="origin",
        target_ref="origin/main",
        resolved_sha="abc123",
        fetched=True,
        default_branch="main",
    )
    assert sync_res.resolved_sha == "abc123"

    merge_res = MergeSyncResult(status=MergeSyncStatus.UP_TO_DATE, target_ref="origin/main")
    assert merge_res.conflicted_files == ()

    prune_item = PruneItem(
        task_id="t1",
        worktree_path="/tmp/wt",
        branch_name="factory/t1",
        action="pruned",
        reason="expired",
    )
    report = PruneReport(
        scanned=1,
        pruned=1,
        skipped=0,
        errors=0,
        dry_run=False,
        items=(prune_item,),
    )
    assert report.pruned == 1


def test_git_sync_config_cascade_global_and_repo(tmp_path: Path) -> None:
    global_cfg = tmp_path / "global.yaml"
    global_cfg.write_text(
        """
git_sync:
  fetch_before_worktree: false
  remote: "upstream"
  default_branch: "develop"
  merge_before_push: false
  max_conflict_resolve_attempts: 3
  conflict_resolver_role: "auditor"
  auto_prune_after_complete: true
  prune_retention_days: 14
""",
        encoding="utf-8",
    )

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "factory.yaml").write_text(
        """
git_sync:
  merge_before_push: true
  default_branch: null
  prune_retention_days: 0
""",
        encoding="utf-8",
    )

    cfg = load_factory_config(repo, global_config_path=global_cfg)
    assert cfg.git_sync.fetch_before_worktree is False
    assert cfg.git_sync.remote == "upstream"
    assert cfg.git_sync.default_branch is None
    assert cfg.git_sync.merge_before_push is True
    assert cfg.git_sync.max_conflict_resolve_attempts == 3
    assert cfg.git_sync.conflict_resolver_role == "auditor"
    assert cfg.git_sync.auto_prune_after_complete is True
    assert cfg.git_sync.prune_retention_days == 0


@pytest.mark.parametrize(
    "yaml_block",
    [
        "git_sync: not_a_mapping",
        "git_sync:\n  - item1\n",
        """
git_sync:
  remote: ""
""",
        """
git_sync:
  remote: "   "
""",
        """
git_sync:
  remote: null
""",
        """
git_sync:
  remote: "bad remote"
""",
        """
git_sync:
  remote: "bad..remote"
""",
        """
git_sync:
  remote: "-origin"
""",
        """
git_sync:
  default_branch: ""
""",
        """
git_sync:
  default_branch: "  "
""",
        """
git_sync:
  default_branch: "bad branch"
""",
        """
git_sync:
  default_branch: "feat..main"
""",
        """
git_sync:
  default_branch: "-main"
""",
        """
git_sync:
  max_conflict_resolve_attempts: -1
""",
        """
git_sync:
  max_conflict_resolve_attempts: true
""",
        """
git_sync:
  max_conflict_resolve_attempts: 1.5
""",
        """
git_sync:
  max_conflict_resolve_attempts: "abc"
""",
        """
git_sync:
  prune_retention_days: -1
""",
        """
git_sync:
  prune_retention_days: false
""",
        """
git_sync:
  prune_retention_days: 2.5
""",
        """
git_sync:
  prune_retention_days: "xyz"
""",
        """
git_sync:
  conflict_resolver_role: ""
""",
        """
git_sync:
  conflict_resolver_role: "   "
""",
        """
git_sync:
  conflict_resolver_role: null
""",
    ],
)
def test_git_sync_config_rejects_invalid_values(tmp_path: Path, yaml_block: str) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "factory.yaml").write_text(yaml_block, encoding="utf-8")

    with pytest.raises(ConfigLoadError):
        load_factory_config(repo)


def test_cli_config_renders_git_sync_rows_and_json(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "factory.yaml").write_text(
        """
git_sync:
  remote: "upstream"
  default_branch: "main"
  max_conflict_resolve_attempts: 2
  auto_prune_after_complete: true
""",
        encoding="utf-8",
    )

    res = cli_runner.invoke(app, ["config", "--repo", str(repo)])
    assert res.exit_code == 0, res.output
    for key in (
        "git_sync.fetch_before_worktree",
        "git_sync.remote",
        "git_sync.default_branch",
        "git_sync.merge_before_push",
        "git_sync.max_conflict_resolve_attempts",
        "git_sync.conflict_resolver_role",
        "git_sync.auto_prune_after_complete",
        "git_sync.prune_retention_days",
    ):
        assert key in res.stdout

    json_res = cli_runner.invoke(app, ["config", "--repo", str(repo), "--json"])
    assert json_res.exit_code == 0, json_res.output
    payload = json.loads(json_res.stdout)
    assert payload["git_sync"]["remote"] == "upstream"
    assert payload["git_sync"]["default_branch"] == "main"
    assert payload["git_sync"]["max_conflict_resolve_attempts"] == 2
    assert payload["git_sync"]["auto_prune_after_complete"] is True
