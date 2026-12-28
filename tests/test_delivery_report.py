"""Public CLI and SQLite contract for useful delivery accounting."""

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.cli import app
from compass_factory.core.models import DiscoveryStatus, StepRunInput, TaskStatus


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "factory.db"
    store = SqliteTaskStore(path)
    store.initialize()
    return path, store


def report(path: Path, *args):
    result = CliRunner().invoke(app, ["evals-report", "--db", str(path), "--json", *args])
    assert result.exit_code == 0, result.output
    return json.loads(result.output)["delivery"]


def observe(path, task, kind, *args):
    return CliRunner().invoke(
        app,
        [
            "evals-observe",
            task,
            kind,
            "--db",
            str(path),
            "--source",
            "operator",
            "--at",
            "2026-12-23T12:00:00Z",
            *args,
        ],
    )


def test_pending_ci_and_completed_do_not_prove_delivery(db, tmp_path):
    path, store = db
    repo = str(tmp_path.resolve())
    store.create_task("pending", repo, "private")
    store.transition_task("pending", TaskStatus.RUNNING)
    store.record_step_run(
        "pending",
        StepRunInput(
            stage_id="delivery",
            runner="pr_delivery",
            summary="pr_auto_merge_enabled: https://x/pr/1",
        ),
    )
    store.transition_task("pending", TaskStatus.COMPLETED)
    store.create_task("other", "/other", "private")
    data = report(path, "--repo", repo)
    (task,) = data["tasks"]
    assert task["execution"] == "COMPLETED"
    assert task["delivery"] == "merge_requested"
    assert task["intervention"] == "unknown"
    assert not task["useful"]
    (cohort,) = data["cohorts"]
    assert cohort["per_delivery"] is None
    assert "private" not in json.dumps(data)


def test_retry_and_failed_cost_included_once_with_stage_models(db):
    path, store = db
    for task in ("retry", "failed"):
        store.create_task(task, "/repo", "private", model_preset="fast")
        store.transition_task(task, TaskStatus.RUNNING)
        store.record_step_run(
            task,
            StepRunInput(
                stage_id="build",
                runner="codex",
                model="small",
                input_tokens=10,
                output_tokens=3,
                cached_tokens=2,
                cost_usd=1,
                status="failure",
            ),
        )
    store.transition_task("failed", TaskStatus.FAILED)
    store.record_step_run(
        "retry",
        StepRunInput(
            stage_id="build",
            runner="codex",
            model="large",
            attempt=2,
            cost_usd=2,
        ),
    )
    for action in ("pr_merged", "already_merged"):
        store.record_step_run(
            "retry",
            StepRunInput(
                stage_id="delivery",
                runner="pr_delivery",
                summary=f"{action}: https://x/pr/1",
            ),
        )
    store.transition_task("retry", TaskStatus.COMPLETED)
    store.create_discovery_session("d", 3, "demo", "/repo", "secret")
    store.append_discovery_turn("d", "assistant", "secret", input_tokens=8, cost_usd=1)
    store.complete_discovery_session("d", DiscoveryStatus.CONFIRMED, created_task_id="retry")
    store.record_step_run(
        "retry",
        StepRunInput(
            stage_id="delivery",
            runner="merge_governance",
            status="approved_merge",
            summary="head_sha=" + "a" * 40,
        ),
    )
    data = report(path)
    (cohort,) = data["cohorts"]
    assert cohort["useful"] == cohort["autonomous"] == 1
    assert cohort["per_delivery"]["cost_usd"] == 5
    assert cohort["per_delivery"]["input_tokens"] == 28
    assert cohort["preset"] == "fast" and cohort["workflow"] == "sdd"
    assert {r["model"]: r["calls"] for r in cohort["stages"] if r["stage_id"] == "build"} == {
        "small": 2,
        "large": 1,
    }
    task = next(t for t in data["tasks"] if t["task_id"] == "retry")
    assert task["approval"] and task["discovery"]["input_tokens"] == 8
    assert task["usage"]["calls"] == 2
    assert "secret" not in json.dumps(data)
    store.record_step_run(
        "retry",
        StepRunInput(
            stage_id="build",
            runner="human_governance",
            status="retry",
        ),
    )
    assert report(path)["cohorts"][0]["autonomous"] == 0


