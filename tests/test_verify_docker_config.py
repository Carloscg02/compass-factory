from __future__ import annotations

from dataclasses import is_dataclass
from pathlib import Path

import pytest

from compass_factory.adapters.config_loader import ConfigLoadError, load_factory_config
from compass_factory.core.models import (
    DockerMountSpec,
    DockerRunnerConfig,
    VerifyDockerConfig,
)


def test_verify_docker_and_runner_defaults(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()

    cfg = load_factory_config(repo)
    assert is_dataclass(cfg.verify_docker)
    assert isinstance(cfg.verify_docker, VerifyDockerConfig)
    assert cfg.verify_docker == VerifyDockerConfig()
    assert cfg.verify_docker.enabled is False
    assert cfg.verify_docker.image == ""
    assert cfg.verify_docker.binary == "docker"
    assert cfg.verify_docker.docker_host is None
    assert cfg.verify_docker.network == "none"
    assert cfg.verify_docker.memory_limit == "2g"
    assert cfg.verify_docker.cpus == 1.0
    assert cfg.verify_docker.pids_limit == 256
    assert cfg.verify_docker.shm_size == "512m"
    assert cfg.verify_docker.user is None
    assert cfg.verify_docker.workdir_container == "/workspace"
    assert cfg.verify_docker.artifacts_container_dir == "/compass-artifacts"
    assert cfg.verify_docker.remove_container is True
    assert cfg.verify_docker.cleanup_timeout_sec == 5
    assert cfg.verify_docker.seccomp_profile is None
    assert cfg.verify_docker.extra_mounts == ()
    assert cfg.verify_docker.env_passthrough == ()

    assert isinstance(cfg.docker, DockerRunnerConfig)
    assert cfg.docker.binary == "docker"
    assert cfg.docker.docker_host is None


def test_verify_docker_and_docker_cascade_merge(tmp_path: Path) -> None:
    global_cfg = tmp_path / "global.yaml"
    global_cfg.write_text(
        """
docker:
  enabled: true
  image: "compass-runner:1.0"
  binary: "podman"
  docker_host: "unix:///run/user/1002/podman.sock"

verify_docker:
  enabled: true
  image: "compass-verify:1.0"
  binary: "docker"
  docker_host: "unix:///run/user/1002/docker.sock"
  network: "none"
  memory_limit: "4g"
  cpus: 2.0
  pids_limit: 512
  shm_size: "1g"
  user: "1002:1002"
  workdir_container: "/repo"
  artifacts_container_dir: "/artifacts"
  remove_container: false
  cleanup_timeout_sec: 12
  seccomp_profile: "unconfined"
  extra_mounts:
    - source: "/opt/cache"
      target: "/cache"
      read_only: true
  env_passthrough:
    - "CI"
""",
        encoding="utf-8",
    )

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "factory.yaml").write_text(
        """
docker:
  docker_host: "unix:///run/user/1005/docker.sock"

verify_docker:
  image: "compass-verify:2.0"
  memory_limit: "6g"
  shm_size: null
  extra_mounts:
    - source: "/opt/npm-cache"
      target: "/opt/web-node-modules"
      read_only: true
  env_passthrough:
    - "PYTEST_ADDOPTS"
""",
        encoding="utf-8",
    )

    cfg = load_factory_config(repo, global_config_path=global_cfg)
    assert cfg.docker.binary == "podman"
    assert cfg.docker.docker_host == "unix:///run/user/1005/docker.sock"

    assert cfg.verify_docker.enabled is True
    assert cfg.verify_docker.image == "compass-verify:2.0"
    assert cfg.verify_docker.binary == "docker"
    assert cfg.verify_docker.docker_host == "unix:///run/user/1002/docker.sock"
    assert cfg.verify_docker.network == "none"
    assert cfg.verify_docker.memory_limit == "6g"
    assert cfg.verify_docker.cpus == 2.0
    assert cfg.verify_docker.pids_limit == 512
    assert cfg.verify_docker.shm_size is None
    assert cfg.verify_docker.user == "1002:1002"
    assert cfg.verify_docker.workdir_container == "/repo"
    assert cfg.verify_docker.artifacts_container_dir == "/artifacts"
    assert cfg.verify_docker.remove_container is False
    assert cfg.verify_docker.cleanup_timeout_sec == 12
    assert cfg.verify_docker.seccomp_profile == "unconfined"
    assert cfg.verify_docker.extra_mounts == (
        DockerMountSpec(source="/opt/npm-cache", target="/opt/web-node-modules", read_only=True),
    )
    assert cfg.verify_docker.env_passthrough == ("PYTEST_ADDOPTS",)


