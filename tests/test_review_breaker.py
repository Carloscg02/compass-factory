"""Spec 38: stop repeated rejections before paying for another build. No inference."""

from __future__ import annotations

import json
import subprocess
from dataclasses import replace
from functools import wraps
from itertools import permutations
from pathlib import Path

import pytest
from order_contract_support import TERMS, agree

from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.workflow_loader import FileWorkflowLoader
from compass_factory.core.delivery_usage import summarize_usage
from compass_factory.core.fsm import DEFAULT_PIPELINE_STAGES, InvalidStateTransitionError
from compass_factory.core.models import (
    AcceptanceConfig,
    AcceptanceScenario,
    BudgetConfig,
    CommandCheckResult,
    FactoryConfig,
    MergeGovernanceEvaluation,
    RoleRoutingConfig,
    RunResult,
    RunStatus,
    StageCheckReport,
    StepRunInput,
    TaskStatus,
    VerificationCommands,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.core.registry import RunnerRegistry
from compass_factory.core.review_breaker import (
    awaits_correction,
    count_rejections,
    reviews_block_merge,
)

STAGES = tuple(s for s in DEFAULT_PIPELINE_STAGES if s.id != "consolidate")


def finding(cause: str, severity: str = "MAJOR") -> dict:
    return dict(
        cause=cause,
        severity=severity,
        criterion="CA-1",
        location="app.py:1",
        scenario=f"read {cause}",
        evidence=f"observed {cause}",
    )


def rejected(*findings: dict, fixed: dict[str, int] | None = None) -> str:
    verified = [
        dict(
            scenario=f"read {cause}",
            location="app.py:1",
            observed=f"VALUE = {value}",
            evidence=f"read {cause} => {value}",
        )
        for cause, value in (fixed or {}).items()
    ]
    body = dict(blockers=list(findings), suggestions=[], verified=verified)
    return f"AUDIT_V1: {json.dumps(body)}\nVERDICT: REQUEST_CHANGES"


class Lab:
    """Scripted agents over a real queue, ledger and Git worktree."""

    def __init__(self, tmp_path: Path, *, checks=(), audits=(), **config) -> None:
        self.repo = tmp_path / "repo"
        self.repo.mkdir()
        (self.repo / "app.py").write_text("VALUE = 0\n")
        for cmd in (
            ["init"],
            ["config", "user.email", "test@example.com"],
            ["config", "user.name", "Test"],
            ["add", "."],
            ["commit", "-m", "init"],
        ):
            subprocess.run(["git", *cmd], cwd=self.repo, check=True, capture_output=True)
        self.checks, self.audits = list(checks), list(audits)
        self.calls: list[str] = []
        self.prompts: dict[str, list[str]] = {}
        self.events: list = []
        self.name = "fake"
        self.cfg = FactoryConfig(
            **{
                "db_path": tmp_path / "factory.db",
                "worktree_base_dir": tmp_path / "worktrees",
                "brain_path": None,
                "commands": VerificationCommands(
                    test_cmd="suite", lint_cmd="N/A", e2e_cmd="N/A", worktree_setup_cmd="N/A"
                ),
                "roles": {
                    role: RoleRoutingConfig("fake", role)
                    for role in ("spec_writer", "builder", "auditor")
                },
                "stages": STAGES,
                "budget": BudgetConfig(max_task_tokens=0),
                **config,
            }
        )
        self.reopen()

    def reopen(self) -> None:
        self.store = SqliteTaskStore(self.cfg.db_path)
        self.store.initialize()
        registry = RunnerRegistry()
        registry.register("fake", self)
        self.orch = SddPipelineOrchestrator(
            store=self.store,
            worktree_manager=GitWorktreeManager(self.cfg.worktree_base_dir),
            runner_registry=registry,
            checker=self,
            notifier=self,
        )

    def notify(self, event) -> None:
        self.events.append(event)

    def run(self, req) -> RunResult:
        stage = req.prompt.split("Stage: ", 1)[1].split()[0]
        self.calls.append(stage)
        self.prompts.setdefault(stage, []).append(req.prompt)
        output = "SPEC_DECISION: PROCEED" if stage == "spec" else "done"
        if stage == "build":
            (req.workspace_dir / "app.py").write_text(f"VALUE = {self.calls.count('build')}\n")
        if stage == "code_audit":
            output = self.audits.pop(0) if self.audits else "VERDICT: APPROVED"
        if isinstance(output, RunResult):
            return output
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output=output, input_tokens=5)

    def run_commands(self, workspace_dir, commands, command_config, timeout_sec, extra_env=None):
        code = self.checks.pop(0) if self.checks and "test_cmd" in commands else 0
        name, code = code if isinstance(code, tuple) else ("suite", code)
        item = CommandCheckResult(name, code, "", "boom" if code else "", 0.1, code == 0)
        summary = f"Command `{name}` failed (exit_code={code}):\nboom" if code else None
        return StageCheckReport(not code, (item,), summary)

    def start(self, title: str = "encargo", brief: str | None = None, confirm: bool = False):
        agreement = agree(title, self.cfg, brief=brief) if confirm else None
        self.task_id = self.orch.enqueue_task(
            self.repo, title, self.cfg, context_brief=brief, agreement=agreement
        ).task_id
        return self.go()

    def go(self):
        return self.orch.run_task(self.task_id, self.repo, self.cfg)

    def diagnose(self):
        return self.orch.diagnose_retry(self.task_id, config=self.cfg)

    def resume(self, corrections: int | None = None, **kwargs):
        kwargs.setdefault("pause_id", self.diagnose().pause["id"])
        self.orch.retry_task(
            self.task_id, max_corrections=corrections, config=self.cfg, **kwargs
        )
        return self.go()


