"""TDD tests for SubprocessOperationalProbe and global-vs-repo config barrier (Spec 24)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from compass_factory.adapters.config_loader import ConfigLoadError, load_factory_config
from compass_factory.adapters.operational_probe import (
    SubprocessOperationalProbe,
    build_sanitized_probe_env,
)
from compass_factory.core.models import OperationalFactLevel, OperationalProbeConfig


def test_build_sanitized_probe_env_strips_secrets_and_neutralizes_home(tmp_path: Path) -> None:
    neutral_dir = tmp_path / "neutral"
    neutral_dir.mkdir()
    fake_parent_env = {
        "PATH": "/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "HOME": "/home/personal-user",
        "TMPDIR": "/tmp/personal-tmp",
        "GH_TOKEN": "ghp_secret_should_vanish",
        "GITHUB_TOKEN": "ghp_secret_2",
        "COMPASS_TELEGRAM_BOT_TOKEN": "12345:secret",
        "TELEGRAM_BOT_TOKEN": "12345:secret2",
        "OPENAI_API_KEY": "sk-secret",
        "MY_CUSTOM_PASSWORD": "hunter2-password",
    }
    sanitized = build_sanitized_probe_env(neutral_dir, base_env=fake_parent_env)

    assert sanitized["PATH"] == "/usr/bin:/bin"
    assert sanitized["LANG"] == "C.UTF-8"
    assert sanitized["HOME"] == str(neutral_dir)
    assert sanitized["TMPDIR"] == str(neutral_dir)
    for forbidden in (
        "GH_TOKEN",
        "GITHUB_TOKEN",
        "COMPASS_TELEGRAM_BOT_TOKEN",
        "TELEGRAM_BOT_TOKEN",
        "OPENAI_API_KEY",
        "MY_CUSTOM_PASSWORD",
    ):
        assert forbidden not in sanitized


def test_subprocess_operational_probe_uses_neutral_cwd_sanitized_env_and_redacts_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GH_TOKEN", "ghp_should_never_appear_in_probe_12345")
    monkeypatch.setenv("CUSTOM_API_SECRET", "super-secret-leak-999")
    probe = SubprocessOperationalProbe()

    # Probe inspects cwd, HOME, and env, and emits a synthetic token + private path
    script = (
        "import os, json; "
        "print(json.dumps({"
        "'cwd': os.getcwd(), "
        "'home': os.environ.get('HOME'), "
        "'has_gh': 'GH_TOKEN' in os.environ, "
        "'has_secret': 'CUSTOM_API_SECRET' in os.environ"
        "})); "
        "print('token=ghp_abcdefghijklmnopqrstuvwxyz123456 /home/alice/key')"
    )
    cfg = OperationalProbeConfig(
        id="probe:inspect",
        command=(sys.executable, "-c", script),
        environment="production",
        timeout_sec=30,
        max_output_bytes=4096,
    )
    result = probe.run_probe(cfg, max_timeout_sec=10)

    assert result.ok is True
    assert result.value is not None
    assert str(tmp_path) not in result.value
    assert "compass-ops-probe-" in result.value
    assert '"has_gh": false' in result.value.lower()
    assert '"has_secret": false' in result.value.lower()
    assert "ghp_abcdefghijklmnopqrstuvwxyz123456" not in result.value
    assert "/home/alice/" not in result.value
    assert result.redactions_applied >= 2
    assert os.environ["GH_TOKEN"] == "ghp_should_never_appear_in_probe_12345"


def test_subprocess_operational_probe_timeout_failure_and_shell_wrapper_rejected() -> None:
    probe = SubprocessOperationalProbe()

    timeout_cfg = OperationalProbeConfig(
        id="probe:slow",
        command=(sys.executable, "-c", "import time; time.sleep(3)"),
        timeout_sec=20,
    )
    timeout_res = probe.run_probe(timeout_cfg, max_timeout_sec=1)
    assert timeout_res.ok is False
    assert timeout_res.error is not None
    assert "timed out" in timeout_res.error.lower()

    fail_cfg = OperationalProbeConfig(
        id="probe:fail",
        command=(sys.executable, "-c", "import sys; sys.stderr.write('boom'); sys.exit(2)"),
    )
    fail_res = probe.run_probe(fail_cfg)
    assert fail_res.ok is False
    assert fail_res.error is not None
    assert "boom" in fail_res.error

    shell_cfg = OperationalProbeConfig(
        id="probe:shell",
        command=("sh", "-c", "echo hi"),
    )
    shell_res = probe.run_probe(shell_cfg)
    assert shell_res.ok is False
    assert "shell" in (shell_res.error or "").lower()


def test_cascade_config_loader_loads_global_ops_and_blocks_repo_privilege_escalation(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo-a"
    repo.mkdir()

    global_cfg = tmp_path / "global.yaml"
    global_cfg.write_text(
        f"""