def test_rescued_execution_and_external_revision_remain_distinct(db):
    path, store = db
    task = "task-b78432e682"
    store.create_task(task, "/repo", "3.2")
    store.transition_task(task, TaskStatus.RUNNING)
    store.record_step_run(
        task,
        StepRunInput(
            stage_id="build",
            runner="agy",
            model="helium",
            input_tokens=100,
        ),
    )
    store.transition_task(task, TaskStatus.FAILED)
    assert observe(path, task, "deployed").exit_code != 0
    assert observe(path, task, "rescued").exit_code == 0
    revision = "83d78d14a432af73f3d6ad57fcf73c9ece9ca9f8"
    for _ in range(2):
        assert observe(path, task, "deployed", "--revision", revision).exit_code == 0
    data = report(path)
    assert data == report(path)
    (item,) = data["tasks"]
    assert item["execution"] == "FAILED"
    assert item["intervention"] == "rescued"
    (deployed,) = [e for e in item["events"] if e["kind"] == "deployed"]
    assert deployed["revision"] == revision and deployed["source"] == "operator"
    assert deployed["observed_at"].startswith("2026-12-23")
    (cohort,) = data["cohorts"]
    assert cohort["useful"] == 1 and cohort["autonomous"] == 0
    assert cohort["per_delivery"]["cost_usd"] is None
    assert observe(path, task, "billing", "--value", "subscription").exit_code == 0
    assert report(path)["tasks"][0]["usage"]["cost_kind"] == "subscription"
    text = CliRunner().invoke(app, ["evals-report", "--db", str(path)])
    assert text.exit_code == 0 and task in text.output and "rescued" in text.output


def test_historical_totals_without_steps_are_not_lost_or_treated_as_calls(db):
    import sqlite3

    path, store = db
    store.create_task("old", "/repo", "private")
    with sqlite3.connect(path) as con:
        con.execute("DELETE FROM delivery_events")
        con.execute("UPDATE tasks SET total_input_tokens=90, total_cost_usd=2.5")
    data = report(path)
    (task,) = data["tasks"]
    assert task["version"] is None and task["intervention"] == "unknown"
    assert task["usage"]["calls"] == 0
    assert task["usage"]["input_tokens"] == 90
    assert task["usage"]["detail_incomplete"]
    assert data["cohorts"][0]["totals"]["known_cost_usd"] == 2.5


def test_human_checkpoint_and_approval_are_different(db):
    path, store = db
    store.create_task("t", "/repo", "private")
    store.record_step_run(
        "t",
        StepRunInput(
            stage_id="spec",
            runner="human_governance",
            status="approved",
        ),
    )
    (task,) = report(path)["tasks"]
    assert not task["approval"] and task["intervention"] == "assisted"
    assert observe(path, "t", "approval", "--revision", "b" * 40).exit_code == 0
    (task,) = report(path)["tasks"]
    assert task["approval"] and not task["useful"] and task["intervention"] == "assisted"


def test_invalid_observations_do_not_create_delivery(db):
    path, store = db
    store.create_task("t", "/repo", "private")
    for kind, args in [
        ("merged", ["--revision", "short"]),
        ("billing", ["--value", "free"]),
        ("not_an_event", []),
    ]:
        assert observe(path, "t", kind, *args).exit_code != 0
    assert not report(path)["tasks"][0]["useful"]


def test_incomplete_legacy_discovery_is_not_evidence_of_autonomy_or_free_usage(db):
    import sqlite3

    path, store = db
    store.create_task("legacy", "/repo", "private")
    store.create_discovery_session("d", 3, "demo", "/repo", "secret")
    store.append_discovery_turn("d", "assistant", "secret", input_tokens=8)
    store.complete_discovery_session("d", DiscoveryStatus.CONFIRMED, created_task_id="legacy")
    store.transition_task("legacy", TaskStatus.RUNNING)
    store.record_step_run("legacy", StepRunInput(stage_id="spec", runner="agy", model="x"))
    store.transition_task("legacy", TaskStatus.COMPLETED)
    with sqlite3.connect(path) as con:
        con.execute("DELETE FROM delivery_events")
    assert observe(path, "legacy", "merged", "--revision", "c" * 40).exit_code == 0
    data = report(path)
    assert data["tasks"][0]["intervention"] == "unknown"
    assert data["cohorts"][0]["per_delivery"]["cost_usd"] is None
    assert observe(path, "legacy", "billing", "--value", "zeros_verified").exit_code == 0
    assert report(path)["cohorts"][0]["per_delivery"]["cost_usd"] == 0