INFRA_AUDIT = RunResult(status=RunStatus.ERROR, exit_code=1, output="", error="socket closed")


# CA-9 -----------------------------------------------------------------------------------------

ORDERS = sorted(set(permutations("CCAA")))


@pytest.mark.parametrize("order", ORDERS, ids="".join)
def test_replay_of_32_stops_at_the_second_rejected_audit(tmp_path, order):
    """Five builds, two broken checks and three rejected audits, in every compatible order."""
    history = [*order, "A"]
    lab = Lab(
        tmp_path,
        checks=[1 if item == "C" else 0 for item in history],
        audits=[rejected(finding(f"defect-{n}")) for n in range(3)],
    )
    paused = lab.start()

    assert paused.status == TaskStatus.FAILED
    builds = [n for n, item in enumerate(history, 1) if item == "A"][1]
    assert lab.calls.count("build") == builds < 5
    assert lab.calls.count("code_audit") == 2
    pause = lab.diagnose().pause
    assert (pause["rejections"], pause["limit"]) == (2, 2)
    assert "limit" in pause["reasons"]


@pytest.mark.parametrize(
    "script", [dict(checks=[1]), dict(audits=[rejected(finding("typo"))])], ids=["check", "audit"]
)
def test_task_fixed_at_the_first_correction_is_never_paused(tmp_path, script):
    lab = Lab(tmp_path, **script)
    if "audits" in script:
        lab.audits.append(
            'AUDIT_V1: {"blockers":[],"suggestions":[],"verified":[{"scenario":"read typo",'
            '"location":"app.py:1","observed":"VALUE = 2","evidence":"read typo => 2"}]}\n'
            "VERDICT: APPROVED"
        )
    done = lab.start()
    assert done.status == TaskStatus.COMPLETED, done.error
    assert lab.calls.count("build") == 2
    assert not [s for s in lab.store.list_step_runs(lab.task_id) if s.runner == "review_breaker"]


# CA-1 and CA-2 --------------------------------------------------------------------------------


def test_correction_is_focused_on_the_open_findings(tmp_path):
    lab = Lab(tmp_path, audits=[rejected(finding("overflow"))] * 2)
    lab.start()
    first, second = lab.prompts["build"]
    assert "Correct only" not in first
    assert "Correct only" in second and "observed overflow" in second


def test_count_survives_restart_and_a_retry_after_an_unrelated_stop(tmp_path):
    quota = RunResult(
        status=RunStatus.COOLDOWN, exit_code=1, output="", error="quota exhausted",
        quota_exhausted=True,
    )
    lab = Lab(tmp_path, audits=[rejected(finding("first")), quota, rejected(finding("late"))])
    stopped = lab.start()
    assert stopped.status == TaskStatus.FAILED and lab.diagnose().pause is None
    lab.reopen()
    lab.orch.retry_task(
        lab.task_id,
        target_stage="code_audit",
        role_overrides={"auditor": RoleRoutingConfig("fake", "other")},
        config=lab.cfg,
    )
    paused = lab.go()
    assert paused.status == TaskStatus.FAILED
    assert lab.diagnose().pause["rejections"] == 2
    assert lab.calls.count("build") == 2


def test_reviewing_the_same_candidate_again_is_not_another_cycle(tmp_path):
    lab = Lab(tmp_path, audits=[rejected(finding("same"))] * 3)
    lab.start()
    lab.resume(target_stage="code_audit")
    assert lab.calls[-1] == "code_audit" and lab.calls.count("build") == 2
    assert lab.diagnose().pause["rejections"] == 2


# CA-3 -----------------------------------------------------------------------------------------


def test_extended_cap_continues_only_while_evidence_shows_progress(tmp_path):
    lab = Lab(
        tmp_path,
        audits=[
            rejected(finding("a"), finding("b")),
            rejected(finding("b")),
            rejected(finding("c"), fixed={"b": 3, "a": 3}),
            rejected(finding("d"), fixed={"c": 4}),
        ],
    )
    lab.start()
    paused = lab.resume(2)
    assert paused.status == TaskStatus.FAILED
    assert lab.calls.count("build") == 4
    assert lab.diagnose().pause["reasons"] == ["limit"]


