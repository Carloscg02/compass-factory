"""TDD tests for Spec 13 T1: ArtifactsConfig cascade loading and LocalArtifactStore."""

from __future__ import annotations

from dataclasses import is_dataclass
from pathlib import Path

import pytest

from compass_factory.adapters.config_loader import (
    CascadeConfigLoader,
    ConfigLoadError,
    load_factory_config,
)
from compass_factory.core.models import ArtifactsConfig, PruneReport


def test_artifacts_config_defaults_and_prune_report_fields(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    db_file = tmp_path / "state" / "factory.db"
    (repo / "factory.yaml").write_text(f"db_path: {str(db_file)!r}\n", encoding="utf-8")

    cfg = CascadeConfigLoader().load(repo)

    assert is_dataclass(cfg.artifacts)
    assert isinstance(cfg.artifacts, ArtifactsConfig)
    assert cfg.artifacts.root_dir == (db_file.parent / "artifacts").resolve()
    assert cfg.artifacts.max_file_bytes == 25_000_000
    assert cfg.artifacts.max_task_bytes == 100_000_000
    assert cfg.artifacts.max_files_per_task == 30
    assert cfg.artifacts.max_diff_bytes == 512_000
    assert cfg.artifacts.scan_dirs == ("test-results", "playwright-report", "artifacts")
    assert cfg.artifacts.retention_days == 7
    assert cfg.artifacts.auto_prune_on_complete is False

    report = PruneReport(scanned=0, pruned=0, skipped=0, errors=0, dry_run=True, items=())
    assert report.artifacts_pruned == 0
    assert report.artifacts_bytes_freed == 0


def test_artifacts_config_cascade_precedence_and_relative_root_dir(tmp_path: Path) -> None:
    global_dir = tmp_path / "global"
    global_dir.mkdir()
    global_cfg = global_dir / "global.yaml"
    global_cfg.write_text(
        """
artifacts:
  root_dir: "shared-artifacts"
  max_file_bytes: 1000000
  max_task_bytes: 5000000
  max_files_per_task: 12
  max_diff_bytes: 65536
  scan_dirs: ["e2e-out", "shots"]
  retention_days: 14
  auto_prune_on_complete: true
""",
        encoding="utf-8",
    )

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "factory.yaml").write_text(
        """
artifacts:
  root_dir: "./repo-artifacts"
  max_files_per_task: 5
  retention_days: 3
""",
        encoding="utf-8",
    )

    cfg = load_factory_config(repo, global_config_path=global_cfg)
    assert cfg.artifacts.root_dir == (repo / "repo-artifacts").resolve()
    assert cfg.artifacts.max_file_bytes == 1_000_000
    assert cfg.artifacts.max_task_bytes == 5_000_000
    assert cfg.artifacts.max_files_per_task == 5
    assert cfg.artifacts.max_diff_bytes == 65_536
    assert cfg.artifacts.scan_dirs == ("e2e-out", "shots")
    assert cfg.artifacts.retention_days == 3
    assert cfg.artifacts.auto_prune_on_complete is True


@pytest.mark.parametrize(
    "yaml_block",
    [
        "artifacts: not_a_mapping\n",
        "artifacts:\n  max_file_bytes: 0\n",
        "artifacts:\n  max_file_bytes: -10\n",
        "artifacts:\n  max_file_bytes: true\n",
        "artifacts:\n  max_task_bytes: -1\n",
        "artifacts:\n  max_files_per_task: -1\n",
        "artifacts:\n  max_diff_bytes: 0\n",
        "artifacts:\n  retention_days: -2\n",
        "artifacts:\n  auto_prune_on_complete: 'yes'\n",
        "artifacts:\n  root_dir: ''\n",
        "artifacts:\n  scan_dirs: 'test-results'\n",
        "artifacts:\n  scan_dirs: ['../escape']\n",
        "artifacts:\n  scan_dirs: ['/abs/path']\n",
        "artifacts:\n  scan_dirs: ['']\n",
    ],
)
def test_artifacts_config_rejects_invalid_values(tmp_path: Path, yaml_block: str) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "factory.yaml").write_text(yaml_block, encoding="utf-8")

    with pytest.raises(ConfigLoadError):
        load_factory_config(repo)


