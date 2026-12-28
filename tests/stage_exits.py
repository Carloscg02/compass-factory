"""Scenarios that take every way out of a pipeline stage, and what each one leaves behind."""

from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import wraps
from types import SimpleNamespace

from test_audit_tolerance import OddLab
from test_review_breaker import INFRA_AUDIT, Lab, finding, permissive, rejected

from compass_factory.adapters.workflow_loader import FileWorkflowLoader
from compass_factory.core.models import (
    AcceptanceConfig,
    AcceptanceScenario,
    BudgetConfig,
    CommandCheckResult,
    DeliveryConfig,
    PrDeliveryResult,
    RoleRoutingConfig,
    RunResult,
    RunStatus,
    StageCheckReport,
)

STORE_WRITES = (
    "record_step_run", "transition_task", "pause_for_cooldown", "update_task_progress",
    "save_verification_evidence",
)
GIT_WRITES = ("commit_changes", "restore_snapshot", "abort_merge")
STAGE_METHODS = ("_run_agent_stage", "_run_command_stage", "_run_gate_stage")

QUOTA = RunResult(
    status=RunStatus.COOLDOWN, exit_code=1, output="", error="quota exhausted",
    quota_exhausted=True,
)
WAIT = RunResult(
    status=RunStatus.COOLDOWN, exit_code=1, output="", error="slow down", retry_after_sec=60
)
CRASH = RunResult(status=RunStatus.ERROR, exit_code=1, output="", error="agent crashed")
QUESTION = (
    "SPEC_DECISION: NEEDS_HUMAN_DECISION\nHUMAN_DECISION:\nSUMMARY: Which one?\n"
    "OPTIONS:\n- Red\n- Blue\n"
)
ESCALATED = (
    'AUDIT_V1: {"blockers":[{"cause":"unclear","severity":"MAJOR","criterion":"CA-1",'
    '"location":"app.py:1","scenario":"read unclear","evidence":"observed unclear"}],'
    '"suggestions":[],"verified":[]}\nVERDICT: ESCALATE_SPEC'
)


@dataclass
class Exit:
    """The last stage that ran: its named result and what the loop did with it."""

    lab: Lab
    results: list[tuple[str, dict]]
    trace: list[tuple]
    route: list[str]
    error: str | None = None

    @property
    def task(self):
        return self.lab.store.get_task(self.lab.task_id)

    @property
    def last(self) -> tuple[str, dict]:
        return self.results[-1]


def named(method: str, value) -> dict:
    """Only this function knows the shape that a stage returns."""
    stopped = value.stopped and value.stopped.status.value
    if method == "_run_gate_stage":
        return dict(stopped=stopped, auto_merge=value.auto_merge)
    if method == "_run_command_stage":
        return dict(outcome=value.outcome.value, feedback=value.feedback)
    return dict(
        outcome=value.outcome.value,
        feedback=value.feedback,
        stopped=stopped,
        decision=value.decision and value.decision.summary,
    )


def watch(lab: Lab) -> Exit:
    """Write down in order every durable effect, notification, live line and named result."""
    seen = Exit(lab, [], [], [])

    def spy(target, name: str, note: Callable) -> None:
        original = getattr(target, name)

        @wraps(original)  # The orchestrator inspects some signatures.
        def wrapper(*args, **kwargs):
            seen.trace.append(note(args, kwargs))
            return original(*args, **kwargs)

        setattr(target, name, wrapper)

    for name in STORE_WRITES:
        spy(lab.store, name, lambda args, kwargs, name=name: (name, args, dict(kwargs)))
    for name in GIT_WRITES:
        spy(lab.orch._worktree_manager, name, lambda args, _kw, name=name: (name, args[1:2]))
    spy(lab, "notify", lambda args, _kw: ("notify", args[0].event_type, args[0].message))
    spy(lab, "run", lambda args, _kw: ("agent", args[0].prompt.split("Stage: ")[-1].split()[0]))
    spy(lab, "run_commands", lambda _args, kwargs: ("commands", tuple(kwargs["commands"])))
    spy(lab.orch, "_finalize_completed", lambda _args, kw: ("deliver", kw.get("auto_merge")))
    lab.orch._live_log_sink = SimpleNamespace(
        append_line=lambda _task, **line: seen.trace.append(("live", *line.values()))
    )
    for method in STAGE_METHODS:
        original = getattr(lab.orch, method)

        def wrapper(*, stage, _original=original, _method=method, **kwargs):
            given = " (given feedback)" if kwargs.get("feedback") else ""
            result = _original(stage=stage, **kwargs)
            seen.route.append(stage.id + given)
            seen.results.append((stage.id, named(_method, result)))
            seen.trace.append(("result", *seen.results[-1]))
            return result

        setattr(lab.orch, method, wrapper)
    return seen