@pytest.mark.parametrize(
    "last, reason",
    [
        (rejected(finding("a")), "no_progress"),
        # Rewording creates another ID, but the original scenario remains unverified.
        (rejected(dict(finding("a"), cause="renamed", scenario="look at a")), "no_progress"),
        # Fewer findings without evidence for the missing one.
        (rejected(finding("b")), "no_progress"),
        ("1. Sigue fallando.\nVERDICT: REQUEST_CHANGES", None),
        (rejected(finding("z", "CRITICAL"), fixed={"a": 3, "b": 3}), "new_critical"),
    ],
    ids=["same", "reworded", "fewer", "legacy", "critical"],
)
def test_extended_cap_still_stops_early(tmp_path, last, reason):
    lab = Lab(tmp_path, audits=[rejected(finding("a"), finding("b"))] * 2 + [last])
    lab.start()
    paused = lab.resume(5)
    assert paused.status == TaskStatus.FAILED
    assert lab.calls.count("build") == 3
    if reason:
        assert lab.diagnose().pause["reasons"] == [reason]


def test_check_that_keeps_failing_pauses_naming_what_fails(tmp_path):
    lab = Lab(tmp_path, checks=[1] * 9)
    original = lab.run_commands

    @wraps(original)
    def named(*args, **kwargs):
        report = original(*args, **kwargs)
        text = f"{report.failure_summary}\nFAILED t.py::a - boom\nFAILED t.py::b - boom"
        return report if report.passed else replace(report, failure_summary=text)

    lab.run_commands = named
    paused = lab.start()
    assert lab.calls.count("build") == 3 and "code_audit" not in lab.calls
    assert lab.diagnose().pause["reasons"] == ["checks"]
    assert "Falla t.py::a, t.py::b." in paused.error


@pytest.mark.parametrize("cap", [1, 2, 5])
@pytest.mark.parametrize("script", ["C", "CCA", "A"], ids=["checks", "mixed", "audits"])
def test_the_cap_of_the_operator_counts_every_build(tmp_path, cap, script):
    failing = [1 if item == "C" else 0 for item in script * 20]
    audits = [rejected(finding(f"d{n}"), fixed={f"d{n - 1}": n}) for n in range(40)]
    lab = Lab(tmp_path, checks=failing, audits=audits)
    lab.start()
    for _ in range(2):  # Each pause is a new decision with its own cap.
        before = lab.calls.count("build")
        lab.resume(cap)
        assert 1 <= lab.calls.count("build") - before <= cap
        pause = lab.diagnose().pause
        if script == "C":
            assert lab.calls.count("build") - before == cap and pause["reasons"] == ["cap"]


def test_a_cap_survives_a_restart_and_an_unrelated_retry(tmp_path):
    quota = RunResult(
        status=RunStatus.COOLDOWN, exit_code=1, output="", error="quota exhausted",
        quota_exhausted=True,
    )
    lab = Lab(tmp_path, checks=[1, 1, 1, 0, 1, 1, 1], audits=[quota, rejected(finding("a"))])
    lab.start()
    lab.resume(2)
    assert lab.diagnose().pause is None  # It stopped for the quota after one build.
    lab.reopen()
    lab.orch.retry_task(lab.task_id, target_stage="build", config=lab.cfg)
    lab.go()
    assert lab.calls.count("build") == 5 and lab.diagnose().pause["reasons"] == ["cap"]


def test_checks_that_pass_in_between_start_counting_again(tmp_path):
    audit = [rejected(finding("a")), rejected(finding("b"), fixed={"a": 6})]
    lab = Lab(tmp_path, checks=[1, 1, 0, 1, 1, 0], audits=audit)
    lab.start()
    assert lab.calls.count("build") == 6 and lab.calls.count("code_audit") == 2
    assert lab.diagnose().pause["reasons"] == ["limit"]


# CA-4 -----------------------------------------------------------------------------------------


@pytest.mark.parametrize("cap, builds", [(4, 1), (5, 2)])
def test_unreviewable_correction_is_not_started(tmp_path, cap, builds):
    lab = Lab(
        tmp_path,
        audits=[rejected(finding("a"))] * 2,
        budget=BudgetConfig(max_order_calls=cap, max_month_calls=50, require_call_limits=True),
    )
    paused = lab.start()  # spec + build + audit, then a correction needs build + audit
    assert paused.status == TaskStatus.FAILED
    assert lab.calls.count("build") == builds
    pause = lab.diagnose().pause
    assert ("balance" in pause["reasons"]) and pause["calls_left"] == cap - len(lab.calls)


# CA-5 -----------------------------------------------------------------------------------------


@pytest.mark.parametrize("code", [-1, 125, 127])
def test_broken_check_environment_repeats_only_the_check(tmp_path, code):
    lab = Lab(tmp_path, checks=[code])
    done = lab.start()
    assert done.status == TaskStatus.COMPLETED, done.error
    assert lab.calls == ["spec", "build", "code_audit"]


