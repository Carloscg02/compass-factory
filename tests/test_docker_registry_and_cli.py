from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from compass_factory.adapters.agy_runner import AgyCliRunner
from compass_factory.adapters.docker_runner import DockerAgentRunner
from compass_factory.adapters.opencode_runner import OpenCodeCliRunner
from compass_factory.adapters.runner_factory import build_default_runner_registry
from compass_factory.cli import _build_orchestrator, app
from compass_factory.core.models import (
    DockerRunnerConfig,
    FactoryConfig,
    TelegramConfig,
    TelegramPollSummary,
    VerificationCommands,
)

cli_runner = CliRunner()


def test_build_default_runner_registry_native_and_docker_wrapping() -> None:
    default_reg = build_default_runner_registry()
    assert isinstance(default_reg.get("agy"), AgyCliRunner)
    assert isinstance(default_reg.get("opencode"), OpenCodeCliRunner)

    disabled_reg = build_default_runner_registry(
        docker_config=DockerRunnerConfig(enabled=False)
    )
    assert isinstance(disabled_reg.get("agy"), AgyCliRunner)
    assert isinstance(disabled_reg.get("opencode"), OpenCodeCliRunner)

    docker_cfg = DockerRunnerConfig(enabled=True, image="compass-runner:v2")
    docker_reg = build_default_runner_registry(
        docker_config=docker_cfg,
        docker_binary="docker-custom",
    )
    agy_wrapped = docker_reg.get("agy")
    opencode_wrapped = docker_reg.get("opencode")
    assert isinstance(agy_wrapped, DockerAgentRunner)
    assert isinstance(opencode_wrapped, DockerAgentRunner)
    assert agy_wrapped.name == "agy"
    assert opencode_wrapped.name == "opencode"
    assert isinstance(agy_wrapped.inner, AgyCliRunner)
    assert isinstance(opencode_wrapped.inner, OpenCodeCliRunner)
    assert agy_wrapped.config == docker_cfg


def test_build_orchestrator_and_telegram_command_propagate_docker_config(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    db_path = tmp_path / "factory.db"
    docker_cfg = DockerRunnerConfig(enabled=True, image="compass-runner:ci")

    cfg = FactoryConfig(
        db_path=db_path,
        worktree_base_dir=tmp_path / "worktrees",
        brain_path=None,
        commands=VerificationCommands(),
        docker=docker_cfg,
    )

    _store, orchestrator = _build_orchestrator(cfg)
    agy_runner = orchestrator._runner_registry.get("agy")
    assert isinstance(agy_runner, DockerAgentRunner)
    assert agy_runner.config == docker_cfg

    # Verify telegram_command propagates cfg.docker to both _build_orchestrator and DiscoveryService
    (repo / "factory.yaml").write_text(
        """
docker:
  enabled: true
  image: "compass-runner:tg"
  network: "bridge"
telegram:
  enabled: true
  bot_token_env: "TEST_TG_BOT_TOKEN"
  allowed_chat_ids: [12345]
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("TEST_TG_BOT_TOKEN", "dummy-token-value")

    recorded_docker_configs: list[DockerRunnerConfig | None] = []
    real_build_registry = build_default_runner_registry

    def spy_build_registry(*args: Any, **kwargs: Any) -> Any:
        recorded_docker_configs.append(kwargs.get("docker_config"))
        return real_build_registry(*args, **kwargs)

    class _DummyTelegramService:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        def run_loop(self, **kwargs: Any) -> TelegramPollSummary:
            return TelegramPollSummary(cycles=1)

    monkeypatch.setattr("compass_factory.cli.build_default_runner_registry", spy_build_registry)
    monkeypatch.setattr("compass_factory.cli.TelegramBotService", _DummyTelegramService)

    result = cli_runner.invoke(
        app,
        ["telegram", "--repo", str(repo), "--db", str(tmp_path / "tg.db"), "--once"],
    )
    assert result.exit_code == 0, result.output
    assert len(recorded_docker_configs) == 2
    assert all(
        dc is not None and dc.enabled is True and dc.image == "compass-runner:tg"
        for dc in recorded_docker_configs
    )


def test_render_config_tables_displays_docker_settings_without_secrets(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    monkeypatch.setenv("OPENAI_API_KEY", "sk-super-secret-value")
    (repo / "factory.yaml").write_text(
        """
docker:
  enabled: true
  image: "compass-runner:1.2"
  network: "none"
  memory_limit: "4g"
  cpus: 2.0
  pids_limit: 512
  env_passthrough:
    - "OPENAI_API_KEY"
""",
        encoding="utf-8",
    )

    result = cli_runner.invoke(app, ["config", "--repo", str(repo)])
    assert result.exit_code == 0, result.output
    assert "docker.enabled" in result.stdout
    assert "True" in result.stdout
    assert "compass-runner:1.2" in result.stdout
    assert "none" in result.stdout
    assert "4g" in result.stdout
    assert "512" in result.stdout
    assert "sk-super-secret-value" not in result.stdout
    # Also ensure no Telegram token placeholder leaks
    assert TelegramConfig().bot_token_env not in result.stdout
