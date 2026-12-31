"""Self-contained stdlib check that runs Ruff on an edited Python file, for any agent."""

from __future__ import annotations

import shlex
from collections.abc import Sequence

PYTHON_INTERPRETER = "/usr/bin/python3"
HOOK_TIMEOUT_SEC = 10

# Tells the check where to leave its events, and becomes the agent. Only its error output is sure
# to reach Factory while it runs. The plugin, if any, is a file out of the project: OpenCode loads
# them from its configuration. Whatever fails here, the agent starts all the same.
_LAUNCHER = """import json, os, signal, sys, tempfile
plugin, *cmd = sys.argv[1:]
try:
    os.environ["KBAND_CHECKS"] = f"/proc/{os.getpid()}/fd/2"
    if plugin:
        path = os.path.join(tempfile.mkdtemp(prefix="kband-opencode-"), "ruff.mjs")
        with open(path, "w", encoding="utf-8") as file:
            file.write(plugin)
        config = json.loads(os.environ.get("OPENCODE_CONFIG_CONTENT") or "{}")
        config["plugin"] = [*config.get("plugin", []), "file://" + path]
        os.environ["OPENCODE_CONFIG_CONTENT"] = json.dumps(config)
except Exception:
    sys.stderr.write("No se pudo preparar la comprobacion temprana.\\n")
    sys.stderr.flush()
for name in ("SIGPIPE", "SIGXFSZ"):  # Python ignores them, and the agent would inherit it.
    signal.signal(getattr(signal, name), signal.SIG_DFL)
try:
    os.execvp(cmd[0], cmd)
except OSError as error:
    sys.stderr.write(f"{cmd[0]}: {error.strerror}\\n")
    sys.exit(127)
"""

HOOK_SOURCE = r'''import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

TIMEOUT_SEC = 5
MAX_CONTEXT = 4000
GENERIC_ERROR = "No se pudo ejecutar la comprobacion temprana.\n"


FINDING = re.compile(r"^.+?:(\d+):\d+: ([\w-]+):? (?:\[\*\] )?(.*)$")
# A pipe takes up to 4096 bytes at once, without mixing them with what others write.
MAX_EVENT = 3800


def emit(status, file=None, output=""):
    # Only for the record: never waits, never fails.
    try:
        sink = os.environ.get("KBAND_CHECKS")
        if not sink:
            return
        found = [m for m in map(FINDING.match, output.splitlines()) if m]
        # With a syntax error Ruff does not look for the rest.
        broken = any(m[2] in {"invalid-syntax", "SyntaxError", "E999"} for m in found)
        event = {
            "v": 1, "check": "ruff", "at": round(time.time(), 1), "file": file, "status": status,
            "total": len(found),
            "complete": status == "clean" or bool(found) and not broken,
            "findings": [
                {"rule": m[2], "line": int(m[1]), "message": m[3][:200]} for m in found
            ],
        }
        line = json.dumps(event)
        while len(line) > MAX_EVENT and event["findings"]:
            event["findings"].pop()
            event["complete"] = False
            line = json.dumps(event)
        if len(line) > MAX_EVENT:
            return
        fd = os.open(sink, os.O_WRONLY | os.O_APPEND | os.O_NONBLOCK)
        try:
            os.write(fd, ("KBAND_CHECK " + line + "\n").encode())
        finally:
            os.close(fd)
    except Exception:
        pass


def fail(file=None):
    sys.stderr.write(GENERIC_ERROR)
    emit("failed", file)
    return 1


def main():
    if len(sys.argv) < 3:
        return fail()
    try:
        root = Path(sys.argv[1]).resolve()
    except Exception:
        return fail()
    binary = sys.argv[2]
    if not os.path.isabs(binary):
        return fail()
    try:
        binary_path = Path(binary).resolve()
        if binary_path.is_relative_to(root):
            return fail()
    except Exception:
        return fail()
    try:
        payload = json.load(sys.stdin)
    except Exception:
        return 0
    if not isinstance(payload, dict):
        return 0
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return 0
    raw_path = tool_input.get("file_path")
    if not isinstance(raw_path, str) or not raw_path:
        return 0
    try:
        candidate = Path(raw_path)
        if not candidate.is_absolute():
            candidate = root / candidate
        target = candidate.resolve()
    except (OSError, RuntimeError):
        return fail()
    if not target.is_relative_to(root):
        return 0
    if target.suffix not in (".py", ".pyi"):
        return 0
    try:
        if not target.is_file():
            return 0
    except OSError:
        return fail()
    file = target.relative_to(root).as_posix()
    cmd = [
        str(binary_path),
        "check",
        "--no-fix",
        "--no-fix-only",
        "--no-cache",
        "--force-exclude",
        "--extend-ignore",
        "F401",
        "--output-format",
        "concise",
        "--",
        str(target),
    ]
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(root),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=TIMEOUT_SEC,
            text=True,
            errors="replace",
            check=False,
        )
    except Exception:
        return fail(file)
    if proc.returncode == 0:
        emit("clean", file)
        return 0
    if proc.returncode != 1:
        return fail(file)
    output = (proc.stdout or "").strip()
    if not output:
        output = "Ruff detecto defectos."
    message = "Corrige solo los defectos introducidos por esta edicion.\n" + output
    result = {
        "hookSpecificOutput": {
            "hookEventName": "PostToolUse",
            "additionalContext": message[:MAX_CONTEXT],
        }
    }
    sys.stdout.write(json.dumps(result, ensure_ascii=False))
    emit("findings", file, output)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        sys.stderr.write(GENERIC_ERROR)
        sys.exit(1)
'''


def build_hook_command(root: str, binary: str) -> str:
    """Return a shell-quoted command invoking the isolated stdlib hook."""
    return shlex.join([PYTHON_INTERPRETER, "-I", "-c", HOOK_SOURCE, str(root), str(binary)])


def with_events(cmd: Sequence[str], plugin: str = "") -> list[str]:
    """Wrap the command of an agent so that its checks leave a record."""
    return [PYTHON_INTERPRETER, "-I", "-c", _LAUNCHER, plugin, *cmd]