def test_unreachable_auditor_repeats_only_the_audit_and_does_not_use_the_correction(tmp_path):
    lab = Lab(tmp_path, audits=[INFRA_AUDIT, rejected(finding("a")), INFRA_AUDIT])
    lab.start()
    assert lab.calls == ["spec", "build", *["code_audit"] * 2, "build", *["code_audit"] * 2]


@pytest.mark.parametrize(
    "script, stage",
    [(dict(checks=[127] * 9), "check"), (dict(audits=[INFRA_AUDIT] * 9), "code_audit")],
)
def test_persistent_infrastructure_failure_is_bounded_and_recommends_the_same_stage(
    tmp_path, script, stage
):
    lab = Lab(tmp_path, **script)
    failed = lab.start()
    assert failed.status == TaskStatus.FAILED and failed.current_stage == stage
    assert lab.calls.count("build") == 1
    assert lab.calls.count("code_audit") in {0, 3}
    diag = lab.diagnose()
    assert diag.pause is None and diag.recommended_stage == stage


# CA-6 and CA-7 --------------------------------------------------------------------------------


def paused_lab(tmp_path, **config) -> Lab:
    lab = Lab(tmp_path, audits=[rejected(finding("a"))] * 9, **config)
    lab.start()
    return lab


def test_pause_keeps_the_work_and_offers_every_way_out(tmp_path):
    lab = Lab(tmp_path, audits=[rejected(finding("a"))] * 2)
    lab.task_id = lab.orch.enqueue_task(lab.repo, "encargo", lab.cfg).task_id
    child = lab.orch.enqueue_task(lab.repo, "hija", lab.cfg, depends_on_task_id=lab.task_id)
    paused = lab.go()

    assert (Path(paused.worktree_path) / "app.py").read_text() == "VALUE = 2\n"
    assert paused.base_ref and paused.branch_name and paused.total_input_tokens == 25
    assert lab.store.get_task(child.task_id).status == TaskStatus.QUEUED
    diag = lab.diagnose()
    pause = diag.pause
    assert [o["id"] for o in pause["options"]] == [
        "continue", "split", "change_model", "park", "rescue",
    ]
    report = lab.store.list_audit_reports(lab.task_id)[-1]
    assert pause["revision"] == report["revision"]
    assert pause["audit_step"] == report["step_id"]
    assert diag.total_tokens == 25 and diag.can_retry
    assert "Pendientes: 1" in pause["detail"]
    event = lab.events[-1]
    assert event.event_type == "task_review_paused" and "pausa" in event.message.lower()


def test_one_decision_resumes_once_and_old_buttons_are_refused(tmp_path):
    lab = paused_lab(tmp_path)
    first = lab.diagnose().pause["id"]
    with pytest.raises(InvalidStateTransitionError, match=str(first)):
        lab.orch.retry_task(lab.task_id, config=lab.cfg)
    lab.orch.retry_task(lab.task_id, pause_id=first, max_corrections=2, config=lab.cfg)
    with pytest.raises(InvalidStateTransitionError):
        lab.orch.retry_task(lab.task_id, pause_id=first, config=lab.cfg)
    lab.go()
    second = lab.diagnose().pause["id"]
    assert second != first
    calls = len(lab.calls)
    with pytest.raises(InvalidStateTransitionError, match=str(second)):
        lab.orch.retry_task(lab.task_id, pause_id=first, config=lab.cfg)
    assert len(lab.calls) == calls
    decisions = [
        s for s in lab.store.list_step_runs(lab.task_id)
        if s.runner == "human_governance" and s.status == "retry"
    ]
    assert len(decisions) == 1 and "tope=2" in decisions[0].summary
    assert lab.diagnose().retry_history[-1]["pause_id"] == first


@pytest.mark.parametrize("cap", [0, -1, 6, True, 1.5])
def test_invalid_cap_is_refused_without_resuming(tmp_path, cap):
    lab = paused_lab(tmp_path)
    with pytest.raises(ValueError, match="correcciones"):
        lab.orch.retry_task(
            lab.task_id, pause_id=lab.diagnose().pause["id"], max_corrections=cap, config=lab.cfg
        )
    assert lab.store.get_task(lab.task_id).status == TaskStatus.FAILED


def test_default_decision_allows_exactly_one_more_build(tmp_path):
    lab = paused_lab(tmp_path)
    lab.resume()
    assert lab.calls.count("build") == 3


def test_parked_pause_keeps_its_number_and_rescue_needs_no_agent(tmp_path):
    lab = paused_lab(tmp_path)
    before, calls = lab.diagnose().pause, len(lab.calls)
    lab.orch.park_task(lab.task_id, reason="Dividir en Discovery")
    parked = lab.diagnose()
    assert parked.parked and parked.pause == before
    sha = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=lab.repo, capture_output=True, text=True, check=True
    ).stdout.strip()
    done = lab.orch.resolve_task_manually(lab.task_id, commit_ref=sha, prune_worktree=False)
    assert done.status == TaskStatus.COMPLETED and len(lab.calls) == calls