def test_local_artifact_store_collects_media_dedups_names_and_enforces_limits(
    tmp_path: Path,
) -> None:
    from compass_factory.adapters.local_artifact_store import LocalArtifactStore
    from compass_factory.core.models import EvidenceArtifact

    root_dir = tmp_path / "artifacts"
    cfg = ArtifactsConfig(
        root_dir=root_dir,
        max_file_bytes=200,
        max_task_bytes=350,
        max_files_per_task=4,
        max_diff_bytes=64,
    )
    store = LocalArtifactStore(cfg)

    staging = store.prepare_staging_dir("task-1")
    (staging / "login.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"a" * 40)
    (staging / "empty.png").write_bytes(b"")
    (staging / "debug.log").write_text("not media", encoding="utf-8")

    wt_results = tmp_path / "worktree" / "test-results"
    (wt_results / "subA").mkdir(parents=True)
    (wt_results / "subB").mkdir(parents=True)
    (wt_results / "subA" / "login.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"b" * 50)
    (wt_results / "subB" / "clip.mp4").write_bytes(b"\x00\x00\x00\x18ftyp" + b"c" * 60)
    (wt_results / "subB" / "hero.webp").write_bytes(b"RIFF" + b"d" * 40)
    (wt_results / "subB" / "too_big.jpg").write_bytes(b"\xff\xd8\xff" + b"x" * 250)
    (wt_results / "subB" / "z_extra.webm").write_bytes(b"\x1a\x45\xdf\xa3" + b"y" * 20)

    outside = tmp_path / "secret.png"
    outside.write_bytes(b"\x89PNG\r\n\x1a\nsecret")
    (wt_results / "subA" / "escape.png").symlink_to(outside)

    collected = store.collect_media_artifacts("task-1", [staging, wt_results])
    store.cleanup_staging_dir("task-1")

    assert not staging.exists()
    assert len(collected) == 4
    assert all(isinstance(item, EvidenceArtifact) for item in collected)
    paths = [item.path for item in collected]
    assert len(set(paths)) == 4
    assert "login.png" in paths
    assert "login-2.png" in paths
    by_path = {item.path: item for item in collected}
    assert by_path["login.png"].kind == "screenshot"
    assert by_path["login.png"].mime_type == "image/png"
    assert by_path["clip.mp4"].kind == "video"
    assert by_path["clip.mp4"].mime_type == "video/mp4"
    assert by_path["hero.webp"].mime_type == "image/webp"
    assert "too_big.jpg" not in paths
    assert "z_extra.webm" not in paths
    assert "empty.png" not in paths
    assert "escape.png" not in paths
    assert "debug.log" not in paths

    # Quota max_task_bytes test: small quota stops before exceeding limit
    quota_cfg = ArtifactsConfig(root_dir=root_dir, max_file_bytes=200, max_task_bytes=90)
    quota_store = LocalArtifactStore(quota_cfg)
    quota_dir = tmp_path / "quota_src"
    quota_dir.mkdir()
    (quota_dir / "a.png").write_bytes(b"a" * 50)
    (quota_dir / "b.png").write_bytes(b"b" * 50)
    quota_collected = quota_store.collect_media_artifacts("task-quota", [quota_dir])
    assert len(quota_collected) == 1
    assert quota_collected[0].size_bytes == 50


def test_local_artifact_store_diff_snapshot_security_and_selective_prune(
    tmp_path: Path,
) -> None:
    from compass_factory.adapters.local_artifact_store import LocalArtifactStore
    from compass_factory.ports.artifact_store import (
        ArtifactNotFoundError,
        ArtifactSecurityError,
    )

    store = LocalArtifactStore(ArtifactsConfig(root_dir=tmp_path / "artifacts", max_diff_bytes=80))
    src = tmp_path / "src"
    src.mkdir()
    (src / "shot.jpg").write_bytes(b"\xff\xd8\xff" + b"z" * 30)
    store.collect_media_artifacts("task-2", [src])

    long_diff = "diff --git a/app.py b/app.py\n" + ("+print('hello')\n" * 20)
    diff_artifact = store.save_diff_snapshot("task-2", long_diff)
    assert diff_artifact is not None
    assert diff_artifact.path == "diff.patch"
    assert diff_artifact.kind == "diff"
    assert diff_artifact.mime_type == "text/x-diff"
    assert diff_artifact.size_bytes is not None and diff_artifact.size_bytes <= 80

    diff_file = store.resolve_artifact_path("task-2", "diff.patch")
    assert "... [diff truncated]" in diff_file.read_text(encoding="utf-8")

    # Anti-traversal & missing artifact enforcement
    with pytest.raises(ArtifactSecurityError):
        store.resolve_artifact_path("../evil", "diff.patch")
    with pytest.raises(ArtifactSecurityError):
        store.resolve_artifact_path("task-2", "../secret.txt")
    with pytest.raises(ArtifactSecurityError):
        store.resolve_artifact_path("task-2", "/etc/passwd")
    with pytest.raises(ArtifactSecurityError):
        store.resolve_artifact_path("task-2", ".staging/tmp.png")
    with pytest.raises(ArtifactNotFoundError):
        store.resolve_artifact_path("task-2", "missing.png")

    # Symlink placed inside artifact dir pointing outside must raise ArtifactSecurityError
    outside_target = tmp_path / "outside.txt"
    outside_target.write_text("nope", encoding="utf-8")
    (tmp_path / "artifacts" / "task-2" / "leak.png").symlink_to(outside_target)
    with pytest.raises(ArtifactSecurityError):
        store.resolve_artifact_path("task-2", "leak.png")
    (tmp_path / "artifacts" / "task-2" / "leak.png").unlink()

    # Selective media delete preserves diff.patch
    deleted_count, freed_bytes = store.delete_media_artifacts("task-2")
    assert deleted_count == 1
    assert freed_bytes == 33
    remaining = store.list_artifacts("task-2")
    assert [item.path for item in remaining] == ["diff.patch"]
    assert store.list_task_ids() == ("task-2",)
    expected_diff_size = diff_file.stat().st_size
    assert store.measure_task_artifacts_bytes("task-2") == expected_diff_size

    # Full task delete removes directory
    removed, total_freed = store.delete_task_artifacts("task-2")
    assert removed is True
    assert total_freed == expected_diff_size
    assert store.list_task_ids() == ()

