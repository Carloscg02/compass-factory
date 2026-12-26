"""How each chat agent is launched. The jail, not the agent's own rules, enforces read-only."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from compass_factory.adapters import chat_account, chat_home, chat_net
from compass_factory.core.chat import ChatAgent, Launch
from compass_factory.ports.chat import AgentError

REPO_IN_JAIL = "/repo"
HOME_IN_JAIL = "/home/agent"
CONFIG_IN_JAIL = "/run/config"
TOOLS_IN_JAIL = "/run/tools"
# What helps to run the tests of a project, if this server has it.
_TOOLS = ("uv", "node")
FORGET_TIMEOUT = 60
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
    "webfetch": "allow",
    "websearch": "allow",
}


def _system() -> list[str]:
    """The start of any jail: the system to look at, and nothing else of this machine."""
    bwrap = shutil.which("bwrap")
    if bwrap is None:
        raise RuntimeError("bwrap is required to run a chat agent")
    argv = [bwrap, "--unshare-all", "--die-with-parent", "--clearenv"]
    for path in _SYSTEM_PATHS:
        if os.path.islink(path):
            argv += ["--symlink", os.readlink(path), path]
        elif os.path.exists(path):
            argv += ["--ro-bind", path, path]
    return [*argv, "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp"]


def sealed(
    command: list[str], sees: dict[str, Path], writes: dict[str, Path], empty: list[str]
) -> list[str]:
    """Run something of the system without any network, for what an agent may have prepared.

    ``empty`` are paths, of the inside, whose content is not to be seen.
    """
    argv = _system()
    for option, places in (("--ro-bind", sees), ("--bind", writes)):
        for inside, outside in places.items():
            argv += [option, str(outside), inside]
    for path in empty:
        outside = next(sees[p] / path[len(p) + 1 :] for p in sees if path.startswith(f"{p}/"))
        folder = outside.is_dir() and not outside.is_symlink()
        argv += ["--tmpfs", path] if folder else ["--ro-bind", "/dev/null", path]
    for name, value in {"PATH": "/usr/bin:/bin", "HOME": "/tmp", "LANG": "C.UTF-8"}.items():
        argv += ["--setenv", name, value]
    return [*argv, "--", *command]


def jail(
    binary: Path,
    args: list[str],
    *,
    repo: Path,
    home: Path,
    env: dict[str, str] | None = None,
    mounts: dict[str, Path] | None = None,
    hide: tuple[str, ...] = (),
    write: bool = False,
) -> list[str]:
    """Run `binary` seeing only the system, a repository and its own private home.

    The repository is read-only unless ``write`` says that it is a copy to work in.

    ``mounts`` are more folders to see, read-only too, by the path they have inside. ``hide`` are
    folders of the repository that look empty. No secret goes in ``env``: everybody in the server
    can read the arguments of a process.
    """
    # Its only network is the door of ``chat_net``: a command must not reach what this server has.
    argv = [sys.executable, "-I", chat_net.__file__, *_system()]
    # Some systems (systemd-resolved, WSL) keep the real resolv.conf outside /etc.
    resolv = os.path.realpath("/etc/resolv.conf")
    if not resolv.startswith("/etc/") and os.path.exists(resolv):
        argv += ["--ro-bind", resolv, resolv]
    argv += ["--bind", str(home), HOME_IN_JAIL]
    argv += ["--bind" if write else "--ro-bind", str(repo), REPO_IN_JAIL]
    argv += ["--ro-bind", str(binary), "/run/agent", "--chdir", REPO_IN_JAIL]
    for inside, outside in (mounts or {}).items():
        argv += ["--ro-bind", str(outside), inside]
    for name in hide:
        if (repo / name).is_symlink():
            # It may lead to a folder that is only there inside, and nothing can go on top of it.
            raise AgentError(f"El repositorio trae «{name}» como enlace. Prueba con otro agente.")
        if (repo / name).is_dir():
            argv += ["--tmpfs", f"{REPO_IN_JAIL}/{name}", "--remount-ro", f"{REPO_IN_JAIL}/{name}"]
    path = "/usr/local/bin:/usr/bin:/bin"
    if write:
        path = f"{HOME_IN_JAIL}/.local/bin:{path}"
        for tool in filter(None, map(shutil.which, _TOOLS)):
            inside = f"{TOOLS_IN_JAIL}/{Path(tool).name}"
            argv += ["--ro-bind", os.path.realpath(tool), inside]
            path += f":{TOOLS_IN_JAIL}" if TOOLS_IN_JAIL not in path else ""
    usual = {"HOME": HOME_IN_JAIL, "PATH": path, "LANG": "C.UTF-8"}
    if write:
        usual["PYTHONDONTWRITEBYTECODE"] = "1"  # It would be one more change to accept.
    for key, value in (usual | chat_net.proxy_env() | (env or {})).items():
        argv += ["--setenv", key, value]
    return [*argv, "--", "/run/agent", *args]


async def finish(argv: list[str], timeout: float) -> tuple[int | None, bytes]:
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
    account = ".local/share/opencode/auth.json"
    settings = [
        f"{folder}{name}.json{end}"
        for folder in ("", ".config/opencode/", ".opencode/")
        for name in ("opencode", "config")
        for end in ("", "c")
    ]

    def billed() -> bool:
        """Whether it has an account, or a provider that somebody configured by hand."""
        if len((chat_home.read(home, account) or ("",))[0]) > 2:
            return True
        return any(
            '"provider"' in (chat_home.read(folder, name) or ("",))[0]
            for name in settings
            for folder in ([home] if "/" in name else [prepared])
        )

    def command(args: list[str], repo: Path, home: Path = home, write: bool = False) -> list[str]:
        # In a copy of its own it asks nobody: nobody is looking.
        policy = {"*": "allow", "question": "deny"} if write else _READ_ONLY_POLICY
        config = {"permission": policy, "share": "disabled", "autoupdate": False}
        if not billed():
            # Its own provider, which without a key only offers the free models.
            config["enabled_providers"] = ["opencode"]
        env = {
            # The repository is what is being asked about, not a source of plugins or permissions.
            "OPENCODE_DISABLE_PROJECT_CONFIG": "1",
            "OPENCODE_CONFIG_CONTENT": json.dumps(config),
            # Its search of the web, that otherwise only its own models have. It needs no key.
            "OPENCODE_ENABLE_EXA": "1",
            # It opens a server for itself, with its account and all it has talked about: without
            # this it could read it as one more page. It is another one each time.
            "OPENCODE_SERVER_PASSWORD": secrets.token_urlsafe(24),
        }
        # This server runs npm on this folder: the agent must not write in it.
        mounts = {}
        if (prepared / "package.json").is_file():
            mounts[f"{CONFIG_IN_JAIL}/opencode"] = prepared
            env["XDG_CONFIG_HOME"] = CONFIG_IN_JAIL
        return jail(binary, args, repo=repo, home=home, env=env, mounts=mounts, write=write)

    def settle(own: Path) -> None:
        """What the person configured, in another home."""
        for name in settings:
            said = chat_home.read(home, name) if "/" in name else None
            if said:
                chat_home.write(own, name, said[0])

    def launch(repo: Path, own: Path | None = None) -> Launch:
        if own:  # Nobody else writes there, so what the person took away goes too.
            for name in settings:
                chat_home.remove(own, name)
            settle(own)
        return Launch(command(["acp"], repo, own or home), REPO_IN_JAIL, {})

    def share(own: Path, back: bool = True) -> None:
        chat_account.share(home, own, account, back)

    def works(copy: Path, own: Path) -> Launch:
        settle(own)
        return Launch(command(["acp"], copy, own, write=True), REPO_IN_JAIL, {})

    async def forget(session_id: str, own: Path | None = None) -> None:
        if session_id.startswith("-"):
            raise ValueError("not a session but an option")
        with tempfile.TemporaryDirectory() as nothing:
            argv = command(["session", "delete", session_id], Path(nothing), own or home)
            code, output = await finish(argv, FORGET_TIMEOUT)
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
    return ChatAgent("opencode", "opencode", launch, forget, sees, billed, works=works, share=share)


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
