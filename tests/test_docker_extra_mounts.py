"""Regression tests for the deployment preflight and actual Docker argument vectors."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from compass_factory.adapters.agy_runner import AgyCliRunner
from compass_factory.adapters.config_loader import ConfigLoadError, load_factory_config
from compass_factory.adapters.docker_checker import DockerChecker
from compass_factory.adapters.docker_runner import DockerAgentRunner
from compass_factory.core.models import FactoryConfig, RunRequest


def _load(root: Path) -> FactoryConfig:
    (root / "workspace").mkdir(exist_ok=True)
    config = root / "global.yaml"
    source = root / "session"
    config.write_text(
        f"""
docker:
  enabled: true
  extra_mounts:
    - {{source: "{source}", target: /root/.gemini, runner: agy}}
verify_docker:
  image: verify:test
  enabled: true
  extra_mounts:
    - {{source: "{source}", target: /cache, read_only: true}}
""",
        encoding="utf-8",
    )
    return load_factory_config(root / "workspace", global_config_path=config)


def _assert_mounted(root: Path, cfg: FactoryConfig, *, allowed: bool) -> None:
    workspace = root / "workspace"
    source = root / "session"
    command = DockerAgentRunner(AgyCliRunner(), cfg.docker).build_docker_command(
        RunRequest(workspace_dir=workspace, prompt="inspect"), "agent-test"
    )
    check = DockerChecker().build_docker_command(workspace, "true", "check-test", cfg.verify_docker)
    assert (f"{source}:/root/.gemini:rw" in command) is allowed
    assert (f"{source}:/cache:ro" in check) is allowed


@pytest.mark.parametrize("shape", ["deep", "many"])
def test_clean_extra_mount_survives_preflight_and_execution(tmp_path: Path, shape: str) -> None:
    source = tmp_path / "session"
    source.mkdir()
    if shape == "deep":
        leaf = source.joinpath(*["nested"] * 14)
        leaf.mkdir(parents=True)
        (leaf / "state.json").touch()
    else:
        for i in range(1100):
            (source / f"entry-{i}").touch()
    _assert_mounted(tmp_path, _load(tmp_path), allowed=True)


@pytest.mark.parametrize("symlink", [False, True])
@pytest.mark.parametrize(
    "forbidden", [".ssh", ".env", ".git-credentials", ".netrc", "gh/hosts.yml", "docker.sock"]
)
def test_deep_store_appearing_after_load_blocks_both_runners(
    tmp_path: Path, forbidden: str, symlink: bool
) -> None:
    source = tmp_path / "session"
    source.mkdir()
    cfg = _load(tmp_path)
    leaf = source.joinpath(*["nested"] * 14)
    leaf.mkdir(parents=True)
    target = (tmp_path / "outside" if symlink else leaf) / forbidden
    target.parent.mkdir(parents=True, exist_ok=True)
    if forbidden == ".ssh":
        target.mkdir()
    else:
        target.touch()
    if symlink:
        (leaf / "alias").symlink_to(target)
    _assert_mounted(tmp_path, cfg, allowed=False)
    with pytest.raises(ConfigLoadError, match="Forbidden docker mount path"):
        _load(tmp_path)


@pytest.mark.parametrize("operation", ["stat", "scandir"])
def test_unreadable_source_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    source = tmp_path / "session"
    source.mkdir()
    cfg = _load(tmp_path)
    original = getattr(os, operation)

    def deny_source(path, *args, **kwargs):
        if str(path) == str(source):
            raise PermissionError("unreadable test directory")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(os, operation, deny_source)
    _assert_mounted(tmp_path, cfg, allowed=False)
    with pytest.raises(ConfigLoadError, match="Forbidden docker mount path"):
        _load(tmp_path)
