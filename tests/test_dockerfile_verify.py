from __future__ import annotations

import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DOCKERFILE_VERIFY_PATH = PROJECT_ROOT / "docker" / "Dockerfile.verify"


def test_dockerfile_verify_structure_and_security_invariants() -> None:
    assert DOCKERFILE_VERIFY_PATH.is_file(), "docker/Dockerfile.verify must exist"
    content = DOCKERFILE_VERIFY_PATH.read_text(encoding="utf-8")

    # Base image ubuntu:24.04 with multi-arch support
    assert re.search(r"^FROM\s+ubuntu:24\.04\b", content, re.MULTILINE)
    assert "TARGETARCH" in content
    assert "amd64" in content
    assert "arm64" in content

    # Python verify venv with required packages and compass install hook
    assert "/opt/verify-venv" in content
    for pkg in ("pytest", "ruff", "httpx", "fastapi", "uvicorn", "pyyaml", "typer", "rich"):
        assert pkg in content
    assert "INSTALL_COMPASS" in content
    assert "COMPASS_INSTALL_CMD" in content

    # Node.js 22, Playwright Chromium, and /opt/web-node-modules
    assert "node" in content.lower()
    assert "22" in content
    assert "PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright" in content
    assert "INSTALL_PLAYWRIGHT" in content
    assert "playwright" in content.lower()
    assert "chromium" in content.lower()
    assert "/opt/web-node-modules" in content

    # Configurable non-root user and final USER directive
    assert "RUNNER_UID" in content
    assert "RUNNER_GID" in content
    assert "RUNNER_USER" in content
    user_directives = re.findall(r"^USER\s+(.+)$", content, re.MULTILINE)
    assert user_directives, "Dockerfile.verify must declare a non-root USER"
    assert user_directives[-1].strip().lower() not in {"root", "0", "0:0"}

    # Working directory
    assert re.search(r"^WORKDIR\s+/workspace\s*$", content, re.MULTILINE)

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


def test_verify_installs_factory_python_dependencies() -> None:
    """A missing web extra broke collection before any criterion could run."""
    import tomllib

    project = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text())["project"]
    extras = project["optional-dependencies"]
    install = DOCKERFILE_VERIFY_PATH.read_text().split("pip install --no-cache-dir \\\n", 1)[1]
    install = install.split("\n\n", 1)[0].lower()
    for requirement in project["dependencies"] + extras["dev"] + extras["web"]:
        name = re.split("[<>~=!]", requirement)[0].lower()
        assert re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", install), requirement
