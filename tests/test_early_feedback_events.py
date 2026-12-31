"""The record of the checks made while an agent edits (spec 84): from the hook to the thread."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from compass_factory.adapters.claude_runner import ClaudeCliRunner
from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.opencode_runner import OpenCodeCliRunner
from compass_factory.adapters.ruff_hook import build_hook_command
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.core.delivery_usage import summarize_usage
from compass_factory.core.early_feedback import RUNNER, summarize_checks
from compass_factory.core.models import (
    FactoryConfig,
    PipelineStageConfig,
    PostEditCheck,
    RoleRoutingConfig,
    RunRequest,
    RunResult,
    RunStatus,
    StageKind,
    TaskStatus,
    VerificationCommands,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.core.registry import RunnerRegistry
from compass_factory.core.retry import stage_attempt_counts

RUFF = str(Path(sys.executable).with_name("ruff").resolve())
CHECK = PostEditCheck(check="ruff", binary=RUFF)
NODE = shutil.which("node")

# Agents that write the texts of $TEXTS one after another, and call what each provider calls.
CLAUDE = f"""#!{sys.executable}
import json, os, subprocess, sys, time
settings = json.loads(sys.argv[sys.argv.index("--settings") + 1])
hook = settings["hooks"]["PostToolUse"][0]["hooks"][0]["command"]
for text in json.loads(os.environ["TEXTS"]):
    open("mod.py", "w").write(text)
    call = json.dumps({{"tool_input": {{"file_path": os.path.abspath("mod.py")}}}})
    subprocess.run(["sh", "-c", hook], input=call, text=True, capture_output=True)