# Agent stages ---------------------------------------------------------------------------------


def says(lab: Lab, stage: str, *answers) -> Lab:
    """Answers of `stage`, in order. A function also touches the worktree."""
    agent, left = lab.run, list(answers)

    def run(req) -> RunResult:
        done = agent(req)
        if lab.calls[-1] != stage or not left:
            return done
        answer = left.pop(0)
        answer = answer(req) if callable(answer) else answer
        return answer if isinstance(answer, RunResult) else replace(done, output=answer)

    lab.run = run
    return lab


def stages(lab: Lab, stage: str, **changes) -> Lab:
    lab.cfg = replace(
        lab.cfg,
        stages=tuple(replace(s, **changes) if s.id == stage else s for s in lab.cfg.stages),
    )
    return lab


def trespass(req) -> RunResult:
    (req.workspace_dir / "app.py").write_text("VALUE = 666\n")
    return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED")


def only_docs(tmp_path) -> Lab:
    def write(req) -> RunResult:
        (req.workspace_dir / "app.py").write_text("VALUE = 0\n")
        (req.workspace_dir / "NOTES.md").write_text("Notes\n")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="done")

    return says(OddLab(tmp_path), "build", write)


def consolidates(lab: Lab) -> Lab:
    lab.cfg = replace(lab.cfg, stages=FileWorkflowLoader().load("odd").stages)
    return lab


def calls(lab: Lab, limit: int) -> Lab:
    lab.cfg = replace(
        lab.cfg,
        budget=BudgetConfig(max_order_calls=limit, max_month_calls=50, require_call_limits=True),
    )
    return lab


def refuted_by(tmp_path, answer, outcome="refuted", **config) -> Lab:
    """A structured rejection and a second model that examines it."""
    lab = OddLab(tmp_path, audits=[rejected(finding("typo"))], **config)
    roles = {**lab.cfg.roles, "refuter": RoleRoutingConfig("fake", "refuter")}
    lab.cfg = replace(lab.cfg, roles=roles)
    agent, enqueue = lab.run, lab.orch.enqueue_task

    def run(req) -> RunResult:
        if "REFUTE_V1" not in req.prompt:
            return agent(req)
        lab.calls.append("refute")
        if callable(answer):
            return answer(req)
        if answer is not None:
            return answer
        batch, _ = json.JSONDecoder().raw_decode(req.prompt[req.prompt.index("[\n  {") :])
        rows = [dict(finding_id=x["finding_id"], outcome=outcome, reason="guard") for x in batch]
        output = "REFUTE_V1: " + json.dumps({"results": rows})
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output=output)

    lab.run = run
    lab.orch.enqueue_task = lambda *args, **kwargs: enqueue(*args, enable_refuter=True, **kwargs)
    return lab


def disputed(tmp_path) -> Lab:
    """The product passes its acceptance and the reviewer still rejects it."""
    scenario = AcceptanceScenario("revision", "Serve the revision", "suite", "")
    return Lab(
        tmp_path, audits=["VERDICT: REQUEST_CHANGES"],
        acceptance=AcceptanceConfig("enforce", (scenario,)),
    )


def moves_the_candidate(req) -> RunResult:
    (req.workspace_dir / "app.py").write_text("VALUE = 666\n")
    git = ["git", "-c", "user.name=a", "-c", "user.email=a@b"]
    subprocess.run([*git, "commit", "-qam", "x"], cwd=req.workspace_dir, check=True)
    return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="")


def breaks(req) -> RunResult:
    raise OSError("connection lost")


# Command and gate stages ----------------------------------------------------------------------