# CA-8 -----------------------------------------------------------------------------------------


def test_pause_cannot_be_approved_nor_skip_the_rejecting_review(tmp_path):
    lab = paused_lab(tmp_path)
    for merge in (None, True, False):
        with pytest.raises(InvalidStateTransitionError):
            lab.orch.approve_task(lab.task_id, merge=merge, config=lab.cfg)
    with pytest.raises(ValueError, match="revisión"):
        lab.resume(target_stage="risk_gate")
    assert lab.store.get_task(lab.task_id).status == TaskStatus.FAILED


def permissive(lab: Lab, monkeypatch) -> list:
    """Allow every automatic merge except what the review history forbids."""
    start = lab.start
    lab.start = lambda: start(brief=TERMS, confirm=True)
    lab.cfg = replace(
        lab.cfg, risk_policy=replace(lab.cfg.risk_policy, auto_merge_low_risk=True)
    )
    monkeypatch.setattr(
        lab.orch,
        "_evaluate_task_merge_governance",
        lambda **_: (MergeGovernanceEvaluation("consumer", False, True, False, True, "a/b"), None),
    )
    seen, original = [], lab.orch._finalize_completed

    def spy(*args, **kwargs):
        seen.append(kwargs.get("auto_merge"))
        return original(*args, **kwargs)

    monkeypatch.setattr(lab.orch, "_finalize_completed", spy)
    return seen


def test_approved_low_risk_candidate_keeps_its_automatic_merge(tmp_path, monkeypatch):
    lab = Lab(tmp_path)
    seen = permissive(lab, monkeypatch)
    lab.start()
    assert seen == [True]


def test_disputed_candidate_is_never_merged_automatically(tmp_path, monkeypatch):
    scenario = AcceptanceScenario("ok", "Funciona", "suite", "")
    lab = Lab(
        tmp_path,
        audits=[rejected(finding("a"))] * 9,
        acceptance=AcceptanceConfig("enforce", (scenario,)),
    )
    seen = permissive(lab, monkeypatch)
    assert lab.start().status == TaskStatus.AWAITING_APPROVAL
    lab.orch.approve_task(lab.task_id, config=lab.cfg)
    assert lab.go().status == TaskStatus.COMPLETED
    assert seen == [False]


def test_skipping_an_unanswered_audit_never_merges_automatically(tmp_path, monkeypatch):
    lab = Lab(tmp_path, audits=[INFRA_AUDIT] * 9)
    seen = permissive(lab, monkeypatch)
    assert lab.start().status == TaskStatus.FAILED
    lab.orch.retry_task(lab.task_id, target_stage="risk_gate", config=lab.cfg)
    assert lab.go().status == TaskStatus.COMPLETED
    assert seen == [False]


def test_skipping_rejected_checks_never_merges_automatically(tmp_path, monkeypatch):
    lab = Lab(tmp_path, checks=[1] * 9)
    seen = permissive(lab, monkeypatch)
    lab.start()
    lab.orch.retry_task(lab.task_id, pause_id=lab.diagnose().pause["id"], config=lab.cfg)
    lab.orch.cancel_task(lab.task_id, reason="dejarlo")
    lab.orch.retry_task(lab.task_id, target_stage="risk_gate", config=lab.cfg)
    lab.go()
    assert seen == [False]


def test_approval_of_an_earlier_build_never_covers_the_next_one(tmp_path):
    lab = Lab(tmp_path)
    lab.start()
    assert not reviews_block_merge(lab.store.list_step_runs(lab.task_id), STAGES)
    lab.store.record_step_run(
        lab.task_id,
        StepRunInput(stage_id="build", role="builder", runner="fake", status="success"),
    )
    assert reviews_block_merge(lab.store.list_step_runs(lab.task_id), STAGES)


@pytest.mark.parametrize(("reviewed", "allowed"), [(True, True), (False, False)])
def test_delivery_only_retry_keeps_the_same_veto(tmp_path, monkeypatch, reviewed, allowed):
    lab = Lab(tmp_path)
    seen = permissive(lab, monkeypatch)
    original = lab.orch._finalize_completed

    def undelivered(task_id, *args, **kwargs):
        monkeypatch.setattr(lab.orch, "_finalize_completed", original)
        return lab.orch._fail_task(
            task_id, current_stage="risk_gate", error="PR delivery failed: push rejected"
        )

    monkeypatch.setattr(lab.orch, "_finalize_completed", undelivered)
    assert lab.start().status == TaskStatus.FAILED
    if not reviewed:
        lab.store.record_step_run(
            lab.task_id,
            StepRunInput(
                stage_id="code_audit", role="auditor", runner="fake", status="failure", exit_code=1
            ),
        )
    lab.orch.retry_task(lab.task_id, target_stage="delivery", config=lab.cfg)
    lab.go()
    assert seen == [allowed]


