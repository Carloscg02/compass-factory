from __future__ import annotations

from dataclasses import is_dataclass
from pathlib import Path

import pytest

from compass_factory.adapters.config_loader import ConfigLoadError, load_factory_config
from compass_factory.core.models import DockerMountSpec, DockerRunnerConfig


def test_docker_config_defaults_without_section_and_when_disabled(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()

    cfg = load_factory_config(repo)
    assert is_dataclass(cfg.docker)
    assert isinstance(cfg.docker, DockerRunnerConfig)
    assert cfg.docker == DockerRunnerConfig()
    assert cfg.docker.enabled is False
    assert cfg.docker.image == "compass-factory-runner:latest"
    assert cfg.docker.network == "bridge"
    assert cfg.docker.memory_limit == "2g"
    assert cfg.docker.cpus == 1.0
    assert cfg.docker.pids_limit == 256
    assert cfg.docker.user is None
    assert cfg.docker.workdir_container == "/workspace"
    assert cfg.docker.remove_container is True
    assert cfg.docker.cleanup_timeout_sec == 5
    assert cfg.docker.seccomp_profile is None
    assert cfg.docker.extra_mounts == ()
    assert cfg.docker.env_passthrough == ()

    (repo / "factory.yaml").write_text(
        """
docker:
  enabled: false
""",
        encoding="utf-8",
    )
    cfg_disabled = load_factory_config(repo)
    assert cfg_disabled.docker.enabled is False
    assert cfg_disabled.docker.network == "bridge"
    assert cfg_disabled.docker.memory_limit == "2g"
    assert cfg_disabled.docker.cpus == 1.0
    assert cfg_disabled.docker.pids_limit == 256
    assert cfg_disabled.docker.workdir_container == "/workspace"
    assert cfg_disabled.docker.remove_container is True
    assert cfg_disabled.docker.cleanup_timeout_sec == 5


def test_docker_config_valid_full_load_and_cascade(tmp_path: Path) -> None:
    global_cfg = tmp_path / "global.yaml"
    global_cfg.write_text(
        """
docker:
  enabled: true
  image: "custom-runner:1.0"
  network: "none"
  memory_limit: "4g"
  cpus: 2.5
  pids_limit: 512
  user: "1000:1000"
  workdir_container: "/app"
  remove_container: false
  cleanup_timeout_sec: 10
  seccomp_profile: "unconfined"
  extra_mounts:
    - source: "/opt/cache"
      target: "/cache"
      read_only: true
  env_passthrough:
    - "OPENAI_API_KEY"
""",
        encoding="utf-8",
    )

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "factory.yaml").write_text(
        """
docker:
  memory_limit: "3g"
  extra_mounts:
    - source: "/opt/tools"
      target: "/tools"
  env_passthrough:
    - "ANTHROPIC_API_KEY"
    - "AGY_CONFIG"
""",
        encoding="utf-8",
    )

    cfg = load_factory_config(repo, global_config_path=global_cfg)
    assert cfg.docker.enabled is True
    assert cfg.docker.image == "custom-runner:1.0"
    assert cfg.docker.network == "none"
    assert cfg.docker.memory_limit == "3g"
    assert cfg.docker.cpus == 2.5
    assert cfg.docker.pids_limit == 512
    assert cfg.docker.user == "1000:1000"
    assert cfg.docker.workdir_container == "/app"
    assert cfg.docker.remove_container is False
    assert cfg.docker.cleanup_timeout_sec == 10
    assert cfg.docker.seccomp_profile == "unconfined"
    assert cfg.docker.extra_mounts == (
        DockerMountSpec(source="/opt/tools", target="/tools", read_only=False),
    )
    assert cfg.docker.env_passthrough == ("ANTHROPIC_API_KEY", "AGY_CONFIG")