def unacceptable(tmp_path, code: int) -> Lab:
    """The checks pass and the acceptance scenario does not."""
    scenario = AcceptanceScenario("revision", "Serve the revision", "serve", "")
    lab = Lab(tmp_path, acceptance=AcceptanceConfig("enforce", (scenario,)))
    checker = lab.run_commands

    def run_commands(workspace_dir, commands, command_config, timeout_sec, extra_env=None):
        if commands != ("serve",):
            return checker(workspace_dir, commands, command_config, timeout_sec, extra_env)
        item = CommandCheckResult("serve", code, "", "", 0.1, False)
        return StageCheckReport(False, (item,), "serve failed")

    lab.run_commands = run_commands
    return lab


def preexisting(tmp_path) -> Lab:
    lab = Lab(tmp_path)
    (lab.repo / "t.py").touch()
    subprocess.run(["git", "add", "."], cwd=lab.repo, check=True)
    subprocess.run(["git", "commit", "-qm", "test"], cwd=lab.repo, check=True)
    line = (
        "=== short test summary info ===\n"
        "FAILED t.py::a - ModuleNotFoundError: No module named 'httpx'"
    )

    def run_commands(workspace_dir, commands, command_config, timeout_sec, extra_env=None):
        item = CommandCheckResult("pytest -q", 1, line, "", 0.1, False)
        return StageCheckReport(False, (item,), "pytest failed")

    lab.run_commands = run_commands
    return lab


def low_risk(tmp_path, monkeypatch) -> Lab:
    lab = Lab(tmp_path)
    permissive(lab, monkeypatch)
    return lab


def high_risk(tmp_path, sync=(True, None, None), url="https://github.com/a/b/pull/1") -> Lab:
    """A change that a person has to approve, with a remote that answers `sync`."""
    lab = Lab(tmp_path)
    subprocess.run(
        ["git", "remote", "add", "origin", "https://github.com/a/b.git"], cwd=lab.repo, check=True
    )
    lab.orch._pr_delivery = SimpleNamespace(
        deliver_pr=lambda **kwargs: PrDeliveryResult(kwargs["branch_name"], url, action="created")
    )
    lab.cfg = replace(
        lab.cfg,
        delivery=DeliveryConfig(enabled=True),
        risk_policy=replace(lab.cfg.risk_policy, max_diff_lines=0),
        git_sync=replace(lab.cfg.git_sync, fetch_before_worktree=False),
    )

    def answer(task, *_args, **_kwargs):
        if sync != "wait":
            return sync
        paused = lab.store.pause_for_cooldown(
            task_id=task.task_id, retry_after="2099-01-01T00:00:00+00:00", reason="slow down"
        )
        return False, paused, "slow down"

    lab.orch._sync_before_push = answer
    return lab


SCENARIOS: dict[str, Callable] = {
    # Agent
    "no-brain": lambda t, _m: consolidates(OddLab(t)),
    "passive-review": lambda t, _m: only_docs(t),
    "no-calls-left": lambda t, _m: calls(Lab(t), 1),
    "read-only-violation": lambda t, _m: says(Lab(t), "code_audit", *[trespass] * 9),
    "quota": lambda t, _m: says(Lab(t), "build", QUOTA),
    "cooldown": lambda t, _m: says(Lab(t), "build", WAIT),
    "crash": lambda t, _m: says(Lab(t), "build", *[CRASH] * 9),
    "crashed-audit": lambda t, _m: says(Lab(t), "code_audit", *[INFRA_AUDIT] * 9),
    "refuter-no-calls-left": lambda t, _m: calls(refuted_by(t, None), 3),
    "refuter-quota": lambda t, _m: refuted_by(t, QUOTA),
    "refuter-cooldown": lambda t, _m: refuted_by(t, WAIT),
    "refuted": lambda t, _m: refuted_by(t, None),
    "refuter-breaks": lambda t, _m: refuted_by(t, breaks),
    "refuter-trespass": lambda t, _m: refuted_by(t, moves_the_candidate),
    "dispute": lambda t, _m: disputed(t),
    "unreadable-audit": lambda t, _m: Lab(t, audits=["AUDIT_V1: {"]),
    "rejected": lambda t, _m: Lab(t, audits=[rejected(finding("typo"))] * 9),
    "legacy-rejection": lambda t, _m: Lab(t, audits=["Bad.\nVERDICT: REQUEST_CHANGES"] * 9),
    "escalated": lambda t, _m: Lab(t, audits=[ESCALATED] * 9),
    "question": lambda t, _m: says(Lab(t), "spec", QUESTION),
    "pause-after-stage": lambda t, _m: stages(Lab(t), "build", require_approval=True),
    "token-budget": lambda t, _m: Lab(t, budget=BudgetConfig(max_task_tokens=8)),
    # Command
    "check-fails": lambda t, _m: Lab(t, checks=[1] * 9),
    "check-cannot-run": lambda t, _m: Lab(t, checks=[127] * 9),
    "failure-on-the-base": lambda t, _m: preexisting(t),
    "not-accepted": lambda t, _m: unacceptable(t, 1),
    "acceptance-cannot-run": lambda t, _m: unacceptable(t, 127),
    # Gate
    "completed": lambda t, _m: Lab(t),
    "completed-and-merged": low_risk,
    "approval": lambda t, _m: high_risk(t),
    "approval-without-sync": lambda t, _m: high_risk(t, (False, None, "conflict")),
    "approval-in-another-repo": lambda t, _m: high_risk(t, url="https://github.com/x/y/pull/1"),
    "sync-cooldown": lambda t, _m: high_risk(t, "wait"),
}