operational_context:
  enabled: true
  default_environment: production
  max_chars: 2200
  compact_max_chars: 1200
  discovery_probe_timeout_sec: 8
  projects:
    repo-a:
      repo_path: {repo}
      facts:
        - key: health_url
          value: http://10.20.30.40:8787/api/health
          topic: ci-cd-deploy
          environment: production
          level: observed
          source: install:systemd
          observed_at: "2026-12-14T10:00:00Z"
          ttl: 24h
      probes:
        - id: probe:health-bind
          command: ["{sys.executable}", "-c", "print('ok')"]
          environment: production
          topic: ci-cd-deploy
          fact_key: health_url
          ttl: 12h
          timeout_sec: 5
          max_output_bytes: 2048
          verify_on_resolve: false
""",
        encoding="utf-8",
    )

    # Repo may safely narrow default_environment / budgets within global bounds
    (repo / "factory.yaml").write_text(
        """
operational_context:
  default_environment: staging
  max_chars: 1800
  compact_max_chars: 900
""",
        encoding="utf-8",
    )
    cfg = load_factory_config(repo, global_config_path=global_cfg)
    assert cfg.operational_context.enabled is True
    assert cfg.operational_context.default_environment == "staging"
    assert cfg.operational_context.max_chars == 1800
    assert cfg.operational_context.compact_max_chars == 900
    assert cfg.operational_context.discovery_probe_timeout_sec == 8
    proj = cfg.operational_context.projects["repo-a"]
    assert proj.facts[0].level == OperationalFactLevel.OBSERVED
    assert proj.facts[0].value == "http://10.20.30.40:8787/api/health"
    assert proj.probes[0].id == "probe:health-bind"

    # Repo attempting to inject privileged facts, probes, or sources must fail closed
    for malicious_yaml in (
        "operational_context:\n  projects:\n    repo-a: {}\n",
        "operational_context:\n  facts: []\n",
        "operational_context:\n  probes: []\n",
        "operational_context:\n  sources: []\n",
        "operational_context:\n  discovery_probe_timeout_sec: 5\n",
        "operational_context:\n  max_chars: 5000\n",
    ):
        (repo / "factory.yaml").write_text(malicious_yaml, encoding="utf-8")
        with pytest.raises(ConfigLoadError):
            load_factory_config(repo, global_config_path=global_cfg)


def test_cascade_config_loader_rejects_shell_probe_and_oversized_discovery_timeout(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo-b"
    repo.mkdir()
    global_cfg = tmp_path / "global.yaml"

    global_cfg.write_text(
        """
operational_context:
  discovery_probe_timeout_sec: 15
""",
        encoding="utf-8",
    )
    with pytest.raises(ConfigLoadError, match="discovery_probe_timeout_sec"):
        load_factory_config(repo, global_config_path=global_cfg)

    global_cfg.write_text(
        """
operational_context:
  projects:
    repo-b:
      probes:
        - id: probe:shell
          command: ["bash", "-c", "cat /etc/passwd"]
""",
        encoding="utf-8",
    )
    with pytest.raises(ConfigLoadError, match="shell"):
        load_factory_config(repo, global_config_path=global_cfg)

    global_cfg.write_text("operational_context:\n  enabled: false\n", encoding="utf-8")
    (repo / "factory.yaml").write_text("operational_context:\n  enabled: true\n", encoding="utf-8")
    with pytest.raises(ConfigLoadError, match="re-enable"):
        load_factory_config(repo, global_config_path=global_cfg)