@pytest.mark.parametrize("order", ["retry", "feedback"])
def test_build_lost_with_its_worker_is_never_merged_automatically(tmp_path, monkeypatch, order):
    lab = Lab(tmp_path)
    seen = permissive(lab, monkeypatch)
    original, agent = lab.orch._finalize_completed, lab.run

    def undelivered(task_id, *args, **kwargs):
        monkeypatch.setattr(lab.orch, "_finalize_completed", original)
        return lab.orch._fail_task(
            task_id, current_stage="risk_gate", error="PR delivery failed: push rejected"
        )

    def killed(req):
        result = agent(req)
        if lab.calls.count("build") == 2:
            raise SystemExit("killed")
        return result

    monkeypatch.setattr(lab.orch, "_finalize_completed", undelivered)
    lab.start()
    lab.run = killed
    if order == "retry":
        lab.orch.retry_task(lab.task_id, target_stage="build", config=lab.cfg)
        with pytest.raises(SystemExit):
            lab.go()
        lab.store.recover_stale_running_tasks()
    else:
        lab.store.record_step_run(
            lab.task_id,
            StepRunInput(stage_id="risk_gate", runner="human_governance", status="feedback"),
        )
    if lab.store.get_task(lab.task_id).status != TaskStatus.FAILED:
        lab.orch.cancel_task(lab.task_id, reason="dejarlo")
    lab.orch.retry_task(lab.task_id, target_stage="risk_gate", config=lab.cfg)
    lab.go()
    assert seen == [False]


def test_review_skipped_as_passive_still_allows_the_merge(tmp_path):
    lab = Lab(tmp_path)
    lab.start()
    lab.store.record_step_run(
        lab.task_id,
        StepRunInput(
            stage_id="code_audit", role="auditor", runner="rdd_gate", status="skipped_passive"
        ),
    )
    assert not reviews_block_merge(lab.store.list_step_runs(lab.task_id), STAGES)


def test_pause_stays_readable_when_the_workflow_cannot_be_resolved(tmp_path):
    def odd(self, req):
        stage = req.prompt.split("Stage: ", 1)[1].split()[0]
        self.calls.append(stage)
        output = {"explore": "SPEC_DECISION: PROCEED", "review": rejected(finding("a"))}
        if stage == "implement":
            (req.workspace_dir / "app.py").write_text(f"VALUE = {len(self.calls)}\n")
        return RunResult(RunStatus.SUCCESS, 0, output.get(stage, "done"))

    lab = Lab(tmp_path)
    lab.orch._workflow_loader = FileWorkflowLoader()
    lab.run = odd.__get__(lab)
    lab.task_id = lab.orch.enqueue_task(lab.repo, "x", lab.cfg, workflow_name="odd").task_id
    assert lab.go().current_stage == "review"
    healthy = lab.diagnose()
    assert healthy.pause["stage"] == "review" and healthy.can_retry

    lost = lab.orch.diagnose_retry(
        lab.task_id, config=replace(lab.cfg, active_preset="retirado")
    )
    assert lost.pause["id"] == healthy.pause["id"]
    assert not lost.integrity.workflow_available and not lost.can_retry


def test_pause_whose_review_was_disabled_only_offers_building_again(tmp_path):
    lab = paused_lab(tmp_path)
    lab.cfg = replace(
        lab.cfg,
        stages=tuple(replace(s, enabled=s.id != "code_audit") for s in lab.cfg.stages),
    )
    diagnosis = lab.diagnose()
    assert {option.stage_id for option in diagnosis.target_options} <= {"spec", "build"}
    assert diagnosis.recommended_stage == "build"
    with pytest.raises(ValueError, match="saltarse"):
        lab.resume(target_stage="check")


def test_extended_cap_does_not_pay_for_endless_reviews_of_one_build(tmp_path):
    lab = Lab(tmp_path, checks=[1, 1, 1], audits=[rejected(finding("a"))] * 30)
    lab.start()
    assert lab.calls.count("code_audit") == 0
    lab.cfg = replace(
        lab.cfg,
        stages=tuple(
            replace(s, on_failure_goto="check") if s.id == "code_audit" else s
            for s in lab.cfg.stages
        ),
    )
    stopped = lab.resume(5)
    limit = next(s.max_retries for s in lab.cfg.stages if s.id == "code_audit")
    assert stopped.status == TaskStatus.FAILED
    assert 1 < lab.calls.count("code_audit") <= limit + 1


def test_focus_reaches_corrections_after_checks_and_keeps_operator_notes(tmp_path):
    lab = Lab(tmp_path, checks=[1, 1, 1])
    lab.start()
    first, second, _ = lab.prompts["build"]
    assert "Correct only" not in first and "Correct only" in second
    lab.resume(note="Añade también el caso vacío")
    last = lab.prompts["build"][-1]
    assert last.index("Añade también el caso vacío") < last.index("follow any operator instruction")