@pytest.fixture
def intervention_db(db):
    path, store = db
    for task, preset in (
        ("auto", "fast"),
        ("assisted", "fast"),
        ("rescued", "fast"),
        ("unknown", "fast"),
        ("completed-only", "fast"),
        ("slow-rescued", "slow"),
        ("empty", "empty"),
    ):
        store.create_task(task, "/repo", "private", model_preset=preset)
        store.transition_task(task, TaskStatus.RUNNING)
        if task in ("auto", "assisted", "rescued"):
            if task == "auto":
                store.record_step_run(
                    task,
                    StepRunInput(
                        stage_id="build",
                        runner="codex",
                        input_tokens=2,
                        cost_usd=1,
                        status="failure",
                    ),
                )
            store.record_step_run(
                task,
                StepRunInput(
                    stage_id="build",
                    runner="codex",
                    input_tokens=1,
                    cost_usd=1,
                    attempt=2 if task == "auto" else 1,
                ),
            )
        if task in ("assisted", "rescued", "completed-only", "empty"):
            store.record_step_run(
                task,
                StepRunInput(
                    stage_id="spec",
                    runner="human_governance",
                    status="retry",
                ),
            )
        if task in ("rescued", "slow-rescued"):
            assert observe(path, task, "rescued").exit_code == 0
        if task not in ("completed-only", "empty"):
            store.record_step_run(
                task,
                StepRunInput(
                    stage_id="delivery",
                    runner="pr_delivery",
                    summary=f"pr_merged: https://x/pr/{task}",
                ),
            )
        if task == "auto":
            store.record_step_run(
                task,
                StepRunInput(
                    stage_id="delivery",
                    runner="pr_delivery",
                    summary="already_merged: https://x/pr/auto",
                ),
            )
            store.record_step_run(
                task,
                StepRunInput(
                    stage_id="delivery",
                    runner="merge_governance",
                    status="approved_merge",
                    summary="head_sha=" + "a" * 40,
                ),
            )
        if task in ("auto", "assisted"):
            session = f"d-{task}"
            store.create_discovery_session(session, 3, "demo", "/repo", "secret")
            store.append_discovery_turn(session, "assistant", "secret", input_tokens=1, cost_usd=1)
            store.complete_discovery_session(
                session, DiscoveryStatus.CONFIRMED, created_task_id=task
            )
        store.transition_task(task, TaskStatus.COMPLETED)
    return path


def test_interventions_partition_only_useful_tasks_per_group(intervention_db):
    path = intervention_db
    cohorts = {cohort["preset"]: cohort for cohort in report(path)["cohorts"]}

    fast = cohorts["fast"]
    assert fast["useful"] == 4
    assert fast["interventions"] == {
        "autonomous": 1,
        "assisted": 1,
        "rescued": 1,
        "unknown": 1,
    }
    assert fast["autonomous"] == fast["interventions"]["autonomous"] == 1
    assert sum(fast["interventions"].values()) == fast["useful"]

    slow = cohorts["slow"]
    assert slow["useful"] == 1
    assert slow["interventions"] == {
        "autonomous": 0,
        "assisted": 0,
        "rescued": 1,
        "unknown": 0,
    }
    assert slow["autonomous"] == 0
    assert sum(slow["interventions"].values()) == slow["useful"]

    empty = cohorts["empty"]
    assert empty["useful"] == 0
    assert empty["interventions"] == {
        "autonomous": 0,
        "assisted": 0,
        "rescued": 0,
        "unknown": 0,
    }
    assert empty["autonomous"] == 0
    assert sum(empty["interventions"].values()) == empty["useful"]


def test_text_report_prints_each_intervention_counter(intervention_db):
    path = intervention_db
    result = CliRunner().invoke(app, ["evals-report", "--db", str(path)])
    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    fast_line = next(line for line in lines if "· fast ·" in line)
    assert "4/5 useful" in fast_line
    assert "1 autonomous" in fast_line
    assert "1 assisted" in fast_line
    assert "1 rescued" in fast_line
    assert "1 unknown" in fast_line
    assert "USD per delivery n/a" in fast_line
    slow_line = next(line for line in lines if "· slow ·" in line)
    assert "1/1 useful" in slow_line
    assert "0 autonomous" in slow_line
    assert "0 assisted" in slow_line
    assert "1 rescued" in slow_line
    assert "0 unknown" in slow_line