def effects(seen: Exit) -> list[str]:
    """What happened from the start of the last stage, in order and without its wording."""
    short = []
    for kind, *rest in seen.trace:
        if kind == "record_step_run":
            step = rest[0][1]
            short.append(f"step {step.runner} {step.status}")
        elif kind == "transition_task":
            short.append(f"to {rest[0][1].value}")
        elif kind == "pause_for_cooldown":
            short.append("to PAUSED_COOLDOWN")
        elif kind == "notify":
            if rest[0] == "stage_started":
                short.clear()
            short.append(f"notify {rest[0]}")
        elif kind == "agent" or kind == "commands":
            short.append(f"run {rest[0] if kind == 'agent' else ' '.join(rest[0])}")
        elif kind == "deliver":
            short.append(f"deliver{' and merge' if rest[0] else ''}")
        elif kind == "result":
            short.append("return")
        elif kind == "commit_changes":
            short.append("commit")
        elif kind == "save_verification_evidence":
            short.append("receipt")
    return short


def route(seen: Exit) -> str:
    """Every stage that returned, with the fields of its result that say something."""
    shown = []
    for stage, (_, fields) in zip(seen.route, seen.results, strict=True):
        marks = [fields["outcome"]] if "outcome" in fields else []
        marks += [name for name in ("feedback", "decision", "auto_merge") if fields.get(name)]
        marks += [fields["stopped"]] if fields.get("stopped") else []
        shown.append(" ".join([stage, *marks]))
    return " > ".join(shown)


def wording(seen: Exit) -> list[str]:
    """The different texts that stages returned, the last live lines and what escaped."""
    said = [f"{stage} feedback: {fields.get('feedback')}" for stage, fields in seen.results]
    said = [text for text in dict.fromkeys(said) if not text.endswith("feedback: None")]
    live = [" ".join(map(str, rest)) for kind, *rest in seen.trace if kind == "live"]
    said += [f"live: {line}" for line in live[-2:]]
    said += [f"raised: {seen.error}"] if seen.error else []
    varying = (
        (re.escape(str(seen.lab.repo.parent)), "TMP"), (re.escape(seen.lab.task_id), "TASK"),
        (r"\b[0-9a-f]{40,64}\b", "HASH"), (r"\d+\.\d+s\b", "Ns"),
        (r"\d{4}-\d\d-\d\dT[\d:.]+(\+00:00|Z)?", "TIME"), (r"\s*\n\s*", " / "),
    )
    for pattern, name in varying:
        said = [re.sub(pattern, name, text.strip()) for text in said]
    return said


def summary(name: str, seen: Exit) -> str:
    task, calls = seen.task, seen.lab.calls
    end = f"{task.status.value} at {task.current_stage}"
    counts = f"{calls.count('build')} builds, {calls.count('code_audit')} audits"
    lines = [f"{name}: {end}, {counts}", route(seen), ", ".join(effects(seen)), *wording(seen)]
    return "\n  ".join(lines) + "\n\n"


def play(name: str, tmp_path, monkeypatch) -> Exit:
    lab = SCENARIOS[name](tmp_path, monkeypatch)
    seen = watch(lab)
    try:
        lab.start()
    except Exception as exc:  # What escapes is part of the behaviour too.
        seen.error = f"{type(exc).__name__}: {exc}"
    return seen