print(json.dumps({{"type": "result", "result": "Listo."}}), flush=True)
time.sleep(float(os.environ.get("THEN_WAIT", "0")))
"""
OPENCODE = """#!/bin/sh
exec "$NODE" --input-type=module -e '
import { writeFileSync } from "node:fs";
const { plugin } = JSON.parse(process.env.OPENCODE_CONFIG_CONTENT);
const hooks = await (await import(plugin.at(-1))).RuffFeedback({});
for (const text of JSON.parse(process.env.TEXTS)) {
  writeFileSync("mod.py", text);
  const args = { filePath: process.cwd() + "/mod.py" };
  await hooks["tool.execute.after"]({ tool: "write", args }, { output: "Hecho." });
}
console.log(JSON.stringify({ type: "text", part: { text: "Listo." } }));
'
"""


def event(file="a.py", *found, status=None, complete=True, at=1.0) -> str:
    findings = [{"rule": rule, "line": line, "message": text} for rule, line, text in found]
    status = status or ("findings" if findings else "clean")
    return json.dumps(
        {"v": 1, "check": "ruff", "at": at, "file": file, "status": status,
         "total": len(findings), "complete": complete, "findings": findings}
    )


def defects(*lines: str) -> list[tuple]:
    detail = json.loads(summarize_checks(lines)[1])
    return [(d["rule"], d["state"], d["first_check"], d["gone_check"]) for d in detail["defects"]]


MISSING = ("F821", 1, "Undefined name `x`")


# -- from the agent to the result of its turn -----------------------------------------------------


@pytest.fixture(params=["claude", "opencode"])
def turn(request, tmp_path, monkeypatch):
    if request.param == "opencode" and NODE is None:
        pytest.skip("needs node")
    agent = tmp_path / request.param
    agent.write_text(CLAUDE if request.param == "claude" else OPENCODE)
    agent.chmod(0o755)
    root = tmp_path / "project"
    root.mkdir()
    runner = (ClaudeCliRunner if request.param == "claude" else OpenCodeCliRunner)(str(agent))
    monkeypatch.setenv("NODE", NODE or "")
    monkeypatch.setenv("TMPDIR", str(tmp_path))

    def run(*texts: str, binary: str = RUFF, timeout: int = 30) -> RunResult:
        monkeypatch.setenv("TEXTS", json.dumps(texts))
        check = PostEditCheck(check="ruff", binary=binary)
        return runner.run(
            RunRequest(workspace_dir=root, prompt="go", timeout_sec=timeout, post_edit_check=check)
        )

    return run


def test_every_provider_leaves_the_same_events_out_of_its_output(turn):
    result = turn("print(missing)\n", "print(42)\n")
    assert (result.status, result.output) == (RunStatus.SUCCESS, "Listo.")
    assert "KBAND_CHECK" not in result.raw_stderr + result.raw_stdout
    first, second = (json.loads(line) for line in result.check_events)
    assert first["file"] == "mod.py" and first["status"] == "findings"
    assert first["findings"] == [
        {"rule": "F821", "line": 1, "message": "Undefined name `missing`"}
    ]
    assert second["status"] == "clean" and second["findings"] == []
    assert defects(*result.check_events) == [("F821", "desaparecido", 1, 2)]


def test_a_defect_that_reads_like_an_exhausted_quota_does_not_stop_the_turn(turn):
    result = turn(*[f"print({n}, rate_limit, RESOURCE_EXHAUSTED)\n" for n in range(6)])
    assert result.status == RunStatus.SUCCESS and len(result.check_events) == 6


def test_a_check_that_cannot_run_is_recorded_as_such(turn):
    result = turn("print(missing)\n", binary="/nowhere/ruff")
    assert result.status == RunStatus.SUCCESS
    assert [json.loads(line)["status"] for line in result.check_events] == ["failed"]


def test_a_syntax_error_does_not_make_the_other_defects_disappear(turn):
    result = turn("print(missing)\n", "print(missing)\ndef f(:\n")
    states = {rule: state for rule, state, *_ in defects(*result.check_events)}
    assert states["F821"] == "pendiente_de_confirmar"


@pytest.mark.parametrize("check", [None, CHECK])
def test_an_error_of_the_provider_that_quotes_the_mark_is_still_read_whole(tmp_path, check):
    error = 'AI_APICallError {"body":"grep KBAND_CHECK {src}","message":"429 rate limit exceeded"}'
    agent = tmp_path / "claude"
    agent.write_text(f"#!/bin/sh\necho '{error}' >&2\nexit 1\n")
    agent.chmod(0o755)
    result = ClaudeCliRunner(str(agent)).run(
        RunRequest(workspace_dir=tmp_path, prompt="go", timeout_sec=20, post_edit_check=check)
    )
    assert result.status == RunStatus.COOLDOWN and error in result.raw_stderr


def test_without_the_check_nothing_is_set_apart(tmp_path):
    agent = tmp_path / "claude"
    agent.write_text(f"#!/bin/sh\necho 'KBAND_CHECK {event()}' >&2\n")
    agent.chmod(0o755)
    result = ClaudeCliRunner(str(agent)).run(
        RunRequest(workspace_dir=tmp_path, prompt="go", timeout_sec=20)
    )
    assert "KBAND_CHECK" in result.raw_stderr and result.check_events == ()


def test_the_agent_keeps_the_usual_signals(tmp_path):
    agent = tmp_path / "claude"
    agent.write_text('#!/bin/bash\nyes | head -1 >/dev/null\necho "${PIPESTATUS[0]}"\n')
    agent.chmod(0o755)
    request = RunRequest(workspace_dir=tmp_path, prompt="go", post_edit_check=CHECK)
    done = subprocess.run(
        ClaudeCliRunner(str(agent)).build_command(request),
        capture_output=True, text=True, timeout=20,
    )
    assert done.stdout == "141\n"


def test_a_very_long_list_is_cut_and_says_so(turn):
    text = "".join(f"print(missing_name_number_{n})\n" for n in range(200))
    [line] = turn(text).check_events
    cut = json.loads(line)
    assert cut["total"] == 200 and cut["complete"] is False
    assert 0 < len(cut["findings"]) < 200 and len(line) < 4096


def test_what_was_recorded_survives_a_turn_that_runs_out_of_time(tmp_path, monkeypatch):
    agent = tmp_path / "claude"
    agent.write_text(CLAUDE)
    agent.chmod(0o755)
    monkeypatch.setenv("TEXTS", '["print(missing)\\n"]')
    monkeypatch.setenv("THEN_WAIT", "60")
    result = ClaudeCliRunner(str(agent)).run(
        RunRequest(workspace_dir=tmp_path, prompt="go", timeout_sec=4, post_edit_check=CHECK)
    )
    assert result.status == RunStatus.TIMEOUT and len(result.check_events) == 1


# -- nothing of the record can disturb the check --------------------------------------------------


def hook(root: Path, sink: str | None) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k != "KBAND_CHECKS"}
    return subprocess.run(
        shlex.split(build_hook_command(str(root), RUFF)),
        env=env | ({"KBAND_CHECKS": sink} if sink else {}),
        input=json.dumps({"tool_input": {"file_path": "mod.py"}}),
        capture_output=True, text=True, timeout=20,
    )


def test_without_a_place_for_the_event_the_warning_is_the_same(tmp_path):
    (tmp_path / "mod.py").write_text("print(missing)\n")
    plain = hook(tmp_path, None)
    assert plain.returncode == 0 and "F821" in plain.stdout
    for sink in ("/nowhere/at/all", str(tmp_path), "/dev/full"):
        broken = hook(tmp_path, sink)
        assert (broken.returncode, broken.stdout, broken.stderr) == (0, plain.stdout, "")


def test_a_reader_that_does_not_read_does_not_hold_the_check(tmp_path):
    (tmp_path / "mod.py").write_text("print(missing)\n")
    reader, writer = os.pipe()
    try:
        os.set_blocking(writer, False)
        with pytest.raises(BlockingIOError):
            while True:
                os.write(writer, b"x" * 4096)
        started = time.monotonic()
        done = hook(tmp_path, f"/proc/{os.getpid()}/fd/{writer}")
        assert done.returncode == 0 and "F821" in done.stdout
        assert time.monotonic() - started < 5
    finally:
        os.close(reader)
        os.close(writer)


@pytest.mark.parametrize("config", ["{broken", '{"plugin": null}', "[]"])
def test_if_the_check_cannot_be_prepared_the_agent_works_without_it(tmp_path, config):
    agent = tmp_path / "opencode"
    agent.write_text('#!/bin/sh\necho "agent: $OPENCODE_CONFIG_CONTENT"\n')
    agent.chmod(0o755)
    request = RunRequest(workspace_dir=tmp_path, prompt="go", post_edit_check=CHECK)
    done = subprocess.run(
        OpenCodeCliRunner(str(agent)).build_command(request),
        env={**os.environ, "OPENCODE_CONFIG_CONTENT": config, "TMPDIR": str(tmp_path)},
        capture_output=True, text=True, timeout=20,
    )
    assert (done.returncode, done.stdout) == (0, f"agent: {config}\n")
    assert "comprobacion temprana" in done.stderr


# -- what is told ---------------------------------------------------------------------------------


def test_a_defect_counts_once_however_many_checks_repeat_it():
    moved = ("F821", 9, "Undefined name `x`")
    assert defects(event("a.py", MISSING), event("a.py", moved), event("a.py", moved)) == [
        ("F821", "pendiente_de_confirmar", 1, None)
    ]
    longer = [event("a.py", ("E501", 1, f"Line too long ({n} > 100)")) for n in (103, 140)]
    assert defects(*longer) == [("E501", "pendiente_de_confirmar", 1, None)]
    assert len(defects(event("a.py", MISSING), event("b.py", MISSING))) == 2


def test_only_a_later_whole_check_of_the_same_file_says_that_it_is_gone():
    seen = event("a.py", MISSING)
    pending = [("F821", "pendiente_de_confirmar", 1, None)]
    assert defects(seen, event("b.py")) == pending
    assert defects(seen, event("a.py", status="failed")) == pending
    assert defects(seen, event("a.py", complete=False, status="findings")) == pending
    assert defects(seen, event("a.py")) == [("F821", "desaparecido", 1, 2)]
    assert defects(seen, event("a.py"), seen) == pending


def test_the_sentence_and_the_detail():
    other = ("B006", 3, "Mutable default")
    lines = [event("a.py", MISSING, other), event("a.py", other), event("b.py"),
             event(None, status="failed"), "not json", '{"v": 9}', event(at="soon")]
    text, detail = summarize_checks(lines)
    assert text == (
        "Avisos durante la edición: 3 comprobaciones en 2 archivos. 2 defectos distintos: "
        "1 desaparecido en una comprobación posterior y 1 por confirmar. "
        "1 comprobación no pudo ejecutarse."
    )
    assert [check["found"] for check in json.loads(detail)["checks"]] == [
        ["F821:1", "B006:3"], ["B006:3"], [], [],
    ]
    assert summarize_checks([event()])[0] == (
        "Avisos durante la edición: 1 comprobación en 1 archivo. Sin defectos."
    )
    unread = summarize_checks([event(status="findings", complete=False)])[0]
    assert "no se pudieron leer" in unread and "Sin defectos" not in unread
    text, detail = summarize_checks([])
    assert "sin comprobaciones registradas" in text and detail is None


# -- in the thread, and out of every decision -----------------------------------------------------


class _Agent:
    """Its first build fails Verify, so that there is a decision to change."""

    name = "fake"

    def __init__(self, events: tuple) -> None:
        self.events, self.builds = events, 0

    def run(self, request: RunRequest) -> RunResult:
        build = request.post_edit_check is not None
        if build:
            self.builds += 1
            (request.workspace_dir / "done").write_text(str(self.builds))
        return RunResult(
            status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED",
            input_tokens=5, output_tokens=2, check_events=self.events if build else (),
        )


class _Store(SqliteTaskStore):
    broken = False

    def record_step_run(self, task_id, step_input):
        if self.broken and step_input.runner == RUNNER:
            raise OSError("disk full")
        return super().record_step_run(task_id, step_input)


def _order(tmp_path: Path, events: tuple, *, broken=False):
    from compass_factory.adapters.subprocess_checker import SubprocessChecker

    repo = tmp_path / "repo"
    repo.mkdir(parents=True)
    git = ["git", "-c", "user.name=T", "-c", "user.email=t@example.com"]
    subprocess.run([*git, "init", "-q", "-b", "main"], cwd=repo, check=True)
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "x"], cwd=repo, check=True)
    config = FactoryConfig(
        db_path=tmp_path / "factory.db",
        worktree_base_dir=tmp_path / "worktrees",
        brain_path=None,
        commands=VerificationCommands(
            test_cmd='test "$(cat done)" = 2', lint_cmd="N/A", e2e_cmd="N/A"
        ),
        roles={role: RoleRoutingConfig("fake", "m") for role in ("worker", "reviewer")},
        stages=(
            PipelineStageConfig(
                id="implement", kind=StageKind.AGENT, role="worker", max_retries=3
            ),
            PipelineStageConfig(
                id="verify", kind=StageKind.COMMAND, commands=("test_cmd",), max_retries=3,
                on_failure_goto="implement",
            ),
            PipelineStageConfig(
                id="review", kind=StageKind.AGENT, role="reviewer", read_only=True, max_retries=1
            ),
        ),
        post_edit_check=CHECK,
    )
    agent, registry = _Agent(events), RunnerRegistry()
    registry.register("fake", agent)
    store = _Store(config.db_path)
    store.initialize()
    store.broken = broken
    factory = SddPipelineOrchestrator(
        store, GitWorktreeManager(config.worktree_base_dir), registry, SubprocessChecker()
    )
    factory.enqueue_task(repo, "feedback", config, task_id="early")
    task = factory.run_task("early", repo, config)
    return task, store.list_step_runs("early"), config, store


def _decisions(steps) -> list[tuple]:
    return [
        (s.stage_id, s.role, s.runner, s.status, s.attempt, s.exit_code)
        for s in steps if s.runner != RUNNER
    ]


def test_the_thread_tells_each_turn_just_before_the_step_of_the_agent(tmp_path):
    lines = (event("a.py", MISSING), event("a.py"))
    task, steps, _, store = _order(tmp_path, lines)
    assert task.status == TaskStatus.COMPLETED
    told = [i for i, step in enumerate(steps) if step.runner == RUNNER]
    assert len(told) == 2
    for index in told:
        assert "1 desaparecido" in steps[index].summary
        assert (steps[index + 1].stage_id, steps[index + 1].attempt) == (
            "implement", steps[index].attempt,
        )
    kept = store.get_step_run_output("early", steps[told[0]].id)
    assert "desaparecido" in str(kept) and "F821" in str(kept)


@pytest.mark.parametrize(
    ("events", "broken"),
    [
        ((), False),
        ((event("a.py", MISSING),) * 3, False),
        (("not json", "{}", '{"v": 1}', "[" * 5000), False),
        ((None, 7), False),
        ((event("a.py", MISSING),), True),
    ],
)
def test_no_event_changes_what_is_decided_nor_what_is_counted(tmp_path, events, broken):
    base, expected, config, _ = _order(tmp_path / "base", ())
    assert [s.status for s in expected if s.stage_id == "verify"] == ["failure", "success"]
    task, steps, _, _ = _order(tmp_path / "with", events, broken=broken)
    assert (task.status, task.total_input_tokens) == (base.status, base.total_input_tokens)
    assert _decisions(steps) == _decisions(expected)
    assert stage_attempt_counts(steps, config.stages) == stage_attempt_counts(
        [s for s in steps if s.runner != RUNNER], config.stages
    )
    usage = summarize_usage(steps)
    assert usage["calls"] == summarize_usage([s for s in steps if s.runner != RUNNER])["calls"]
