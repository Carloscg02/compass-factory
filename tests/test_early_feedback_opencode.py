"""Ruff feedback for OpenCode (spec 84): the wrapped command and the plugin it loads."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from compass_factory.adapters.docker_runner import DockerAgentRunner
from compass_factory.adapters.opencode_runner import OpenCodeCliRunner
from compass_factory.core.models import DockerRunnerConfig, PostEditCheck, RunRequest

RUFF = str(Path(sys.executable).with_name("ruff").resolve())
NODE = shutil.which("node")

# What OpenCode does with a plugin: load it from its configuration and call it after a tool.
FAKE_OPENCODE = """#!/bin/sh
exec "$NODE" --input-type=module -e '
const { plugin } = JSON.parse(process.env.OPENCODE_CONFIG_CONTENT);
const hooks = await Object.values(await import(plugin.at(-1)))[0]({});
const { tool, args } = JSON.parse(process.env.CALL);
const output = { title: "", output: "Hecho.", metadata: {} };
await hooks["tool.execute.after"]({ tool, args, sessionID: "s", callID: "c" }, output);
console.log(JSON.stringify({ plugin, output: output.output, argv: process.argv.slice(1) }));
' -- "$@"
"""


def request(root: Path, binary: str = RUFF, **options) -> RunRequest:
    check = PostEditCheck(check="ruff", binary=binary)
    return RunRequest(workspace_dir=root, prompt="go", post_edit_check=check, **options)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    root = tmp_path / "a project"
    root.mkdir()
    return root


@pytest.fixture
def after(tmp_path: Path, root: Path):
    """Run a turn that uses one tool, and tell what the model would read."""
    if NODE is None:
        pytest.skip("needs node")
    fake = tmp_path / "opencode"
    fake.write_text(FAKE_OPENCODE)
    fake.chmod(0o755)

    def run(tool: str, path: Path, binary: str = RUFF, **env: str):
        call = json.dumps({"tool": tool, "args": {"filePath": str(path)}})
        done = subprocess.run(
            OpenCodeCliRunner(binary=str(fake)).build_command(request(root, binary)),
            env={**os.environ, "NODE": NODE, "CALL": call, "TMPDIR": str(tmp_path), **env},
            capture_output=True, text=True, timeout=30,
        )
        assert done.returncode == 0, done.stderr
        return json.loads(done.stdout), done.stderr

    return run


def test_without_the_check_or_to_read_the_command_is_the_same(root):
    runner = OpenCodeCliRunner()
    plain = ["opencode", "run", "--format", "json", "--dir", str(root)]
    assert runner.build_command(RunRequest(workspace_dir=root, prompt="go")) == [
        *plain, "--auto", "go",
    ]
    assert runner.build_command(request(root, read_only=True)) == [*plain, "go"]


def test_in_docker_it_looks_at_the_folder_of_the_container_without_mounts_or_variables(root):
    runner = DockerAgentRunner(OpenCodeCliRunner(), DockerRunnerConfig(enabled=True, image="i"))
    plain = runner.build_docker_command(RunRequest(workspace_dir=root, prompt="go"), "c")
    cmd = runner.build_docker_command(request(root, "/opt/ruff"), "c")
    image = plain.index("i")
    assert cmd[: image + 1] == plain[: image + 1]
    assert cmd[-len(plain[image + 1 :]) :] == plain[image + 1 :]
    plugin = cmd[image + 5]
    assert '"/workspace", "/opt/ruff"' in plugin and str(root) not in plugin


@pytest.mark.parametrize("tool", ["write", "edit"])
def test_a_defect_is_told_after_the_edit_and_silence_follows_the_fix(after, root, tool):
    file = root / "mod.py"
    file.write_text("print(missing)\n")
    said, _ = after(tool, file)
    assert said["output"].startswith("Hecho.\n\nCorrige solo") and "F821" in said["output"]
    assert said["argv"][:1] == ["run"] and said["argv"][-1] == "go"
    assert file.read_text() == "print(missing)\n"

    file.write_text("print(42)\n")
    assert after(tool, file)[0]["output"] == "Hecho."


def test_other_tools_and_files_are_left_alone(after, root, tmp_path):
    for name in ("mod.py", "notes.md"):
        (root / name).write_text("print(missing)\n")
    outside = tmp_path / "outside.py"
    outside.write_text("print(missing)\n")
    for tool, path in (("read", root / "mod.py"), ("write", root / "notes.md"), ("write", outside)):
        said, errors = after(tool, path)
        assert (said["output"], errors) == ("Hecho.", "")


def test_a_check_that_cannot_run_does_not_break_the_turn(after, root):
    file = root / "mod.py"
    file.write_text("print(missing)\n")
    said, errors = after("write", file, binary="/nowhere/ruff")
    assert said["output"] == "Hecho."
    assert "comprobacion temprana" in errors and "nowhere" not in errors


def test_the_plugin_lives_out_of_the_project_and_keeps_the_others(after, root):
    file = root / "mod.py"
    file.write_text("print(42)\n")
    said, _ = after("write", file, OPENCODE_CONFIG_CONTENT='{"plugin": ["other"]}')
    assert said["plugin"][0] == "other" and str(root) not in said["plugin"][1]
    assert list(root.iterdir()) == [file]


def test_without_opencode_it_says_so_with_the_usual_code(root):
    cmd = OpenCodeCliRunner(binary="/nowhere/opencode").build_command(request(root))
    done = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
    assert done.returncode == 127 and "/nowhere/opencode" in done.stderr
