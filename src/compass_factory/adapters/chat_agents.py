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
from pathlib import Path
from typing import Any

from compass_factory.core.chat import ChatAgent, Launch

REPO_IN_JAIL = "/repo"
HOME_IN_JAIL = "/home/agent"
CONFIG_IN_JAIL = "/run/config"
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
    binary: Path, args: list[str], *, repo: Path, home: Path, prepared: Path | None = None
) -> list[str]:
    """Run `binary` seeing only the system, a read-only repo and its own private home.

    ``prepared`` is opencode's configuration directory, read-only too: this server runs npm on it.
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
    env = {
        "HOME": HOME_IN_JAIL,
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "LANG": "C.UTF-8",
        # The repository is what is being asked about, not a source of plugins or permissions.
        "OPENCODE_DISABLE_PROJECT_CONFIG": "1",
        "OPENCODE_CONFIG_CONTENT": json.dumps(
            {"permission": _READ_ONLY_POLICY, "share": "disabled", "autoupdate": False}
        ),
    }
    if prepared is not None:
        argv += ["--ro-bind", str(prepared), f"{CONFIG_IN_JAIL}/opencode"]
        env["XDG_CONFIG_HOME"] = CONFIG_IN_JAIL
    for key, value in env.items():
        argv += ["--setenv", key, value]
    return [*argv, "/run/agent", *args]


def opencode_agent(binary: Path, home: Path, prepared: Path) -> ChatAgent:
    def command(args: list[str], repo: Path) -> list[str]:
        ready = prepared if (prepared / "package.json").is_file() else None
        return jail(binary, args, repo=repo, home=home, prepared=ready)

    def launch(repo: Path) -> Launch:
        return Launch(command(["acp"], repo), REPO_IN_JAIL, {})

    async def forget(session_id: str) -> None:
        if session_id.startswith("-"):
            raise ValueError("not a session but an option")
        with tempfile.TemporaryDirectory() as nothing:
            process = await asyncio.create_subprocess_exec(
                *command(["session", "delete", session_id], Path(nothing)),
                env={},
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
            )
            try:
                _, output = await asyncio.wait_for(process.communicate(), _FORGET_TIMEOUT)
            finally:
                with contextlib.suppress(ProcessLookupError):
                    process.kill()
                await process.wait()
        if process.returncode and b"Session not found" not in output:
            raise RuntimeError(f"opencode ended with code {process.returncode}")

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
    return ChatAgent("opencode", "opencode", launch, forget, sees)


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
