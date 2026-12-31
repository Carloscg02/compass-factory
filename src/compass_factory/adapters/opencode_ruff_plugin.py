"""Give OpenCode the same Ruff check as Claude, through a plugin loaded only for one turn."""

from __future__ import annotations

import json

from compass_factory.adapters.ruff_hook import HOOK_SOURCE, HOOK_TIMEOUT_SEC, PYTHON_INTERPRETER

_PLUGIN = """import { spawnSync } from "node:child_process";

const { python, args, timeout } = __CHECK__;

export const RuffFeedback = async () => ({
  "tool.execute.after": async (input, output) => {
    const file_path = input?.args?.filePath;
    if (!["edit", "write"].includes(input?.tool) || typeof file_path !== "string") return;
    if (typeof output?.output !== "string") return;
    try {
      const run = spawnSync(python, args, {
        input: JSON.stringify({ tool_input: { file_path } }), encoding: "utf8", timeout,
      });
      if (run.status !== 0) throw new Error();
      if (!run.stdout) return;
      output.output += "\\n\\n" + JSON.parse(run.stdout).hookSpecificOutput.additionalContext;
    } catch {
      console.error("No se pudo ejecutar la comprobacion temprana.");
    }
  },
});
"""

# OpenCode only loads plugins from files. This writes it where the turn runs, out of the project,
# and becomes OpenCode: no mounts, no changes in the account nor in the repository.
_LAUNCHER = """import json, os, sys, tempfile
plugin, *cmd = sys.argv[1:]
path = os.path.join(tempfile.mkdtemp(prefix="kband-opencode-"), "ruff.mjs")
with open(path, "w", encoding="utf-8") as file:
    file.write(plugin)
config = json.loads(os.environ.get("OPENCODE_CONFIG_CONTENT") or "{}")
config["plugin"] = [*config.get("plugin", []), "file://" + path]
os.environ["OPENCODE_CONFIG_CONTENT"] = json.dumps(config)
try:
    os.execvp(cmd[0], cmd)
except OSError as error:
    sys.stderr.write(f"{cmd[0]}: {error.strerror}\\n")
    sys.exit(127)
"""


def build_plugin(root: str, binary: str) -> str:
    """Return the source of the plugin that checks the files edited under root."""
    check = {
        "python": PYTHON_INTERPRETER,
        "args": ["-I", "-c", HOOK_SOURCE, root, binary],
        "timeout": HOOK_TIMEOUT_SEC * 1000,
    }
    return _PLUGIN.replace("__CHECK__", json.dumps(check))


def with_ruff_feedback(cmd: list[str], root: str, binary: str) -> list[str]:
    """Wrap an OpenCode command so that its edits are answered with what Ruff says."""
    return [PYTHON_INTERPRETER, "-I", "-c", _LAUNCHER, build_plugin(root, binary), *cmd]
