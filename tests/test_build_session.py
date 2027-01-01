"""Spec 87: a correction continues the conversation of the build. No inference."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest
from test_audit_tolerance import OddLab
from test_review_breaker import Lab, finding, rejected

from compass_factory.adapters.agy_runner import AgyCliRunner
from compass_factory.adapters.opencode_runner import OpenCodeCliRunner
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.core.call_budget import run_budgeted
from compass_factory.core.models import (
    BudgetConfig,
    RoleRoutingConfig,
    RunRequest,
    RunResult,
    RunStatus,
    StepRunInput,
)
from compass_factory.core.review_breaker import build_session

FLOWS = pytest.mark.parametrize("flow", [Lab, OddLab], ids=["sdd", "odd"])
BUILDS, AUDITS, PLANS = {"build", "implement"}, {"code_audit", "review"}, {"spec", "explore"}


# What each agent answers for real.
LOST = [
    "\x1b[91m\x1b[1mError: \x1b[0mSession not found",
    'conversation "00000000-0000-4000-8000-000000000000" not found',
]


def remember(lab: Lab, lost: tuple[str, ...] = ()) -> list[tuple[str, str | None]]:
    """Every turn answers with a conversation of its own, except when it continues one."""
    seen: list[tuple[str, str | None]] = []
    agent = lab.run

    def run(req: RunRequest) -> RunResult:
        stage = req.prompt.split("Stage: ", 1)[1].split()[0]
        seen.append((stage, req.session_id))
        if req.session_id in lost:
            return RunResult(RunStatus.ERROR, 1, "", error=LOST[0])
        return replace(agent(req), session_id=req.session_id or f"s{len(seen)}")

    lab.run = run
    return seen


def turns(seen: list, stages: set[str]) -> list[str | None]:
    return [session for stage, session in seen if stage in stages]


@FLOWS
def test_every_correction_continues_the_build_and_nobody_else_does(tmp_path, flow):
    lab = flow(tmp_path, checks=[1, 1, 0], audits=[rejected(finding("a"))])
    seen = remember(lab)
    lab.start()
    first, *corrections = turns(seen, BUILDS)
    assert first is None and len(corrections) == 3
    assert set(corrections) == {"s2"}
    assert set(turns(seen, AUDITS)) == set(turns(seen, PLANS)) == {None}


@FLOWS
def test_it_survives_a_restart_and_a_retry_of_the_operator(tmp_path, flow):
    lab = flow(tmp_path, checks=[1, 1, 1])
    seen = remember(lab)
    lab.start()
    lab.reopen()
    lab.resume(1)
    assert turns(seen, BUILDS) == [None, "s2", "s2", "s2"]


@FLOWS
def test_another_model_starts_its_own_conversation(tmp_path, flow):
    lab = flow(tmp_path, checks=[1, 1, 1])
    seen = remember(lab)
    lab.start()
    role = "worker" if flow is OddLab else "builder"
    lab.resume(1, role_overrides={role: RoleRoutingConfig("fake", "other")})
    assert turns(seen, BUILDS) == [None, "s2", "s2", None]


def test_a_new_plan_starts_another_conversation(tmp_path):
    lab = Lab(tmp_path, checks=[1, 1, 1])
    seen = remember(lab)
    lab.start()
    lab.resume(1, target_stage="spec")
    assert turns(seen, BUILDS) == [None, "s2", "s2", None]


def test_a_lost_conversation_starts_again_in_the_same_turn(tmp_path):
    lab = Lab(tmp_path, checks=[1])
    seen = remember(lab, lost=("s2",))
    lab.start()
    assert turns(seen, BUILDS) == [None, "s2", None]
    assert lab.calls.count("build") == 2
    steps = [s for s in lab.store.list_step_runs(lab.task_id) if s.stage_id == "build"]
    assert [s.status for s in steps] == ["success", "success"]


@pytest.mark.parametrize("tokens", [0, 5])
@pytest.mark.parametrize("answer", ["partial work", ""])
def test_a_failed_turn_that_did_work_is_not_repeated(tmp_path, answer, tokens):
    lab = Lab(tmp_path, checks=[1])
    seen = remember(lab)
    agent = lab.run

    def run(req):
        done = agent(req)
        broken = replace(
            done, status=RunStatus.ERROR, exit_code=137, output=answer, error="agy exited with 137",
            input_tokens=tokens,
        )
        return broken if req.session_id else done

    lab.run = run
    lab.start()
    # Each failed build is another attempt of the stage. None is repeated inside its own turn.
    resumed = [session for session in turns(seen, BUILDS) if session]
    assert resumed == ["s2"]


@pytest.mark.parametrize("error", LOST, ids=["opencode", "agy"])
def test_the_answer_of_each_agent_to_a_lost_conversation_is_recognized(error):
    sessions = []

    class Agent:
        def run(self, req):
            sessions.append(req.session_id)
            if req.session_id:
                return RunResult(RunStatus.ERROR, 1, "", error=error)
            return RunResult(RunStatus.SUCCESS, 0, "ok")

    lost = request(session_id="x")
    done = run_budgeted(NoLimits(), "t", BudgetConfig(max_order_calls=0), Agent(), lost)
    assert sessions == ["x", None] and done.output == "ok"


def test_the_operational_context_recorded_before_a_turn_does_not_cut_the_conversation(tmp_path):
    lab = Lab(tmp_path, checks=[1, 1, 1])
    seen = remember(lab)
    lab.start()
    lab.store.record_step_run(
        lab.task_id,
        StepRunInput(stage_id="build", role="builder", runner="operational_context"),
    )
    steps = lab.store.list_step_runs(lab.task_id)
    stage = next(s for s in lab.cfg.stages if s.id == "build")
    found = build_session(steps, lab.cfg.stages, stage, runner="fake", model="builder")
    assert found == "s2" and len(seen) == 4


class NoLimits:
    def has_call_limits(self, owner: str) -> bool:
        return False


def request(**changes) -> RunRequest:
    return RunRequest(workspace_dir=Path("/workspace"), prompt="Stage: build", **changes)


@pytest.mark.parametrize(
    "runner, flag, output",
    [
        (
            OpenCodeCliRunner(),
            "--session",
            json.dumps({"type": "text", "sessionID": "ses_1", "part": {"text": "ok"}}),
        ),
        (
            AgyCliRunner(),
            "--conversation",
            json.dumps({"conversation_id": "ses_1", "status": "SUCCESS", "response": "ok"}),
        ),
    ],
    ids=["opencode", "agy"],
)
def test_each_agent_gives_its_conversation_and_can_continue_it(runner, flag, output):
    assert runner.parse_stdout(output).session_id == "ses_1"
    fresh, resumed = (runner.build_command(request(session_id=s)) for s in (None, "ses_1"))
    assert flag not in fresh and "Stage: build" in fresh
    assert resumed[resumed.index(flag) + 1] == "ses_1"
    assert any("your changes are still" in part and "Stage: build" in part for part in resumed)


def test_an_older_database_gains_the_column_and_keeps_its_steps(tmp_path):
    lab = Lab(tmp_path)
    lab.start()
    before = [step.stage_id for step in lab.store.list_step_runs(lab.task_id)]
    with sqlite3.connect(lab.cfg.db_path) as conn:
        conn.execute("ALTER TABLE step_runs DROP COLUMN session_id")
    store = SqliteTaskStore(lab.cfg.db_path)
    store.initialize()
    steps = store.list_step_runs(lab.task_id)
    assert [step.stage_id for step in steps] == before
    assert {step.session_id for step in steps} == {None}
