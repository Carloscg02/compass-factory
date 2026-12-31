"""Self-contained stdlib check that runs Ruff on an edited Python file, for any agent."""

from __future__ import annotations

import shlex

PYTHON_INTERPRETER = "/usr/bin/python3"
HOOK_TIMEOUT_SEC = 10

HOOK_SOURCE = r'''import json
import os
import subprocess
import sys
from pathlib import Path

TIMEOUT_SEC = 5
MAX_CONTEXT = 4000
GENERIC_ERROR = "No se pudo ejecutar la comprobacion temprana.\n"


def fail():
    sys.stderr.write(GENERIC_ERROR)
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
        return fail()
    if proc.returncode == 0:
        return 0
    if proc.returncode != 1:
        return fail()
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