@pytest.mark.parametrize(
    "yaml_block",
    [
        "docker: invalid_string",
        """
docker:
  enabled: true
  cpus: 0
""",
        """
docker:
  enabled: true
  cpus: -1.5
""",
        """
docker:
  enabled: true
  pids_limit: 15
""",
        """
docker:
  enabled: true
  cleanup_timeout_sec: 0
""",
        """
docker:
  enabled: true
  cleanup_timeout_sec: -2
""",
        """
docker:
  enabled: true
  image: "   "
""",
        """
docker:
  enabled: true
  workdir_container: "workspace"
""",
        """
docker:
  enabled: true
  workdir_container: ""
""",
        """
docker:
  enabled: true
  extra_mounts:
    - source: ""
      target: "/mnt/data"
""",
        """
docker:
  enabled: true
  extra_mounts:
    - source: "/opt/data"
      target: "relative/target"
""",
        """
docker:
  enabled: true
  extra_mounts:
    - source: "relative/source"
      target: "/mnt/data"
""",
        """
docker:
  enabled: true
  extra_mounts:
    - source: "/var/run/docker.sock"
      target: "/var/run/docker.sock"
""",
        """
docker:
  enabled: true
  extra_mounts:
    - source: "/opt/app/.env"
      target: "/mnt/.env"
""",
        """
docker:
  enabled: true
  extra_mounts:
    - source: "/opt/app/.env.production"
      target: "/mnt/config"
""",
        """
docker:
  enabled: true
  extra_mounts:
    - source: "/opt/app/config"
      target: "/workspace/.env.local"
""",
        """
docker:
  enabled: true
  env_passthrough:
    - ""
""",
        """
docker:
  enabled: true
  env_passthrough:
    - "COMPASS_TELEGRAM_BOT_TOKEN"
""",
        """
docker:
  enabled: true
  env_passthrough:
    - "TELEGRAM_BOT_TOKEN"
""",
        """
docker:
  enabled: true
  env_passthrough:
    - "GH_TOKEN"
""",
        """
docker:
  enabled: true
  env_passthrough:
    - "GITHUB_TOKEN"
""",
        """
docker:
  enabled: true
  env_passthrough:
    - "gh_token"
""",
        """
docker:
  enabled: true
  pids_limit: 16.5
""",
        """
docker:
  enabled: true
  cleanup_timeout_sec: 5.5
""",
        """
docker:
  enabled: true
  seccomp_profile: ""
""",
        """
docker:
  enabled: true
  seccomp_profile: "relative/seccomp.json"
""",
        """
docker:
  enabled: true
  seccomp_profile: "/opt/app/.env"
""",
    ],
)
def test_docker_config_rejects_invalid_and_insecure_values(
    tmp_path: Path,
    yaml_block: str,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "factory.yaml").write_text(yaml_block, encoding="utf-8")

    with pytest.raises(ConfigLoadError):
        load_factory_config(repo)


@pytest.mark.parametrize("runner", ['"  "', "null", "false", "[]"])
def test_explicit_mount_runner_must_be_nonempty_string(tmp_path: Path, runner: str) -> None:
    (tmp_path / "factory.yaml").write_text(
        f"""
docker:
  extra_mounts:
    - source: /opt/session
      target: /root/.codex
      runner: {runner}
""",
        encoding="utf-8",
    )
    with pytest.raises(ConfigLoadError, match="runner"):
        load_factory_config(tmp_path)


def test_codex_rootless_setfcap_only_from_global_config(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    assert load_factory_config(repo).docker.codex_rootless_setfcap is False
    global_yaml = tmp_path / "global.yaml"
    settings = 'docker: {user: "0:0", codex_rootless_setfcap: true}\n'
    global_yaml.write_text(settings)
    local_yaml = repo / "factory.yaml"
    local_yaml.write_text("docker: {memory_limit: 2g}\n")
    assert load_factory_config(repo, global_yaml).docker.codex_rootless_setfcap is True
    local_yaml.write_text(settings)
    with pytest.raises(ConfigLoadError, match="codex_rootless_setfcap"):
        load_factory_config(repo)
    local_yaml.write_text("docker: {binary: other}\n")
    with pytest.raises(ConfigLoadError, match="codex_rootless_setfcap"):
        load_factory_config(repo, global_yaml)


@pytest.mark.parametrize(
    "settings",
    [
        'user: "0:0", codex_rootless_setfcap: "false"',
        "codex_rootless_setfcap: 1",
        "codex_rootless_setfcap: true",
        'user: "1000:1000", codex_rootless_setfcap: true',
    ],
)
def test_invalid_codex_rootless_config(tmp_path: Path, settings: str) -> None:
    global_yaml = tmp_path / "global.yaml"
    global_yaml.write_text(f"docker: {{{settings}}}\n")
    with pytest.raises(ConfigLoadError, match="codex_rootless_setfcap"):
        load_factory_config(tmp_path, global_yaml)
