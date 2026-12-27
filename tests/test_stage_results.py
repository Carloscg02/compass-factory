"""Spec 67: what each way out of a stage returns and what the loop does with it. No inference.

`stage_exits.txt` was written with the code that still returned tuples. One entry per scenario:
where the task ends, what each stage returned, and the effects of the last stage in order.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from stage_exits import SCENARIOS, play, summary

EXPECTED = {
    entry.split(":", 1)[0]: entry
    for entry in Path(__file__).with_name("stage_exits.txt").read_text("utf-8").split("\n\n")
}


@pytest.mark.parametrize("name", SCENARIOS)
def test_every_exit_of_a_stage_keeps_its_result_and_its_effects(tmp_path, monkeypatch, name):
    assert summary(name, play(name, tmp_path, monkeypatch)).strip() == EXPECTED[name].strip()


def test_every_recorded_exit_is_still_exercised():
    assert set(EXPECTED) == set(SCENARIOS)


@pytest.mark.parametrize(
    ("name", "runner", "status"),
    [
        ("no-brain", "brain_gate", "skipped_no_brain"),
        ("passive-review", "rdd_gate", "skipped_passive"),
    ],
)
def test_a_skipped_stage_succeeds_without_calling_the_model(
    tmp_path, monkeypatch, name, runner, status
):
    seen = play(name, tmp_path, monkeypatch)
    (step,) = [s for s in seen.lab.store.list_step_runs(seen.lab.task_id) if s.runner == runner]
    assert step.status == status
    fields = dict(seen.results)[step.stage_id]
    assert fields == dict(outcome="success", feedback=None, stopped=None, decision=None)