def test_usage_by_intervention_reconciles_and_prices_each_category(intervention_db):
    path = intervention_db
    data = report(path)
    cohorts = {cohort["preset"]: cohort for cohort in data["cohorts"]}
    for cohort in cohorts.values():
        usage = cohort["usage_by_intervention"]
        assert set(usage) == {
            "autonomous",
            "assisted",
            "rescued",
            "unknown",
            "undelivered",
            "shared",
        }
        assert sum(group["tasks"] for group in usage.values()) == cohort["tasks"]
        assert usage["shared"]["tasks"] == 0
        assert usage["shared"]["totals"]["calls"] == 0
        assert usage["shared"]["totals"]["known_cost_usd"] is None
        assert usage["shared"]["cost_complete"] is False
        assert usage["shared"]["cost_per_delivery_usd"] is None
        for metric in (
            "calls",
            "input_tokens",
            "cached_tokens",
            "output_tokens",
            "duration_sec",
        ):
            assert (
                sum(group["totals"][metric] for group in usage.values())
                == cohort["totals"][metric]
            )
        known = [
            group["totals"]["known_cost_usd"]
            for group in usage.values()
            if group["totals"]["known_cost_usd"] is not None
        ]
        assert (sum(known) if known else None) == cohort["totals"]["known_cost_usd"]

    fast = cohorts["fast"]["usage_by_intervention"]
    assert fast["autonomous"]["tasks"] == 1
    assert fast["autonomous"]["totals"]["calls"] == 3
    assert fast["autonomous"]["totals"]["input_tokens"] == 4
    assert fast["autonomous"]["totals"]["known_cost_usd"] == 3
    assert fast["autonomous"]["cost_complete"] is True
    assert fast["autonomous"]["cost_per_delivery_usd"] == 3
    assert fast["assisted"]["cost_per_delivery_usd"] == 2
    assert fast["rescued"]["cost_per_delivery_usd"] == 1
    assert fast["unknown"]["cost_complete"] is False
    assert fast["unknown"]["cost_per_delivery_usd"] is None
    assert fast["undelivered"]["tasks"] == 1
    assert fast["undelivered"]["cost_complete"] is False
    assert fast["undelivered"]["cost_per_delivery_usd"] is None


def test_usage_by_intervention_zero_verified_subscription_and_partial(db):
    path, store = db

    def delivered(task, preset, cost, billing=None):
        store.create_task(task, "/repo", "private", model_preset=preset)
        store.transition_task(task, TaskStatus.RUNNING)
        store.record_step_run(
            task,
            StepRunInput(
                stage_id="build",
                runner="codex",
                input_tokens=1,
                cost_usd=cost,
            ),
        )
        store.record_step_run(
            task,
            StepRunInput(
                stage_id="delivery",
                runner="pr_delivery",
                summary=f"pr_merged: https://x/pr/{task}",
            ),
        )
        store.transition_task(task, TaskStatus.COMPLETED)
        if billing:
            assert observe(path, task, "billing", "--value", billing).exit_code == 0

    delivered("first", "pair", 2)
    delivered("second", "pair", 4)
    delivered("zero", "zero", 0, billing="zeros_verified")
    delivered("sub", "sub", 2, billing="subscription")
    store.create_task("partial", "/repo", "private", model_preset="partial")
    store.transition_task("partial", TaskStatus.RUNNING)
    store.record_step_run(
        "partial",
        StepRunInput(stage_id="build", runner="codex", input_tokens=1, cost_usd=1),
    )
    store.record_step_run(
        "partial",
        StepRunInput(stage_id="build", runner="codex", input_tokens=1, attempt=2),
    )
    store.record_step_run(
        "partial",
        StepRunInput(
            stage_id="delivery",
            runner="pr_delivery",
            summary="pr_merged: https://x/pr/partial",
        ),
    )
    store.transition_task("partial", TaskStatus.COMPLETED)

    cohorts = {c["preset"]: c["usage_by_intervention"] for c in report(path)["cohorts"]}
    pair = cohorts["pair"]["unknown"]
    assert pair["tasks"] == 2
    assert pair["totals"]["known_cost_usd"] == 6
    assert pair["cost_per_delivery_usd"] == 3
    zero = cohorts["zero"]["unknown"]
    assert zero["cost_complete"] is True
    assert zero["totals"]["known_cost_usd"] == 0
    assert zero["cost_per_delivery_usd"] is not None
    assert zero["cost_per_delivery_usd"] == 0
    sub = cohorts["sub"]["unknown"]
    assert sub["cost_complete"] is False
    assert sub["totals"]["known_cost_usd"] == 2
    assert sub["cost_per_delivery_usd"] is None
    partial = cohorts["partial"]["unknown"]
    assert partial["cost_complete"] is False
    assert partial["totals"]["known_cost_usd"] == 1
    assert partial["cost_per_delivery_usd"] is None