@pytest.mark.parametrize(
    "yaml_block",
    [
        "verify_docker: not-a-mapping",
        """
verify_docker:
  enabled: true
  image: ""
""",
        """
verify_docker:
  enabled: true
  image: "   "
""",
        """
verify_docker:
  enabled: false
  binary: ""
""",
        """
verify_docker:
  enabled: false
  binary: "docker run"
""",
        """
verify_docker:
  enabled: false
  binary: true
""",
        """
verify_docker:
  enabled: false
  docker_host: ""
""",
        """
verify_docker:
  enabled: false
  docker_host: "unix:///tmp/a b.sock"
""",
        """
verify_docker:
  enabled: false
  docker_host: true
""",
        """
docker:
  binary: "docker compose"
""",
        """
docker:
  docker_host: ""
""",
        """
docker:
  docker_host: false
""",
        """
verify_docker:
  enabled: true
  image: "compass-verify:1.0"
  cpus: 0
""",
        """
verify_docker:
  enabled: true
  image: "compass-verify:1.0"
  cpus: .nan
""",
        """
verify_docker:
  enabled: true
  image: "compass-verify:1.0"
  pids_limit: 15
""",
        """
verify_docker:
  enabled: true
  image: "compass-verify:1.0"
  cleanup_timeout_sec: 0
""",
        """
verify_docker:
  enabled: true
  image: "compass-verify:1.0"
  network: ""
""",
        """
verify_docker:
  enabled: true
  image: "compass-verify:1.0"
  memory_limit: ""
""",
        """
verify_docker:
  enabled: true
  image: "compass-verify:1.0"
  shm_size: ""
""",
        """
verify_docker:
  enabled: true
  image: "compass-verify:1.0"
  shm_size: 512
""",
        """
verify_docker:
  enabled: true
  image: "compass-verify:1.0"
  workdir_container: "workspace"
""",
        """
verify_docker:
  enabled: true
  image: "compass-verify:1.0"
  artifacts_container_dir: "compass-artifacts"
""",
        """
verify_docker:
  enabled: true
  image: "compass-verify:1.0"
  artifacts_container_dir: "/workspace/.env"
""",
        """
verify_docker:
  enabled: true
  image: "compass-verify:1.0"
  extra_mounts:
    - source: "/var/run/docker.sock"
      target: "/var/run/docker.sock"
""",
        """
verify_docker:
  enabled: true
  image: "compass-verify:1.0"
  extra_mounts:
    - source: "/opt/app/.env.local"
      target: "/mnt/config"
""",
        """
verify_docker:
  enabled: true
  image: "compass-verify:1.0"
  env_passthrough:
    - "GH_TOKEN"
""",
        """
verify_docker:
  enabled: true
  image: "compass-verify:1.0"
  env_passthrough:
    - "COMPASS_TELEGRAM_BOT_TOKEN"
""",
        """
verify_docker:
  enabled: true
  image: "compass-verify:1.0"
  seccomp_profile: "relative/profile.json"
""",
    ],
)
def test_verify_docker_rejects_invalid_and_insecure_values(
    tmp_path: Path,
    yaml_block: str,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "factory.yaml").write_text(yaml_block, encoding="utf-8")

    with pytest.raises(ConfigLoadError):
        load_factory_config(repo)


def test_verify_docker_container_paths_do_not_scan_host_filesystem(tmp_path: Path) -> None:
    """Container target and artifacts_container_dir must not fail due to host directory size."""
    large_host_dir = tmp_path / "host-web-node-modules"
    large_host_dir.mkdir()
    for idx in range(1030):
        (large_host_dir / f"pkg_{idx}").write_text("ok", encoding="utf-8")

    safe_source = tmp_path / "safe-source"
    safe_source.mkdir()
    (safe_source / "marker.txt").write_text("ok", encoding="utf-8")

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "factory.yaml").write_text(
        f"""
verify_docker:
  enabled: true
  image: "compass-verify:1.0"
  artifacts_container_dir: "{large_host_dir}"
  extra_mounts:
    - source: "{safe_source}"
      target: "{large_host_dir}"
      read_only: true
""",
        encoding="utf-8",
    )

    cfg = load_factory_config(repo)
    assert cfg.verify_docker.artifacts_container_dir == str(large_host_dir)
    assert cfg.verify_docker.extra_mounts == (
        DockerMountSpec(
            source=str(safe_source),
            target=str(large_host_dir),
            read_only=True,
        ),
    )
