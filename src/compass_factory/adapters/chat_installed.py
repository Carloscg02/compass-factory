"""The agents that the operator installs and the person connects with an account of their own.

Each one is the program of its provider, unmodified, inside the jail of the chat. Its account lives
in a home of its own: never the one of the factory, nor of another agent.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from compass_factory.adapters import chat_account, chat_home, claude_acp
from compass_factory.adapters.chat_agents import (
    FORGET_TIMEOUT,
    HOME_IN_JAIL,
    REPO_IN_JAIL,
    finish,
    jail,
)
from compass_factory.core.chat import ChatAgent, Launch

PACKAGE_IN_JAIL = "/run/package"
_SESSION = re.compile(r"[0-9a-f][0-9a-f-]{35}")
_CLAUDE_KEY = ".kband-key"

# Builds the arguments of a program: its folder, its home, the repository and what it is told.
Command = Callable[..., list[str]]


@dataclass(frozen=True, slots=True)
class Installed:
    name: str
    label: str
    # Where its program is, in the folder where root installed it.
    program: str
    command: Command
    # What it writes when it has an account: any of these.
    accounts: tuple[str, ...]
    # What to set in each session.
    options: dict[str, str]
    # What it is told to get an account, and to give it back.
    login: tuple[str, ...]
    logout: tuple[str, ...]
    # Where it sends the person, and whether it waits for a code from there.
    site: str
    asks: bool
    # The mode in which it writes and runs things, for a copy of its own.
    working_mode: str = ""
    # Whether renewing its account changes it for good. If not, nothing has to come back.
    renews: bool = True

    def installed(self, folder: Path) -> bool:
        found = (folder / self.program).is_file()
        return found and (self.name != "codex" or _node(folder) is not None)

    def ready(self, home: Path) -> bool:
        return any(chat_home.has(home, account) for account in self.accounts)

    def connected(self, home: Path) -> None:
        """The person has just connected an account: it is used instead of a key of the API."""
        if self.name == "claude":
            chat_home.remove(home, _CLAUDE_KEY)

    def run(self, folder: Path, home: Path, repo: Path, *args: str) -> list[str]:
        # Also after somebody deletes it to take the account away.
        home.mkdir(parents=True, exist_ok=True, mode=0o700)
        return self.command(folder, home, repo, *args)

    def agent(self, folder: Path, home: Path, model: str = "") -> ChatAgent | None:
        """None when it is not installed."""
        if not self.installed(folder):
            return None

        def launch(repo: Path, own: Path | None = None) -> Launch:
            home.mkdir(parents=True, exist_ok=True, mode=0o700)
            return Launch(_TALK[self.name](folder, own or home, repo, False), REPO_IN_JAIL, {})

        def share(own: Path, back: bool = True) -> None:
            for account in self.accounts:
                chat_account.share(home, own, account, back and self.renews)

        def works(copy: Path, own: Path) -> Launch:
            home.mkdir(parents=True, exist_ok=True, mode=0o700)
            return Launch(_TALK[self.name](folder, own, copy, True), REPO_IN_JAIL, {})

        async def forget(session_id: str, own: Path | None = None) -> None:
            at = own or home
            if not _SESSION.fullmatch(session_id):
                raise ValueError("not a session")
            args = _DELETE.get(self.name)
            if args:
                with tempfile.TemporaryDirectory() as nothing:
                    argv = self.run(folder, at, Path(nothing), *args, session_id)
                    code, _ = await finish(argv, FORGET_TIMEOUT)
                if code and any(at.rglob(_TALKS[self.name].format(session_id))):
                    raise RuntimeError(f"{self.name} ended with code {code}")
            if self.name != "codex":
                _erase(at, session_id)

        async def sees(current: str) -> str:
            return current  # All of theirs do.

        return ChatAgent(
            self.name,
            self.label,
            launch,
            forget,
            sees,
            lambda: True,
            lambda: self.ready(home),
            self.options | ({"model": model} if model else {}),
            works=works,
            share=share,
            working_mode=self.working_mode,
        )


def _erase(home: Path, session_id: str) -> None:
    """What a program leaves of a conversation, or all of it when it cannot delete it."""
    for left in list(home.rglob(f"*{session_id}*")):
        if left.is_dir() and not left.is_symlink():
            shutil.rmtree(left)
        else:
            left.unlink(missing_ok=True)


# -- Codex: the adapter of npm, which speaks ACP ------------------------------------------------

_CODEX = "@openai/codex/bin/codex.js"
_CODEX_ACP = "@agentclientprotocol/codex-acp/dist/index.js"


def _node(folder: Path) -> Path | None:
    """The one that comes with it, or the one of the system."""
    found = shutil.which("node", path=f"{folder}{os.pathsep}{os.environ.get('PATH', '')}")
    return Path(found).resolve() if found else None


def _codex(
    folder: Path,
    home: Path,
    repo: Path,
    *args: str,
    script: str = _CODEX,
    write: bool = False,
) -> list[str]:
    node = _node(folder)
    if node is None:
        raise RuntimeError("node is required to run codex")
    # Otherwise the adapter trusts the repository, and runs the programs that it configures.
    trust = {"projects": {REPO_IN_JAIL: {"trust_level": "untrusted"}}}
    # Of today, and not from what was kept of each page.
    config = {**trust, "web_search": "live"}
    return jail(
        node,
        [f"{PACKAGE_IN_JAIL}/node_modules/{script}", *args],
        repo=repo,
        home=home,
        env={"CODEX_CONFIG": json.dumps(config)},
        mounts={PACKAGE_IN_JAIL: folder},
        write=write,
    )


CODEX = Installed(
    name="codex",
    label="Codex",
    program=f"node_modules/{_CODEX_ACP}",
    command=_codex,
    accounts=(".codex/auth.json",),
    # It starts in ``agent``, where it can approve itself.
    options={"mode": "read-only"},
    # Its own jail does not fit inside of ours, which is the one that counts.
    working_mode="agent-full-access",
    login=("login", "--device-auth"),
    logout=("logout",),
    site=r"https://auth\.openai\.com/",
    asks=False,
)


# -- Claude: its own program, and a translator to ACP that runs outside of the jail -------------


def _claude(folder: Path, home: Path, repo: Path, *args: str, write: bool = False) -> list[str]:
    env = {
        # With an account that is not valid it would try for minutes without a word.
        "CLAUDE_CODE_MAX_RETRIES": "2",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "DISABLE_AUTOUPDATER": "1",
    }
    return jail(folder / CLAUDE.program, list(args), repo=repo, home=home, env=env, write=write)


def _claude_talk(folder: Path, home: Path, repo: Path, write: bool) -> list[str]:
    args = list(claude_acp.WORKS if write else claude_acp.READ_ONLY)
    if chat_home.has(home, _CLAUDE_KEY):
        args += ["--settings", json.dumps({"apiKeyHelper": f"cat {HOME_IN_JAIL}/{_CLAUDE_KEY}"})]
    talks = home / ".claude/projects" / REPO_IN_JAIL.replace("/", "-")
    program = json.dumps(_claude(folder, home, repo, *args, write=write))
    return [sys.executable, "-I", claude_acp.__file__, str(talks), program]


CLAUDE = Installed(
    name="claude",
    label="Claude",
    program="claude",
    command=_claude,
    accounts=(".claude/.credentials.json", _CLAUDE_KEY),
    options={},
    login=("auth", "login"),
    logout=("auth", "logout"),
    site=r"https://(claude\.ai|claude\.com|platform\.claude\.com)/",
    asks=True,
)


def claude_key(home: Path, key: str) -> None:
    """The key of the API goes in a file of its home: never in its arguments."""
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    chat_home.write(home, _CLAUDE_KEY, key)


# -- Antigravity: its own program, which speaks ACP ---------------------------------------------

_AGY_HOME = ".gemini/antigravity-cli"
_AGY_RULES = {
    "permissions": {
        "allow": ["read_url(*)"],
        "deny": ["command(*)", "write_file(*)", "mcp(*)", "execute_url(*)"],
    }
}


def _agy(folder: Path, home: Path, repo: Path, *args: str, write: bool = False) -> list[str]:
    # It runs the hooks and the servers that a repository brings here.
    hide = (".agents", ".agent", ".gemini")
    return jail(folder / AGY.program, list(args), repo=repo, home=home, hide=hide, write=write)


def _agy_talk(folder: Path, home: Path, repo: Path, write: bool) -> list[str]:
    # It does not ask before writing, only obeys this. Each time: it may have changed.
    chat_home.write(home, f"{_AGY_HOME}/settings.json", json.dumps({} if write else _AGY_RULES))
    return _agy(folder, home, repo, "acp", "--disable-telemetry", write=write)


AGY = Installed(
    name="agy",
    label="Antigravity",
    program="agy",
    command=_agy,
    # The name changed between versions. The last one is a mark, and it is empty.
    accounts=tuple(
        f"{_AGY_HOME}/antigravity-oauth-token{end}" for end in ("", "-unified", "-unified-session")
    ),
    renews=False,
    options={"mode": "default"},
    login=("login", "--no-browser"),
    logout=("logout",),
    site=r"https://accounts\.google\.com/",
    asks=True,
)


INSTALLED = {agent.name: agent for agent in (CODEX, CLAUDE, AGY)}
# How each one is started to talk.
_TALK: dict[str, Callable[[Path, Path, Path, bool], list[str]]] = {
    "codex": lambda folder, home, repo, write: _codex(
        folder, home, repo, script=_CODEX_ACP, write=write
    ),
    "claude": _claude_talk,
    "agy": _agy_talk,
}
# What deletes a conversation, and which files are the conversation.
_DELETE = {"codex": ("delete", "--force"), "agy": ("conversations", "clean", "--yes")}
_TALKS = {"codex": "*{}*.jsonl*", "agy": "{}.db"}


def codex_login(folder: Path, home: Path) -> int:
    """Codex shows an address and a code, and waits for the person to use them."""
    with tempfile.TemporaryDirectory() as nothing:
        argv = CODEX.run(folder, home, Path(nothing), *CODEX.login)
        return subprocess.run(argv, env={}, stdin=subprocess.DEVNULL, check=False).returncode
