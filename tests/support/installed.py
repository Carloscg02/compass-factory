"""Installs a pretended program of a provider where the operator would put the real one."""

from __future__ import annotations

from pathlib import Path

from compass_factory.adapters.chat_installed import INSTALLED
from compass_factory.adapters.chat_login import Account

_SOURCE = Path(__file__).with_name("fake_provider.py").read_text(encoding="utf-8")


def install(agents: Path, name: str) -> Path:
    folder = agents / name
    places = [INSTALLED[name].program]
    if name == "codex":
        places.append("node_modules/@openai/codex/bin/codex.js")
        folder.mkdir(parents=True)
        (folder / "node").symlink_to("/usr/bin/python3")
    for place in places:
        path = folder / place
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_SOURCE.replace('NAME = "claude"', f'NAME = "{name}"'), encoding="utf-8")
        path.chmod(0o755)
    return folder


def account(tmp_path: Path, name: str) -> Account:
    folder = install(tmp_path / "agents", name)
    return Account(INSTALLED[name], folder, tmp_path / f"{name}-home")


def asked(home: Path) -> list[str]:
    """How the scripted program of each agent was started, one line each time."""
    path = home / "asked"
    return path.read_text().splitlines() if path.exists() else []
