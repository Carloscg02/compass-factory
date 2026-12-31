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


def build_plugin(root: str, binary: str) -> str:
    """Return the source of the plugin that checks the files edited under root."""
    check = {
        "python": PYTHON_INTERPRETER,
        "args": ["-I", "-c", HOOK_SOURCE, root, binary],
        "timeout": HOOK_TIMEOUT_SEC * 1000,
    }
    return _PLUGIN.replace("__CHECK__", json.dumps(check))
