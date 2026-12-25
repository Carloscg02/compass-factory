"""How each chat agent is launched. The jail, not the agent's own rules, enforces read-only."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from compass_factory.adapters.acp_process import AcpProcess
from compass_factory.core.chat import ChatAgent, Launch

REPO_IN_JAIL = "/repo"
HOME_IN_JAIL = "/home/agent"
CONFIG_IN_JAIL = "/run/config"
PACKAGE_IN_JAIL = "/run/package"
_FORGET_TIMEOUT = 60
_MODELS_TIMEOUT = 20
# Free models that read a screenshot well when they were tried, the best first.
_TRUSTED = (
    "opencode/hy4-flash-free",
    "opencode/muse-ember-1.1-free",
    "opencode/deepseek-v4.1-flash-free",
    "opencode/mimo-v2.6-flash-free",
)
_SYSTEM_PATHS = ("/usr", "/etc", "/bin", "/lib", "/lib64", "/sbin")
_READ_ONLY_POLICY = {
    "*": "deny",
    "read": "allow",
    "grep": "allow",
    "glob": "allow",
    "list": "allow",
}


def jail(
    binary: Path,
    args: list[str],
    *,
    repo: Path,
    home: Path,
    env: dict[str, str] | None = None,
    mounts: dict[str, Path] | None = None,
) -> list[str]:
    """Run `binary` seeing only the system, a read-only repo and its own private home.

    ``mounts`` are more folders to see, read-only too, by the path they have inside. No secret goes
    in ``env``: everybody in the server can read the arguments of a process.
    """
    bwrap = shutil.which("bwrap")
    if bwrap is None:
        raise RuntimeError("bwrap is required to run a chat agent")
    argv = [bwrap, "--unshare-all", "--share-net", "--die-with-parent", "--clearenv"]
    for path in _SYSTEM_PATHS:
        if os.path.islink(path):
            argv += ["--symlink", os.readlink(path), path]
        elif os.path.exists(path):
            argv += ["--ro-bind", path, path]
    # Some systems (systemd-resolved, WSL) keep the real resolv.conf outside /etc.
    resolv = os.path.realpath("/etc/resolv.conf")
    if not resolv.startswith("/etc/") and os.path.exists(resolv):
        argv += ["--ro-bind", resolv, resolv]
    argv += ["--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp"]
    argv += ["--bind", str(home), HOME_IN_JAIL, "--ro-bind", str(repo), REPO_IN_JAIL]
    argv += ["--ro-bind", str(binary), "/run/agent", "--chdir", REPO_IN_JAIL]
    for inside, outside in (mounts or {}).items():
        argv += ["--ro-bind", str(outside), inside]
    usual = {"HOME": HOME_IN_JAIL, "PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8"}
    for key, value in (usual | (env or {})).items():
        argv += ["--setenv", key, value]
    return [*argv, "/run/agent", *args]


async def _finish(argv: list[str], timeout: float) -> tuple[int | None, bytes]:
    """Run something to its end: its code and what it complained about."""
    process = await asyncio.create_subprocess_exec(
        *argv,
        env={},
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        _, output = await asyncio.wait_for(process.communicate(), timeout)
    finally:
        with contextlib.suppress(ProcessLookupError):
            process.kill()
        await process.wait()
    return process.returncode, output


def opencode_agent(binary: Path, home: Path, prepared: Path) -> ChatAgent:
    account = home / ".local/share/opencode/auth.json"
    settings = (prepared, home / ".config/opencode", home / ".opencode")

    def billed() -> bool:
        """Whether it has an account, or a provider that somebody configured by hand."""
        if account.is_file() and account.stat().st_size > 2:
            return True
        files = [file for folder in settings for file in folder.glob("*.json*")]
        return any(
            '"provider"' in file.read_text(encoding="utf-8", errors="replace")
            for file in files
            if file.stem in ("opencode", "config") and file.is_file()
        )

    def command(args: list[str], repo: Path) -> list[str]:
        config = {"permission": _READ_ONLY_POLICY, "share": "disabled", "autoupdate": False}
        if not billed():
            # Its own provider, which without a key only offers the free models.
            config["enabled_providers"] = ["opencode"]
        env = {
            # The repository is what is being asked about, not a source of plugins or permissions.
            "OPENCODE_DISABLE_PROJECT_CONFIG": "1",
            "OPENCODE_CONFIG_CONTENT": json.dumps(config),
        }
        # This server runs npm on this folder: the agent must not write in it.
        mounts = {}
        if (prepared / "package.json").is_file():
            mounts[f"{CONFIG_IN_JAIL}/opencode"] = prepared
            env["XDG_CONFIG_HOME"] = CONFIG_IN_JAIL
        return jail(binary, args, repo=repo, home=home, env=env, mounts=mounts)

    def launch(repo: Path) -> Launch:
        return Launch(command(["acp"], repo), REPO_IN_JAIL, {})

    async def forget(session_id: str) -> None:
        if session_id.startswith("-"):
            raise ValueError("not a session but an option")
        with tempfile.TemporaryDirectory() as nothing:
            argv = command(["session", "delete", session_id], Path(nothing))
            code, output = await _finish(argv, _FORGET_TIMEOUT)
        if code and b"Session not found" not in output:
            raise RuntimeError(f"opencode ended with code {code}")

    async def sees(current: str) -> str | None:
        # Asked each time: which models are free, and which there are, changes from day to day.
        with tempfile.TemporaryDirectory() as nothing:
            process = await asyncio.create_subprocess_exec(
                *command(["models", "--verbose"], Path(nothing)),
                env={},
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            try:
                output, _ = await asyncio.wait_for(process.communicate(), _MODELS_TIMEOUT)
            except TimeoutError:
                return None
            finally:
                with contextlib.suppress(ProcessLookupError):
                    process.kill()
                await process.wait()
        return _pick(_models(output.decode(errors="replace")), current)

    home.mkdir(parents=True, exist_ok=True)
    return ChatAgent("opencode", "opencode", launch, forget, sees, billed)


@dataclass(frozen=True, slots=True)
class Installed:
    """An agent of npm that speaks ACP: where root installed it and where it keeps its account."""

    name: str
    label: str
    package: str
    # What it writes when it has an account.
    account: str
    options: dict[str, str]
    meta: dict[str, Any] = field(default_factory=dict)
    env: dict[str, str] = field(default_factory=dict)
    # What deletes a session, when asking for it in ACP only puts it away.
    delete: tuple[str, ...] = ()

    def node(self, folder: Path) -> Path | None:
        """The one that comes with it, or the one of the system."""
        found = shutil.which("node", path=f"{folder}{os.pathsep}{os.environ.get('PATH', '')}")
        return Path(found).resolve() if found else None

    def command(self, folder: Path, home: Path, repo: Path, script: str, *args: str) -> list[str]:
        node = self.node(folder)
        if node is None:
            raise RuntimeError(f"node is required to run {self.name}")
        # Also after somebody deletes it to take the account away.
        home.mkdir(parents=True, exist_ok=True, mode=0o700)
        inside = f"{PACKAGE_IN_JAIL}/node_modules/{script}"
        mounts = {PACKAGE_IN_JAIL: folder}
        return jail(node, [inside, *args], repo=repo, home=home, env=self.env, mounts=mounts)

    def agent(self, folder: Path, home: Path, model: str = "") -> ChatAgent | None:
        """None when it is not installed."""
        script = f"{self.package}/dist/index.js"
        if not (folder / "node_modules" / script).is_file() or self.node(folder) is None:
            return None

        def launch(repo: Path) -> Launch:
            return Launch(self.command(folder, home, repo, script), REPO_IN_JAIL, {})

        async def forget(session_id: str) -> None:
            if not re.fullmatch(r"[0-9a-f-]{36}", session_id) or session_id.startswith("-"):
                raise ValueError("not a session")
            with tempfile.TemporaryDirectory() as nothing:
                if self.delete:
                    argv = self.command(folder, home, Path(nothing), *self.delete, session_id)
                    code, _ = await _finish(argv, _FORGET_TIMEOUT)
                    if code and any(home.rglob(f"*{session_id}*.jsonl*")):
                        raise RuntimeError(f"{self.name} ended with code {code}")
                    return
                process = AcpProcess(
                    launch(Path(nothing)), Path(nothing, "log"), lambda *_: None, _refuse
                )
                try:
                    await process.start()
                    where = {"sessionId": session_id}
                    await process.request("session/delete", where, timeout=_FORGET_TIMEOUT)
                finally:
                    await process.close()

        async def sees(current: str) -> str:
            return current  # All of theirs do.

        options = self.options | ({"model": model} if model else {})
        ready = (home / self.account).is_file
        return ChatAgent(
            self.name, self.label, launch, forget, sees, lambda: True, ready, options, self.meta
        )


async def _refuse(request: dict[str, Any]) -> None:
    return None


_CODEX = "@openai/codex/bin/codex.js"
CODEX = Installed(
    "codex",
    "Codex",
    "@agentclientprotocol/codex-acp",
    ".codex/auth.json",
    # It starts in ``agent``, where it can approve itself.
    {"mode": "read-only", "model": "gpt-6-luna", "reasoning_effort": "low"},
    # Otherwise the adapter trusts the repository, and runs the programs that it configures.
    env={"CODEX_CONFIG": json.dumps({"projects": {REPO_IN_JAIL: {"trust_level": "untrusted"}}})},
    delete=(_CODEX, "delete", "--force"),
)
CLAUDE = Installed(
    "claude",
    "Claude",
    "@agentclientprotocol/claude-agent-acp",
    ".kband-key",
    # It starts in ``auto``, where it decides by itself. Here it asks, and is told no.
    {"mode": "default", "model": "haiku"},
    # Otherwise it runs the hooks that a repository brings.
    {"claudeCode": {"options": {"settingSources": ["user"]}}},
    # With a key that is not valid it would try for minutes without a word.
    {"CLAUDE_CODE_MAX_RETRIES": "2"},
)
INSTALLED = {agent.name: agent for agent in (CODEX, CLAUDE)}


def codex_login(folder: Path, home: Path) -> int:
    """Codex shows an address and a code, and waits for the person to use them."""
    with tempfile.TemporaryDirectory() as nothing:
        login = (_CODEX, "login", "--device-auth")
        argv = CODEX.command(folder, home, Path(nothing), *login)
        return subprocess.run(argv, env={}, stdin=subprocess.DEVNULL, check=False).returncode


def claude_login(home: Path, key: str) -> None:
    """Claude reads the key of the API from a file of its home: never from its arguments."""
    folder = home / ".claude"
    if folder.is_symlink():
        raise OSError(f"{folder} is a link")
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    folder.mkdir(exist_ok=True, mode=0o700)
    helper = {"apiKeyHelper": f"cat {HOME_IN_JAIL}/{CLAUDE.account}"}
    # The agent can write here: what it left in these places is replaced, never followed.
    for path, text in (
        (folder / "settings.json", json.dumps(helper)),
        (home / CLAUDE.account, key),
    ):
        half = path.with_name(f"{path.name}.new")
        half.unlink(missing_ok=True)
        with open(os.open(half, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as file:
            file.write(text)
        os.replace(half, path)


def _models(text: str) -> dict[str, dict[str, Any]]:
    """What ``opencode models --verbose`` says: a line with the name and then its JSON."""
    found, decoder = {}, json.JSONDecoder()
    for name in re.finditer(r"^([\w.-]+/\S+)\n(?=\{)", text, re.MULTILINE):
        with contextlib.suppress(ValueError):
            found[name[1]] = decoder.raw_decode(text, name.end())[0]
    return found


def _pick(models: dict[str, dict[str, Any]], current: str) -> str | None:
    """The current model if it can see. If not, one that can and costs nothing."""

    def part(of: Any, name: str) -> dict[str, Any]:
        value = of.get(name) if isinstance(of, dict) else None
        return value if isinstance(value, dict) else {}

    def sees(name: str) -> bool:
        return bool(part(part(models.get(name), "capabilities"), "input").get("image"))

    def free(name: str) -> bool:
        cost = part(models[name], "cost")
        return cost.get("input") == 0 and cost.get("output") == 0

    # It can carry a variant behind: provider/model/high.
    if sees(current) or sees(current.rpartition("/")[0]):
        return current
    able = [
        name
        for name in models
        if sees(name) and free(name) and part(models[name], "capabilities").get("toolcall")
    ]
    return min(able, key=lambda n: _TRUSTED.index(n) if n in _TRUSTED else 99, default=None)


def find_opencode() -> Path | None:
    found = shutil.which("opencode") or str(Path.home() / ".opencode/bin/opencode")
    binary = Path(found).resolve()
    return binary if binary.is_file() else None


def prepare_opencode(binary: Path, prepared: Path) -> str | None:
    """Install beforehand the package opencode would fetch by itself on first use.

    Inside the agent that takes a full core and over 1 GB for minutes, and starts over whenever it
    is interrupted. Returns a warning when it could not be done; the agent still works without it.

    npm runs outside the jail and obeys the files it finds, so ``prepared`` must never be a place
    the agent can write. It gets a minimal environment: no token of this service.
    """
    prepared.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory() as scratch:
            env = {"PATH": os.environ.get("PATH", os.defpath), "HOME": scratch}
            version = subprocess.run(
                [str(binary), "--version"],
                capture_output=True,
                text=True,
                timeout=30,
                check=True,
                env=env,
                cwd=scratch,
            ).stdout.strip()
            # opencode writes this file when it is missing, and it could not: it does not start.
            (prepared / ".gitignore").write_text("*\n", encoding="utf-8")
            manifest = prepared / "package.json"
            if manifest.is_file() and f'"{version}"' in manifest.read_text(encoding="utf-8"):
                return None
            npm = shutil.which("npm")
            if npm is None:
                return f"npm no está instalado: falta @opencode-ai/plugin@{version} en {prepared}"
            subprocess.run(
                [npm, "--prefix", str(prepared), "install", "--save-exact", "--ignore-scripts"]
                + ["--no-audit", "--no-fund", f"@opencode-ai/plugin@{version}"],
                capture_output=True,
                timeout=300,
                check=True,
                env=env,
                cwd=scratch,
            )
    except (OSError, subprocess.SubprocessError) as exc:
        return f"no se pudo preparar opencode ({type(exc).__name__})"
    return None