@pytest.mark.parametrize("status", [RunStatus.TIMEOUT, RunStatus.COOLDOWN])
def test_first_build_after_an_interruption_is_not_told_to_only_correct(tmp_path, status):
    lab = Lab(tmp_path)
    agent = lab.run

    def interrupted(req):
        result = agent(req)
        if lab.calls == ["spec", "build"]:
            return RunResult(
                status=status, exit_code=1, output="", error="quota exhausted",
                quota_exhausted=status == RunStatus.COOLDOWN,
            )
        return result

    lab.run = interrupted
    assert lab.start().status == TaskStatus.FAILED
    lab.orch.retry_task(lab.task_id, target_stage="build", config=lab.cfg)
    assert lab.go().status == TaskStatus.COMPLETED
    assert not any("Correct only" in prompt for prompt in lab.prompts["build"])


def test_build_of_a_new_plan_is_not_told_to_only_correct(tmp_path):
    lab = Lab(tmp_path, audits=[rejected(finding("a")).replace("REQUEST_CHANGES", "ESCALATE_SPEC")])
    lab.start()
    assert lab.calls[:5] == ["spec", "build", "code_audit", "spec", "build"]
    assert not any("Correct only" in prompt for prompt in lab.prompts["build"])


def test_change_requested_after_an_approval_is_not_a_correction(tmp_path):
    lab = Lab(tmp_path, checks=[1], audits=["VERDICT: APPROVED"])
    lab.start()
    steps = lab.store.list_step_runs(lab.task_id)
    assert not awaits_correction(steps, STAGES)
    rejection = next(i for i, step in enumerate(steps) if step.status == "failure")
    assert awaits_correction(steps[: rejection + 1], STAGES)


def test_unrelated_steps_never_count_as_rejections(tmp_path):
    lab = Lab(tmp_path)
    lab.start()
    for runner, status in (("human_governance", "cancelled"), ("budget_breaker", "failure")):
        lab.store.record_step_run(
            lab.task_id, StepRunInput(stage_id="code_audit", runner=runner, status=status)
        )
    assert count_rejections(lab.store.list_step_runs(lab.task_id), STAGES) == 0


class OddLab(Lab):
    """Lab running the built-in odd workflow with scripted explore, implement and review."""

    def reopen(self) -> None:
        super().reopen()
        self.orch._workflow_loader = FileWorkflowLoader()

    def start(self):
        _add_brain(self)
        self.task_id = self.orch.enqueue_task(
            self.repo, "encargo", self.cfg, workflow_name="odd"
        ).task_id
        return self.go()

    def run(self, req) -> RunResult:
        stage = req.prompt.split("Stage: ", 1)[1].split()[0]
        self.calls.append(stage)
        self.prompts.setdefault(stage, []).append(req.prompt)
        if stage == "explore":
            output = "SPEC_DECISION: PROCEED"
        elif stage == "review":
            output = self.audits.pop(0) if self.audits else "VERDICT: APPROVED"
        else:
            output = "done"
        if stage == "implement":
            (req.workspace_dir / "app.py").write_text(f"VALUE = {self.calls.count('implement')}\n")
        if isinstance(output, RunResult):
            return output
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output=output, input_tokens=5)


def _add_brain(lab: Lab) -> None:
    brain = lab.repo / "docs" / "brain"
    brain.mkdir(parents=True)
    (brain / "handoff.md").write_text("# Handoff\n")
    subprocess.run(["git", "add", "."], cwd=lab.repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "brain"], cwd=lab.repo, check=True, capture_output=True)


def _recovery_scenario(tmp_path: Path, workflow: str, *, reopen: bool) -> dict:
    tmp_path.mkdir(parents=True, exist_ok=True)
    lab = (OddLab if workflow == "odd" else Lab)(
        tmp_path,
        checks=[127],
        audits=[rejected(finding("a"))] * 3,
    )
    paused = lab.start()
    final_stage = "review" if workflow == "odd" else "code_audit"
    builder = "implement" if workflow == "odd" else "build"
    assert paused.status == TaskStatus.FAILED
    pause = lab.diagnose().pause
    assert "limit" in pause["reasons"]
    steps = lab.store.list_step_runs(lab.task_id)
    failures = [r for r in summarize_usage(steps)["attempts"] if r["failure_reason"]]
    assert [r["failure_reason"] for r in failures] == ["infrastructure", "audit", "audit"]
    check = "verify" if workflow == "odd" else "check"
    assert [(s.attempt, s.exit_code) for s in steps if s.stage_id == check] == [
        (1, 127),
        (2, 0),
        (3, 0),
    ]
    assert lab.calls.count(builder) == lab.calls.count(final_stage) == 2
    source = Path(paused.worktree_path) / "app.py"
    assert source.read_text() == "VALUE = 2\n"
    if reopen:
        lab.reopen()
    assert lab.diagnose().pause["id"] == pause["id"]
    calls = len(lab.calls)
    done = lab.resume(target_stage=final_stage)
    assert done.status == TaskStatus.FAILED
    assert lab.diagnose().pause["rejections"] == 2
    assert lab.calls[calls:] == [final_stage]
    assert source.read_text() == "VALUE = 2\n"
    after = lab.store.list_step_runs(lab.task_id)
    assert after[: len(steps)] == steps
    reports = lab.store.list_audit_reports(lab.task_id)
    assert reports[-1]["revision"] == reports[-2]["revision"]
    return dict(
        calls=lab.calls,
        attempts=[(s.stage_id, s.role, s.runner, s.attempt, s.status) for s in after],
    )


