from __future__ import annotations

import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DOCKERFILE_PATH = PROJECT_ROOT / "docker" / "Dockerfile.runner"


def test_dockerfile_runner_structure_and_security_invariants() -> None:
    assert DOCKERFILE_PATH.is_file(), "docker/Dockerfile.runner must exist"
    content = DOCKERFILE_PATH.read_text(encoding="utf-8")

    # Base image ubuntu:24.04 with multi-arch support
    assert re.search(
        r"^FROM\s+ubuntu:24\.04\b",
        content,
        re.MULTILINE,
    )
    assert "TARGETARCH" in content

    # Required system & Python tooling
    for token in ("python3", "python3-pip", "python3-venv", "git", "pytest", "ruff"):
        assert token in content

    # Configurable non-root user and final USER directive
    assert "RUNNER_UID" in content
    assert "RUNNER_GID" in content
    assert "RUNNER_USER" in content
    user_directives = re.findall(r"^USER\s+(.+)$", content, re.MULTILINE)
    assert user_directives, "Dockerfile.runner must declare a non-root USER"
    assert user_directives[-1].strip().lower() not in {"root", "0", "0:0"}

    # Working directory
    assert re.search(r"^WORKDIR\s+/workspace\s*$", content, re.MULTILINE)

    # Declarative/parametrized CLI runtime installation hooks
    assert "opencode" in content.lower()
    assert "agy" in content.lower()
    assert "INSTALL_COMPASS" in content
    assert "COMPASS_INSTALL_CMD" in content

    # Zero personal hardcoding, secrets, or .env copies
    assert not re.search(r"/home/[a-zA-Z0-9_-]+", content)
    for forbidden in (
        ".env",
        "docker.sock",
        "COMPASS_TELEGRAM_BOT_TOKEN",
        "TELEGRAM_BOT_TOKEN",
        "GH_TOKEN",
        "GITHUB_TOKEN",
    ):
        assert forbidden not in content