def test_usage_by_intervention_mixed_category_without_receipts_is_not_free(db):
    path, store = db
    store.create_task("queued", "/repo", "private", model_preset="mixed")
    assert observe(path, "queued", "merged", "--revision", "d" * 40).exit_code == 0
    store.create_task("known", "/repo", "private", model_preset="mixed")
    store.transition_task("known", TaskStatus.RUNNING)
    store.record_step_run(
        "known",
        StepRunInput(stage_id="build", runner="codex", input_tokens=1, cost_usd=1),
    )
    store.record_step_run(
        "known",
        StepRunInput(
            stage_id="delivery",
            runner="pr_delivery",
            summary="pr_merged: https://x/pr/known",
        ),
    )
    store.transition_task("known", TaskStatus.COMPLETED)
    cohorts = {c["preset"]: c for c in report(path)["cohorts"]}
    mixed = cohorts["mixed"]["usage_by_intervention"]["unknown"]
    assert mixed["tasks"] == 2
    assert mixed["totals"]["calls"] == 1
    assert mixed["totals"]["known_cost_usd"] == 1
    assert mixed["cost_complete"] is False
    assert mixed["cost_per_delivery_usd"] is None


def test_usage_by_intervention_does_not_distribute_undelivered_cost(db):
    path, store = db
    store.create_task("delivered", "/repo", "private", model_preset="mixed")
    store.transition_task("delivered", TaskStatus.RUNNING)
    store.record_step_run(
        "delivered",
        StepRunInput(stage_id="build", runner="codex", input_tokens=1, cost_usd=2),
    )
    store.record_step_run(
        "delivered",
        StepRunInput(
            stage_id="delivery",
            runner="pr_delivery",
            summary="pr_merged: https://x/pr/delivered",
        ),
    )
    store.transition_task("delivered", TaskStatus.COMPLETED)
    store.create_task("failed", "/repo", "private", model_preset="mixed")
    store.transition_task("failed", TaskStatus.RUNNING)
    store.record_step_run(
        "failed",
        StepRunInput(
            stage_id="build",
            runner="codex",
            input_tokens=1,
            cost_usd=3,
            status="failure",
        ),
    )
    store.transition_task("failed", TaskStatus.FAILED)
    (cohort,) = report(path)["cohorts"]
    usage = cohort["usage_by_intervention"]
    assert cohort["per_delivery"]["cost_usd"] == 5
    assert usage["unknown"]["totals"]["known_cost_usd"] == 2
    assert usage["unknown"]["cost_per_delivery_usd"] == 2
    assert usage["undelivered"]["totals"]["known_cost_usd"] == 3
    assert usage["undelivered"]["cost_complete"] is True
    assert usage["undelivered"]["cost_per_delivery_usd"] is None


def test_text_report_summarizes_usage_by_intervention(intervention_db):
    result = CliRunner().invoke(app, ["evals-report", "--db", str(intervention_db)])
    assert result.exit_code == 0, result.output
    fast = result.output.split("· fast ·")[1].split("/repo ·")[0]
    assert "uso por intervención" in fast
    assert "autonomous · tareas 1 · llamadas 3 · USD 3" in fast
    assert "assisted · tareas 1" in fast and "undelivered · tareas 1" in fast
    assert "llamadas" in fast and "USD" in fast
    assert "incompleto" in fast and "pendiente" in fast


def test_open_pr_with_feedback_is_not_an_assisted_delivery(db):
    path, store = db
    store.create_task("open", "/repo", "private")
    store.transition_task("open", TaskStatus.RUNNING)
    store.record_step_run(
        "open", StepRunInput(stage_id="spec", runner="human_governance", status="feedback")
    )
    store.record_step_run(
        "open",
        StepRunInput(stage_id="delivery", runner="pr_delivery", summary="pr_created: https://x/pr/7"),
    )
    data = report(path)
    assert data["tasks"][0]["intervention"] == "assisted"
    assert data["tasks"][0]["delivery"] == "pr_opened"
    group = data["cohorts"][0]
    assert group["tasks"] == 1
    assert group["useful"] == sum(group["interventions"].values()) == 0