@pytest.mark.parametrize("workflow", ["sdd", "odd"])
def test_reopen_preserves_candidate_and_attempts_to_final_review(tmp_path, workflow):
    without = _recovery_scenario(tmp_path / "without", workflow, reopen=False)
    assert _recovery_scenario(tmp_path / "with", workflow, reopen=True) == without


@pytest.mark.parametrize("order", [(125, 1), (1, 125)])
def test_mixed_check_failure_still_judges_the_candidate(tmp_path, order):
    lab = Lab(tmp_path)
    original = lab.run_commands
    mixed = list(order)

    def verify(workspace_dir, commands, command_config, timeout_sec, extra_env=None):
        if not mixed or "test_cmd" not in commands:
            return original(workspace_dir, commands, command_config, timeout_sec, extra_env)
        items = tuple(
            CommandCheckResult(f"cmd-{code}", code, "", "boom", 0.1, False) for code in mixed
        )
        mixed.clear()
        return StageCheckReport(False, items, "Command `cmd-1` failed (exit_code=1): boom")

    lab.run_commands = verify
    done = lab.start()
    assert done.status == TaskStatus.COMPLETED
    assert lab.calls == ["spec", "build", "build", "code_audit"]
    steps = lab.store.list_step_runs(lab.task_id)
    assert count_rejections(steps, STAGES) == 0
    failures = [r for r in summarize_usage(steps)["attempts"] if r["failure_reason"]]
    assert [r["failure_reason"] for r in failures] == ["checks"]


@pytest.mark.parametrize("reopen", [False, True])
@pytest.mark.parametrize(
    "lab_type, stages",
    [(Lab, ["spec", "build", "code_audit"]), (OddLab, ["explore", "implement", "review"])],
)
def test_cut_audit_quotes_quota_but_repeats_only_the_auditor(tmp_path, lab_type, stages, reopen):
    fragment = 'AUDIT_V1: {"blockers": [' + json.dumps(finding("quota exhausted")) + ","
    approval = 'AUDIT_V1: {"blockers":[],"suggestions":[],"verified":[]}\nVERDICT: APPROVED'
    stage = stages[-1]
    lab = lab_type(tmp_path, audits=[fragment, approval])
    assert lab.start().status == TaskStatus.FAILED
    if reopen:
        lab.reopen()
    assert lab.diagnose().recommended_stage == stage
    lab.orch.retry_task(lab.task_id, target_stage=stage, config=lab.cfg)
    done = lab.go()
    assert done.status == TaskStatus.COMPLETED
    assert lab.calls == [*stages, stage] + (["consolidate"] if lab_type is OddLab else [])
    steps = lab.store.list_step_runs(lab.task_id)
    assert (
        count_rejections(
            steps, STAGES if lab_type is Lab else FileWorkflowLoader().load("odd").stages
        )
        == 0
    )
    reviews = [r for r in summarize_usage(steps)["attempts"] if r["stage_id"] == stage]
    first, last = reviews
    assert first["failure_reason"] == "protocol" and first["quota"] == "none"
    assert last["repeat_reason"] == "protocol" and last["status"] == "success"
    interrupted, final = lab.store.list_audit_reports(lab.task_id)
    assert interrupted["revision"] == final["revision"]
    assert interrupted["verdict"] == "INCONCLUSIVE" and final["verdict"] == "APPROVED"


@pytest.mark.parametrize("reopen", [False, True])
@pytest.mark.parametrize("lab_type", [Lab, OddLab])
def test_exhausted_balance_survives_retry_without_a_new_call(tmp_path, lab_type, reopen):
    lab = lab_type(
        tmp_path,
        audits=[rejected(finding("a"))],
        budget=BudgetConfig(max_order_calls=3, max_month_calls=50, require_call_limits=True),
    )
    paused = lab.start()
    assert paused.status == TaskStatus.FAILED
    calls = list(lab.calls)
    assert len(calls) == 3
    if reopen:
        lab.reopen()
    pause = lab.diagnose().pause
    assert "balance" in pause["reasons"] and pause["calls_left"] == 0
    assert lab.resume(1).status == TaskStatus.FAILED
    assert lab.calls == calls
    assert (Path(paused.worktree_path) / "app.py").read_text() == "VALUE = 1\n"
