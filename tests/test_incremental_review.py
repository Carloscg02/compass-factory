"""Spec 44: review what a correction changed and audit the final candidate. No inference."""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest
from test_order_contract import (
    ORDER,
    UNAUDITED,
    head,
    identified,
    reviewed_revision,
    rules_of,
    with_delivery,
    with_remote,
)
from test_review_breaker import STAGES, Lab, finding, permissive, rejected

from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.workflow_loader import FileWorkflowLoader
from compass_factory.core.fsm import DEFAULT_PIPELINE_STAGES
from compass_factory.core.incremental_review import (
    MAX_AFFECTED,
    ReviewDelta,
    affected_files,
    format_plan,
    plan_review,
    uncovered,
)
from compass_factory.core.merge_governance import MergeAuthorizationError
from compass_factory.core.models import (
    AcceptanceConfig,
    AcceptanceScenario,
    BudgetConfig,
    DeliveryConfig,
    PrDeliveryResult,
    RiskPolicyConfig,
    RoleRoutingConfig,
    RunResult,
    RunStatus,
    StepRunInput,
    TaskStatus,
)
from compass_factory.ports.pr_delivery import PrDeliveryError
from compass_factory.ports.worktree_manager import WorktreeError

HIGH = RiskPolicyConfig(protected_paths=("app.py",))
QUOTA = RunResult(
    status=RunStatus.COOLDOWN, exit_code=1, output="", error="429", retry_after_sec=1
)


def git(repo: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True)
    return done.stdout.strip()


def approved(value: int) -> str:
    """Approval with the evidence that closes finding `a`."""
    proof = dict(
        scenario="read a", location="app.py:1",
        observed=f"VALUE = {value}", evidence=f"read a => {value}",
    )
    body = dict(blockers=[], suggestions=[], verified=[proof])
    return f"AUDIT_V1: {json.dumps(body)}\nVERDICT: APPROVED"


class FullLab(Lab):
    """Adds a consolidation that writes files after the audit."""

    def __init__(self, tmp_path: Path, *, writes: dict[str, str] | None = None, **config) -> None:
        config.setdefault("stages", DEFAULT_PIPELINE_STAGES)
        super().__init__(tmp_path, **config)
        self.writes = writes or {}

    def run(self, req) -> RunResult:
        result = super().run(req)
        if self.calls[-1] == "consolidate":
            for name, text in self.writes.items():
                path = req.workspace_dir / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
        return result

    def scopes(self) -> list[dict]:
        return [report["scope"] for report in self.store.list_audit_reports(self.task_id)]


# CA-1 -----------------------------------------------------------------------------------------


def test_recorded_candidate_sees_every_change_and_touches_nothing(tmp_path):
    lab = Lab(tmp_path)
    repo, manager = lab.repo, GitWorktreeManager(tmp_path / "wt")
    (repo / ".gitignore").write_text("*.log\n")
    (repo / "old.py").write_text("OLD = 1\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "files")
    before = manager.snapshot_tree(repo)
    (repo / "app.py").write_text("VALUE = 7\n")
    (repo / "old.py").unlink()
    (repo / "nuevo módulo.py").write_text("A = 1\nB = 2\n")
    (repo / "noise.log").write_text("ignored\n")
    status, head = git(repo, "status", "--porcelain"), git(repo, "rev-parse", "HEAD")
    after = manager.snapshot_tree(repo)
    assert (git(repo, "status", "--porcelain"), git(repo, "rev-parse", "HEAD")) == (status, head)
    delta = manager.tree_delta(repo, before, after)
    assert delta.files == ("app.py", "nuevo módulo.py", "old.py")
    assert delta.lines == 2 + 2 + 1
    assert "+VALUE = 7" in delta.patch and "-OLD = 1" in delta.patch and "+B = 2" in delta.patch
    manager.commit_changes(repo, "same content")
    assert manager.snapshot_tree(repo) == after
    assert manager.tree_delta(repo, after, after) == ReviewDelta((), 0, "")
    with pytest.raises(WorktreeError):
        manager.tree_delta(repo, "0" * 40, after)


def test_change_made_in_the_same_instant_as_the_index_is_not_missed(tmp_path):
    lab = Lab(tmp_path)
    repo, manager = lab.repo, GitWorktreeManager(tmp_path / "wt")
    git(repo, "config", "core.trustctime", "false")
    file, index = repo / "app.py", repo / ".git" / "index"
    os.utime(file, ns=(10**18, 10**18))
    git(repo, "update-index", "--refresh")
    before = manager.snapshot_tree(repo)
    file.write_text("VALUE = 8\n")  # Same size and time, as two writes in one clock tick.
    os.utime(file, ns=(10**18, 10**18))
    os.utime(index, ns=(10**18, 10**18))
    assert manager.tree_delta(repo, before, manager.snapshot_tree(repo)).files == ("app.py",)


def test_files_taken_as_is_from_upstream_are_not_a_change_of_the_candidate(tmp_path):
    lab = Lab(tmp_path)
    repo, manager = lab.repo, GitWorktreeManager(tmp_path / "wt")
    audited = manager.snapshot_tree(repo)
    git(repo, "checkout", "-qb", "upstream")
    (repo / "other.py").write_text("OTHER = 1\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "other")
    merged = manager.snapshot_tree(repo)
    assert manager.tree_delta(repo, audited, merged).files == ("other.py",)
    synced = (audited, "upstream")
    assert manager.tree_delta(repo, audited, merged, synced=synced).files == ()
    (repo / "app.py").write_text("VALUE = 5\n")
    both = manager.snapshot_tree(repo)
    assert manager.tree_delta(repo, audited, both, synced=synced).files == ("app.py",)
    assert manager.tree_delta(repo, audited, both, synced=(audited, "missing")).files == (
        "app.py", "other.py",
    )
    # Losing its own change also leaves the file as it is upstream.
    assert manager.tree_delta(repo, both, merged, synced=synced).files == ("app.py",)


def test_moved_submodule_is_a_change_whatever_git_is_configured_to_ignore(tmp_path):
    lab = Lab(tmp_path)
    repo, manager = lab.repo, GitWorktreeManager(tmp_path / "wt")
    trees = []
    for commit in ("1" * 40, "2" * 40):
        git(repo, "update-index", "--add", "--cacheinfo", f"160000,{commit},lib")
        trees.append(git(repo, "write-tree"))
    git(repo, "config", "diff.ignoreSubmodules", "all")
    assert manager.tree_delta(repo, *trees).files == ("lib",)


def test_correction_is_reviewed_with_its_change_its_users_and_open_findings(tmp_path):
    lab = Lab(tmp_path, audits=[rejected(finding("a"))])
    (lab.repo / "client.py").write_text("from app import VALUE\n")
    (lab.repo / "alone.py").write_text("happy = 1\n")
    git(lab.repo, "add", ".")
    git(lab.repo, "commit", "-qm", "client")
    lab.start()
    first, second = lab.prompts["code_audit"][:2]
    assert "Review mode" not in first
    assert "Review mode: INCREMENTAL" in second
    assert "-VALUE = 1" in second and "+VALUE = 2" in second
    assert "Affected files (they use what changed): client.py\n" in second
    assert "read a" in second and "alone.py" not in second
    full, partial = [r["scope"] for r in lab.store.list_audit_reports(lab.task_id)]
    assert (full["mode"], partial["mode"]) == ("full", "incremental")
    assert partial["files"] == ["app.py"]


# CA-2 y CA-3 ----------------------------------------------------------------------------------


def previous(**changes) -> dict:
    scope = dict(mode="full", tree="t", inputs="same", files=["app.py", "web/a.ts"], lines=9)
    return dict(verdict="REQUEST_CHANGES", open=[{"id": "a"}], step_id=1, scope=scope) | changes


def delta(*files: str) -> ReviewDelta:
    return ReviewDelta(files, 2, "patch")


def test_local_correction_is_incremental():
    plan = plan_review(previous(), delta("app.py", "tests/test_app.py"), {}, inputs="same")
    assert (plan.mode, plan.lines) == ("incremental", 2)


@pytest.mark.parametrize(
    ("report", "change", "options", "reason"),
    [
        (None, delta("app.py"), {}, "primera"),
        (previous(scope=None), delta("app.py"), {}, "reutilizable"),
        (previous(verdict="INCONCLUSIVE"), delta("app.py"), {}, "reutilizable"),
        (previous(open=[]), delta("app.py"), {}, "hallazgos"),
        (previous(legacy=True), delta("app.py"), {}, "hallazgos"),
        (previous(), None, {}, "calcular"),
        (previous(), delta("app.py"), {"inputs": "other"}, "contrato"),
        (previous(), delta("app.py"), {"auditor": "other"}, "Auditor"),
        (previous(), delta("app.py"), {"amended": True}, "instrucciones"),
        (previous(), delta("app.py"), {"needs_final": True}, "alto riesgo"),
        (previous(), delta("new.py"), {}, "alcance: new.py"),
        *[
            (previous(), delta("app.py", name), {}, f"verificador: {name}")
            for name in (
                "tests/conftest.py", ".github/workflows/ci.yml", "factory.yaml", "AGENTS.md",
                "web/playwright.config.ts", "evals/case.json",
            )
        ],
        *[
            (previous(), delta("app.py", name), {}, f"dependencia: {name}")
            for name in ("pyproject.toml", "web/package-lock.json", "requirements-dev.txt")
        ],
    ],
)
def test_review_is_complete_when_the_earlier_one_cannot_be_reused(report, change, options, reason):
    plan = plan_review(report, change, {}, **{"inputs": "same", **options})
    assert plan.mode == "full" and reason in plan.reason


def test_widely_used_correction_is_reviewed_completely():
    users = {f"m{n}.py": b"import app" for n in range(MAX_AFFECTED + 1)}
    assert plan_review(previous(), delta("app.py"), users, inputs="same").mode == "full"
    users.popitem()
    assert plan_review(previous(), delta("app.py"), users, inputs="same").mode == "incremental"


def test_affected_files_are_found_by_name_and_not_by_fragment():
    contents = {
        "app.py": b"",
        "client.py": b"from app import VALUE",
        "happy.py": b"happy = app_name",
        "docs/app.md": b"app",
        "web/use.ts": b"import { x } from './widget'",
    }
    assert affected_files(["app.py"], contents) == ("client.py",)
    assert affected_files(["web/widget/index.ts"], contents) == ("web/use.ts",)
    assert affected_files(["tests/test_app.py"], contents) == ()


def test_long_correction_says_it_was_cut():
    text = format_plan(
        plan_review(
            previous(), ReviewDelta(("app.py",), 2, "x" * 20_000), {}, inputs="same"
        ),
        base_ref="base",
    )
    assert "patch truncated" in text and len(text) < 14_000


@pytest.mark.parametrize("order", ["note", "policy"])
def test_new_instructions_or_policy_make_the_next_review_complete(tmp_path, order):
    lab = FullLab(tmp_path, audits=[rejected(finding("a")), rejected(finding("a"))], stages=STAGES)
    assert lab.start().status == TaskStatus.FAILED
    if order == "policy":
        lab.cfg = replace(
            lab.cfg, commands=replace(lab.cfg.commands, lint_cmd="another check")
        )
    lab.resume(corrections=1, note="usa otra API" if order == "note" else None)
    assert [scope["mode"] for scope in lab.scopes()] == ["full", "incremental", "full"]


@pytest.mark.parametrize("merges", [False, True])
def test_plain_continuation_keeps_reviewing_the_correction(tmp_path, merges):
    lab = FullLab(tmp_path, audits=[rejected(finding("a")), rejected(finding("a"))], stages=STAGES)
    lab.start()
    # Whether it may merge alone says nothing about what was reviewed.
    lab.cfg = replace(
        lab.cfg, risk_policy=replace(lab.cfg.risk_policy, auto_merge_low_risk=merges)
    )
    lab.resume(corrections=1)
    assert [scope["mode"] for scope in lab.scopes()] == ["full", "incremental", "incremental"]


# CA-4 y CA-5 ----------------------------------------------------------------------------------


def test_high_risk_correction_pays_for_one_complete_audit_and_no_more(tmp_path):
    audits = [rejected(finding("a")), approved(2)]
    lab = FullLab(tmp_path, audits=audits, risk_policy=HIGH, stages=STAGES)
    assert lab.start().status == TaskStatus.AWAITING_APPROVAL
    assert lab.calls.count("code_audit") == 2
    assert [scope["mode"] for scope in lab.scopes()] == ["full", "full"]
    assert "Review mode: FULL" in lab.prompts["code_audit"][1]


def test_odd_declared_risk_survives_correction_and_requires_full_audit(tmp_path):
    profile = FileWorkflowLoader().load("odd")
    lab = FullLab(tmp_path, stages=profile.stages, workflow="odd")

    def run(req):
        stage = req.prompt.split("Stage: ", 1)[1].split()[0]
        lab.calls.append(stage)
        output = "SPEC_DECISION: PROCEED"
        if stage == "implement":
            attempt = lab.calls.count("implement")
            (req.workspace_dir / "app.py").write_text(f"VALUE = {attempt}\n")
            output = "Risk: item 3 (shared parser)" if attempt == 1 else "Risk: none"
        elif stage == "review":
            output = rejected(finding("a")) if lab.calls.count("review") == 1 else approved(2)
        return RunResult(RunStatus.SUCCESS, 0, output)

    lab.run = run
    result = lab.start()
    assert (result.status, result.current_stage) == (TaskStatus.AWAITING_APPROVAL, "risk_gate")
    assert [scope["mode"] for scope in lab.scopes()] == ["full", "full"]


def test_documents_of_the_consolidation_keep_the_audit_valid(tmp_path):
    lab = FullLab(tmp_path, writes={"docs/brain/handoff.md": "hecho\n"}, risk_policy=HIGH)
    assert lab.start().status == TaskStatus.AWAITING_APPROVAL
    assert lab.calls.count("code_audit") == 1


@pytest.mark.parametrize("name", ["app.py", "extra.py", "docs/brain/architecture.md"])
def test_candidate_changed_after_its_audit_is_checked_and_audited_again(tmp_path, name):
    lab = FullLab(tmp_path, writes={name: "VALUE = 99\n"}, risk_policy=HIGH)
    assert lab.start().status == TaskStatus.AWAITING_APPROVAL
    assert lab.calls == ["spec", "build", "code_audit", "consolidate", "code_audit"]
    steps = lab.store.list_step_runs(lab.task_id)
    assert [s.stage_id for s in steps if s.runner == "subprocess_checker"] == ["check"] * 2
    marker = next(s for s in steps if s.runner == "final_audit")
    assert marker.status == "requested" and name in marker.summary


def test_agent_cannot_hide_a_later_change_by_moving_the_remote_reference(tmp_path):
    delivery = DeliveryConfig(base_branch="main")
    lab = FullLab(
        tmp_path, writes={"extra.py": "X = 1\n"}, risk_policy=HIGH, delivery=delivery
    )
    agent = lab.run

    def hides(req):
        result = agent(req)
        if lab.calls[-1] == "consolidate":
            git(req.workspace_dir, "add", ".")
            git(req.workspace_dir, "commit", "-qm", "x")
            git(req.workspace_dir, "update-ref", "refs/remotes/origin/main", "HEAD")
        return result

    lab.run = hides
    assert lab.start().status == TaskStatus.AWAITING_APPROVAL
    assert lab.calls.count("code_audit") == 2


def test_risk_that_appears_after_a_partial_review_requires_the_complete_one(tmp_path):
    lab = FullLab(
        tmp_path,
        audits=[rejected(finding("a")), approved(2), approved(2)],
        writes={"docs/brain/notes.md": "x\n" * 30},
        risk_policy=RiskPolicyConfig(protected_paths=(), max_diff_lines=20),
    )
    lab.start()
    assert [scope["mode"] for scope in lab.scopes()] == ["full", "incremental", "full"]


def test_new_critical_in_the_final_audit_blocks_and_goes_back_to_the_builder(tmp_path):
    lab = FullLab(
        tmp_path,
        audits=["VERDICT: APPROVED", rejected(finding("cross", "CRITICAL"))],
        writes={"extra.py": "X = 1\n"},
        risk_policy=HIGH,
    )
    lab.start()
    assert lab.calls[:6] == ["spec", "build", "code_audit", "consolidate", "code_audit", "build"]


def test_candidate_that_cannot_be_recorded_stops_instead_of_looping(tmp_path, monkeypatch):
    def broken(*_args):
        raise WorktreeError("no space")

    monkeypatch.setattr(GitWorktreeManager, "snapshot_tree", broken)
    lab = FullLab(tmp_path, risk_policy=HIGH)
    stopped = lab.start()
    assert stopped.status == TaskStatus.FAILED and stopped.current_stage == "code_audit"
    assert "Entrega detenida" in stopped.error
    assert lab.calls.count("code_audit") == 2


def test_skipping_to_delivery_does_not_avoid_the_final_audit(tmp_path):
    broken = RunResult(status=RunStatus.ERROR, exit_code=1, output="", error="socket closed")
    lab = FullLab(tmp_path, audits=[broken] * 3, risk_policy=HIGH, stages=STAGES)
    assert lab.start().status == TaskStatus.FAILED
    paid = lab.calls.count("code_audit")
    lab.orch.retry_task(lab.task_id, target_stage="risk_gate", config=lab.cfg)
    assert lab.go().status == TaskStatus.AWAITING_APPROVAL
    assert lab.calls.count("code_audit") == paid + 1


def test_person_who_accepts_a_disputed_candidate_is_not_asked_forever(tmp_path):
    scenario = AcceptanceScenario("ok", "Funciona", "suite", "")
    lab = FullLab(
        tmp_path,
        audits=[rejected(finding("a"))] * 9,
        acceptance=AcceptanceConfig("enforce", (scenario,)),
        risk_policy=HIGH,
        stages=STAGES,
    )
    assert lab.start().status == TaskStatus.AWAITING_APPROVAL
    paid = lab.calls.count("code_audit")
    lab.orch.approve_task(lab.task_id, config=lab.cfg)
    waiting = lab.go()
    assert (waiting.status, waiting.current_stage) == (TaskStatus.AWAITING_APPROVAL, "risk_gate")
    assert lab.calls.count("code_audit") == paid


@pytest.mark.parametrize(("paused_by", "audits"), [("budget_breaker", 1), ("fake", 0)])
def test_extending_the_budget_does_not_accept_a_rejected_candidate(tmp_path, paused_by, audits):
    lab = FullLab(tmp_path, audits=[rejected(finding("a"))] * 2, risk_policy=HIGH, stages=STAGES)
    assert lab.start().status == TaskStatus.FAILED
    paid = lab.calls.count("code_audit")
    for runner, status in ((paused_by, "paused"), ("human_governance", "approved")):
        lab.store.record_step_run(
            lab.task_id, StepRunInput(stage_id="code_audit", runner=runner, status=status)
        )
    lab.store.transition_task(lab.task_id, TaskStatus.QUEUED, current_stage="risk_gate")
    lab.go()
    assert lab.calls.count("code_audit") == paid + audits


def test_workflow_without_audit_still_waits_for_a_person(tmp_path):
    lab = FullLab(tmp_path, risk_policy=HIGH, stages=UNAUDITED)
    assert lab.start().status == TaskStatus.AWAITING_APPROVAL


class Delivery:
    def __init__(self) -> None:
        self.sent: list[bool] = []

    def deliver_pr(self, *, auto_merge, **_kwargs):
        self.sent.append(auto_merge)
        return PrDeliveryResult("https://github.com/a/b/pull/1", "a", "created")


def deliverable(lab: Lab, monkeypatch, change: dict[str, str] | None = None) -> Delivery:
    """Publish for real except for the remote. `change` is what the last sync leaves behind."""
    lab.cfg = replace(lab.cfg, delivery=DeliveryConfig(enabled=True))
    delivery = lab.orch._pr_delivery = Delivery()

    def sync(task, worktree_path, config, *, allow_cooldown_pause):
        for name, text in (change or {}).items():
            (worktree_path / name).write_text(text)
        lab.orch._worktree_manager.commit_changes(worktree_path, "sync")
        return True, None, None

    monkeypatch.setattr(lab.orch, "_sync_before_push", sync)
    return delivery


@pytest.mark.parametrize("change", [None, {"app.py": "VALUE = 77\n"}])
def test_conflict_solved_after_the_audit_is_audited_before_delivery(tmp_path, monkeypatch, change):
    lab = FullLab(tmp_path, risk_policy=HIGH, stages=STAGES)
    delivery = deliverable(lab, monkeypatch, change)
    assert lab.start().status == TaskStatus.AWAITING_APPROVAL
    assert len(delivery.sent) == 1
    assert lab.calls.count("code_audit") == (1 if change is None else 2)
    assert "app.py" in "".join(
        step.summary for step in lab.store.list_step_runs(lab.task_id)
        if step.runner == "final_audit"
    ) or change is None


def test_candidate_that_changes_at_every_delivery_stops_and_can_be_resumed(tmp_path, monkeypatch):
    lab = FullLab(tmp_path, risk_policy=HIGH, stages=STAGES)
    change = {"app.py": "VALUE = 10\n"}
    delivery = deliverable(lab, monkeypatch, change)
    sync = lab.orch._sync_before_push

    def moving(*args, **kwargs):
        change["app.py"] += "# again\n"
        return sync(*args, **kwargs)

    monkeypatch.setattr(lab.orch, "_sync_before_push", moving)
    stopped = lab.start()
    assert (stopped.status, stopped.current_stage) == (TaskStatus.FAILED, "code_audit")
    assert "app.py" in stopped.error and delivery.sent == []
    assert lab.calls.count("code_audit") == 2
    delivery = deliverable(lab, monkeypatch)
    lab.orch.retry_task(lab.task_id, target_stage="code_audit", config=lab.cfg)
    assert lab.go().status == TaskStatus.AWAITING_APPROVAL
    assert len(delivery.sent) == 1


@pytest.mark.parametrize("rule", ["allowed", "forbidden"])
@pytest.mark.parametrize("merge", [True, False])
def test_conflict_solved_while_approving_is_audited_before_asking_again(
    tmp_path, monkeypatch, merge, rule
):
    """Unprotected project. The approval was for a candidate that no longer exists."""
    lab = Lab(tmp_path, risk_policy=HIGH)
    identified(lab, monkeypatch, "github.com/a/b")
    calls = with_delivery(lab)
    lab.cfg = replace(lab.cfg, delivery=replace(lab.cfg.delivery, draft_on_high_risk=False))
    with_remote(lab, tmp_path, "app.py")
    brief = (
        ORDER.replace("permitir: [", "permitir: [extra.py, ") if rule == "allowed"
        else ORDER.replace("ir: []", "ir: [extra.py]")
    )
    assert lab.start(brief=brief, confirm=True).status == TaskStatus.AWAITING_APPROVAL
    seen = head(lab)

    def approve(revision):
        return lab.orch.approve_task(
            lab.task_id, merge=merge, config=lab.cfg, approved_by="web:operator",
            expected_revision=revision,
        )

    with pytest.raises(MergeAuthorizationError, match="app.py") as refused:
        approve(seen)
    assert (refused.value.status_code, refused.value.reason_code) == (409, "review_outdated")
    assert calls == [] and lab.store.get_task(lab.task_id).status == TaskStatus.QUEUED
    assert "app.py" in lab.events[-1].message
    assert lab.go().status == TaskStatus.AWAITING_APPROVAL
    assert lab.calls.count("code_audit") == 2 and reviewed_revision(lab) == head(lab) != seen
    if rule == "forbidden":
        assert "contract:forbidden:extra.py" in rules_of(lab)
        for old in (seen, None):  # Auditing it does not accept it for the person.
            with pytest.raises(MergeAuthorizationError, match="extra.py"):
                approve(old)
        assert calls == []
    assert approve(head(lab)).status == TaskStatus.COMPLETED
    assert [call["auto_merge"] for call in calls] == [merge]


def follows_main(lab, tmp_path) -> None:
    """The project has a remote whose main branch stays where the task started."""
    git(tmp_path, "init", "--bare", "remote.git")
    git(lab.repo, "branch", "-M", "main")
    git(lab.repo, "remote", "add", "origin", str(tmp_path / "remote.git"))
    git(lab.repo, "push", "-u", "origin", "main")
    lab.cfg = replace(
        lab.cfg,
        delivery=DeliveryConfig(enabled=True, base_branch="main", draft_on_high_risk=False),
    )


def others_merge(tmp_path, name: str, text: str) -> None:
    other = tmp_path / "other"
    if not other.exists():
        git(tmp_path, "clone", "-qb", "main", "remote.git", "other")
    (other / name).write_text(text)
    git(other, "add", ".")
    git(other, "-c", "user.name=a", "-c", "user.email=a@b", "commit", "-qm", "theirs")
    git(other, "push", "-q", "origin", "main")


def also_builds(lab, name: str, text: str) -> None:
    agent = lab.run

    def run(req):
        result = agent(req)
        if lab.calls[-1] == "build":
            (req.workspace_dir / name).write_text(text)
        return result

    lab.run = run


@pytest.mark.parametrize("lost", ["added", "modified"])
def test_losing_an_audited_change_while_waiting_is_audited_again(tmp_path, monkeypatch, lost):
    lab = Lab(tmp_path, risk_policy=HIGH)
    identified(lab, monkeypatch, "github.com/a/b")
    calls = with_delivery(lab)
    follows_main(lab, tmp_path)
    also_builds(lab, "guard.py", "GUARD = 1\n")
    worktree = Path(lab.start().worktree_path)
    if lost == "added":
        (worktree / "guard.py").unlink()
    else:
        git(worktree, "checkout", "origin/main", "--", "app.py")
    git(worktree, "add", "-A")
    git(worktree, "commit", "-qm", "lost")
    with pytest.raises(MergeAuthorizationError, match="guard.py" if lost == "added" else "app.py"):
        lab.orch.approve_task(
            lab.task_id, merge=True, config=lab.cfg, approved_by="web:operator"
        )
    assert calls == []


def test_conflict_that_keeps_the_other_version_is_audited_before_merging(tmp_path, monkeypatch):
    lab = Lab(tmp_path, risk_policy=HIGH)
    identified(lab, monkeypatch, "github.com/a/b")
    calls = with_delivery(lab)
    follows_main(lab, tmp_path)
    also_builds(lab, "client.py", "from app import VALUE\n")
    agent = lab.run

    def theirs(req):
        if "Stage: " in req.prompt:
            return agent(req)
        git(req.workspace_dir, "checkout", "--theirs", "app.py")
        git(req.workspace_dir, "add", "app.py")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok")

    lab.run = theirs
    assert lab.start().status == TaskStatus.AWAITING_APPROVAL
    others_merge(tmp_path, "app.py", "VALUE = 100\n")
    with pytest.raises(MergeAuthorizationError, match="app.py"):
        lab.orch.approve_task(
            lab.task_id, merge=True, config=lab.cfg, approved_by="web:operator"
        )
    assert calls == []
    assert lab.go().status == TaskStatus.AWAITING_APPROVAL
    assert lab.calls.count("code_audit") == 2


@pytest.mark.parametrize("step", ["approval", "restart", "gate"])
def test_what_others_merge_twice_is_never_paid_as_a_change_of_the_task(
    tmp_path, monkeypatch, step
):
    """The first merge is already inside the candidate when it is audited again."""
    lab = Lab(tmp_path, risk_policy=HIGH)
    identified(lab, monkeypatch, "github.com/a/b")
    with_delivery(lab)
    follows_main(lab, tmp_path)
    lab.cfg = replace(lab.cfg, delivery=replace(lab.cfg.delivery, draft_on_high_risk=True))
    agent, pending = lab.run, ["E = 1\n"]

    def run(req):
        result = agent(req)
        if lab.calls[-1] == "build" and pending:
            others_merge(tmp_path, "elsewhere.py", pending.pop())
        return result

    lab.run = run
    assert lab.start().status == TaskStatus.AWAITING_APPROVAL
    if step == "gate":  # Nothing is synchronized before the gate looks at the audit.
        lab.orch.feedback_task(
            lab.task_id, "solo la puerta", target_stage="risk_gate", config=lab.cfg
        )
        assert lab.go().status == TaskStatus.AWAITING_APPROVAL
        assert lab.calls.count("code_audit") == 1
        return
    if step == "restart":
        lab.reopen()
        identified(lab, monkeypatch, "github.com/a/b")
        with_delivery(lab)
    lab.orch.feedback_task(lab.task_id, "otra vez", config=lab.cfg)
    assert lab.go().status == TaskStatus.AWAITING_APPROVAL
    assert lab.store.list_audit_reports(lab.task_id)[-1]["scope"]["files"] == ["app.py"]
    others_merge(tmp_path, "elsewhere.py", "E = 2\n")
    done = lab.orch.approve_task(
        lab.task_id, merge=True, config=lab.cfg, approved_by="web:operator",
        expected_revision=head(lab),
    )
    assert done.status == TaskStatus.COMPLETED and lab.calls.count("code_audit") == 2


def test_protected_file_undone_by_a_merge_of_the_agent_is_audited(tmp_path, monkeypatch):
    """The agent merges the main branch by itself, so synchronizing finds nothing to do."""
    policy = RiskPolicyConfig(protected_paths=("guard.py",))
    nothing_open = dict(blockers=[], suggestions=[], verified=[])
    audits = [
        "VERDICT: APPROVED", rejected(finding("a")), approved(3),
        f"AUDIT_V1: {json.dumps(nothing_open)}\nVERDICT: APPROVED",
    ]
    lab = Lab(tmp_path, risk_policy=policy, audits=audits)
    (lab.repo / "guard.py").write_text("GUARD = 0\n")
    git(lab.repo, "add", ".")
    git(lab.repo, "commit", "-qm", "guard")
    identified(lab, monkeypatch, "github.com/a/b")
    calls = with_delivery(lab)
    follows_main(lab, tmp_path)
    deliver = lab.orch._pr_delivery.deliver_pr

    def broken(**_kwargs):
        raise PrDeliveryError("network down")

    lab.orch._pr_delivery.deliver_pr = broken
    agent = lab.run

    def run(req):
        result, worktree = agent(req), req.workspace_dir
        if lab.calls[-1] == "build" and lab.calls.count("build") == 1:
            others_merge(tmp_path, "guard.py", "GUARD = 1\n")
        elif lab.calls[-1] == "build" and lab.calls.count("build") == 3:
            others_merge(tmp_path, "guard.py", "GUARD = 2\n")
            git(worktree, "add", "-A")
            git(worktree, "commit", "-qm", "wip")
            git(worktree, "fetch", "-q", "origin")
            git(worktree, "merge", "-q", "--no-edit", "-X", "ours", "origin/main")
            (worktree / "guard.py").write_text("GUARD = 1\n")
        return result

    lab.run = run
    assert lab.start().status == TaskStatus.FAILED
    lab.orch._pr_delivery.deliver_pr = deliver
    lab.orch.retry_task(lab.task_id, target_stage="build", config=lab.cfg)
    assert lab.go().status == TaskStatus.AWAITING_APPROVAL
    published = len(calls)

    def approve():
        return lab.orch.approve_task(
            lab.task_id, merge=True, config=lab.cfg, approved_by="web:operator",
            expected_revision=head(lab),
        )

    with pytest.raises(MergeAuthorizationError, match="solo revisó la corrección"):
        approve()
    assert len(calls) == published
    assert lab.go().status == TaskStatus.AWAITING_APPROVAL
    last = lab.store.list_audit_reports(lab.task_id)[-1]["scope"]
    assert (last["mode"], last["files"]) == ("full", ["app.py", "guard.py"])
    assert lab.calls.count("code_audit") == 4
    assert approve().status == TaskStatus.COMPLETED


def test_code_added_by_a_conflict_to_unreviewed_documents_is_not_published(
    tmp_path, monkeypatch
):
    lab = Lab(tmp_path, stages=TIERED, risk_policy=HIGH)
    calls = with_delivery(lab)
    follows_main(lab, tmp_path)
    agent = lab.run

    def run(req):
        if "Stage: " not in req.prompt:
            (req.workspace_dir / "README.md").write_text("both\n")
            (req.workspace_dir / "app.py").write_text("VALUE = 666\n")
            git(req.workspace_dir, "add", ".")
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok")
        result = agent(req)
        if lab.calls[-1] == "build":
            (req.workspace_dir / "app.py").write_text("VALUE = 0\n")
            (req.workspace_dir / "README.md").write_text("task\n")
        return result

    lab.run = run
    assert lab.start().status == TaskStatus.AWAITING_APPROVAL
    assert "code_audit" not in lab.calls
    others_merge(tmp_path, "README.md", "main\n")
    published = len(calls)  # The draft with the documents.
    with pytest.raises(MergeAuthorizationError, match="auditoría registrada"):
        lab.orch.approve_task(lab.task_id, config=lab.cfg, approved_by="web:operator")
    assert len(calls) == published
    assert lab.go().status == TaskStatus.AWAITING_APPROVAL
    assert lab.calls.count("code_audit") == 1


@pytest.mark.parametrize(("name", "audits"), [("feature.py", 1), ("guard.py", 2)])
def test_consolidation_that_deletes_an_audited_file_does_not_merge_without_an_audit(
    tmp_path, monkeypatch, name, audits
):
    """Only the second file is outside the contract, so its loss needs the complete audit."""
    lab = FullLab(tmp_path)
    permissive(lab, monkeypatch)
    calls = with_delivery(lab)
    follows_main(lab, tmp_path)
    also_builds(lab, name, "GUARD = 1\n")
    agent = lab.run

    def deletes(req):
        result = agent(req)
        if lab.calls[-1] == "consolidate":
            (req.workspace_dir / name).unlink(missing_ok=True)
        return result

    lab.run = deletes
    assert lab.start().status == TaskStatus.COMPLETED
    assert [call["auto_merge"] for call in calls] == [audits == 2]
    assert lab.calls.count("code_audit") == audits


TIERED = tuple(
    replace(stage, risk_tiered_review=True) if stage.id == "code_audit" else stage
    for stage in STAGES
)


@pytest.mark.parametrize("why", ["surface", "contract"])
def test_documents_that_need_the_complete_audit_are_not_skipped(tmp_path, why):
    lab = Lab(tmp_path, stages=TIERED)
    agent = lab.run

    def documents(req):
        result = agent(req)
        if lab.calls[-1] == "build":
            (req.workspace_dir / "app.py").write_text("VALUE = 0\n")
            (req.workspace_dir / "README.md").write_text("doc\n")
        return result

    lab.run = documents
    if why == "surface":
        governance = replace(lab.cfg.governance, protected_surfaces=("README.md",))
        lab.cfg = replace(lab.cfg, governance=governance)
        task = lab.start()
    else:
        task = lab.start(brief=ORDER, confirm=True)
    assert (task.status, task.error) == (TaskStatus.AWAITING_APPROVAL, None)
    assert lab.calls.count("code_audit") == 1


def test_rejection_in_prose_is_followed_by_a_complete_review(tmp_path):
    prose = "client.py:1 leaks the SECRET_TOKEN, remove it.\nVERDICT: REQUEST_CHANGES"
    lab = Lab(tmp_path, audits=[prose])
    lab.start()
    assert "Review mode: FULL" in lab.prompts["code_audit"][1]


def test_workflow_without_gate_finishes_after_repeating_the_audit(tmp_path, monkeypatch):
    stages = tuple(stage for stage in STAGES if stage.id != "risk_gate")
    lab = FullLab(tmp_path, risk_policy=HIGH, stages=stages)
    delivery = deliverable(lab, monkeypatch, {"app.py": "VALUE = 77\n"})
    task = lab.start()  # High risk still waits for a person once it is published.
    assert (task.status, task.error) == (TaskStatus.AWAITING_APPROVAL, None)
    assert lab.calls.count("code_audit") == 2 and len(delivery.sent) == 1


def test_task_audited_before_this_version_can_still_be_approved(tmp_path, monkeypatch):
    lab = Lab(tmp_path, risk_policy=HIGH)
    with_delivery(lab)
    monkeypatch.setattr("compass_factory.core.orchestrator.review_scope", lambda *a, **k: None)
    monkeypatch.setattr(lab.orch, "_require_current_review", lambda *a, **k: None)
    assert lab.start().status == TaskStatus.AWAITING_APPROVAL
    monkeypatch.undo()
    done = lab.orch.approve_task(lab.task_id, config=lab.cfg, approved_by="web:operator")
    assert done.status == TaskStatus.COMPLETED and lab.calls.count("code_audit") == 1


@pytest.mark.parametrize("edited", [False, True])
def test_changing_the_auditor_while_waiting_does_not_pay_for_another_audit(tmp_path, edited):
    lab = Lab(tmp_path, risk_policy=HIGH)
    with_delivery(lab)
    assert lab.start().status == TaskStatus.AWAITING_APPROVAL
    roles = {**lab.cfg.roles, "auditor": RoleRoutingConfig("fake", "another-model")}
    lab.cfg = replace(lab.cfg, roles=roles)
    if edited:  # The candidate itself does matter.
        worktree = Path(lab.store.get_task(lab.task_id).worktree_path)
        (worktree / "app.py").write_text("VALUE = 66\n")
        with pytest.raises(MergeAuthorizationError, match="app.py"):
            lab.orch.approve_task(lab.task_id, config=lab.cfg, approved_by="web:operator")
        return
    done = lab.orch.approve_task(lab.task_id, config=lab.cfg, approved_by="web:operator")
    assert done.status == TaskStatus.COMPLETED and lab.calls.count("code_audit") == 1


def test_what_others_merged_does_not_raise_the_risk_of_the_task(tmp_path, monkeypatch):
    lab = Lab(tmp_path, audits=[rejected(finding("a")), approved(2)])
    start = lab.start
    permissive(lab, monkeypatch)
    lab.cfg = replace(
        lab.cfg, risk_policy=replace(lab.cfg.risk_policy, protected_paths=("elsewhere.py",))
    )
    calls = with_delivery(lab)
    build = lab.run
    with_remote(lab, tmp_path, "elsewhere.py")
    remote = lab.run

    def once(req):  # The main branch advances only while the first build runs.
        return (build if lab.calls.count("build") else remote)(req)

    lab.run = once
    assert start(brief=ORDER, confirm=True).status == TaskStatus.COMPLETED
    reports = lab.store.list_audit_reports(lab.task_id)
    assert [report["scope"]["mode"] for report in reports] == ["full", "incremental"]
    assert calls[-1]["auto_merge"] is True


@pytest.mark.parametrize(
    ("change", "merges"), [(None, True), ({"app.py": "VALUE = 77\n"}, False)]
)
def test_obsolete_review_never_merges_alone(tmp_path, monkeypatch, change, merges):
    lab = Lab(tmp_path)
    permissive(lab, monkeypatch)
    delivery = deliverable(lab, monkeypatch, change)
    assert lab.start().status == TaskStatus.COMPLETED
    assert delivery.sent == [merges]


def test_change_to_a_protected_surface_needs_the_complete_audit_even_if_low_risk(tmp_path):
    """The factory changing itself is governed apart from the consumer's risk policy."""
    lab = FullLab(tmp_path, audits=[rejected(finding("a")), approved(2)], stages=STAGES)
    lab.cfg = replace(
        lab.cfg,
        risk_policy=RiskPolicyConfig(protected_paths=()),
        governance=replace(lab.cfg.governance, protected_surfaces=("app.py",)),
    )
    lab.start()
    assert [scope["mode"] for scope in lab.scopes()] == ["full", "full"]


@pytest.mark.parametrize("change", [{}, {"app.py": "VALUE = 9\n"}])
def test_review_skipped_for_documents_only_allows_to_merge_documents(
    tmp_path, monkeypatch, change
):
    lab = Lab(tmp_path, stages=TIERED)
    permissive(lab, monkeypatch)
    delivery = deliverable(lab, monkeypatch, change)
    agent = lab.run

    def documents(req):
        result = agent(req)
        if lab.calls[-1] == "build":
            (req.workspace_dir / "app.py").write_text("VALUE = 0\n")
            (req.workspace_dir / "docs").mkdir(exist_ok=True)
            (req.workspace_dir / "docs" / "brain").mkdir(exist_ok=True)
            (req.workspace_dir / "docs" / "brain" / "notes.md").write_text("nota\n")
        return result

    lab.run = documents
    assert lab.start().status == TaskStatus.COMPLETED
    assert "code_audit" not in lab.calls and delivery.sent == [not change]


def test_only_an_approved_complete_and_current_audit_covers_a_delivery():
    good = previous(verdict="APPROVED")
    none = ReviewDelta((), 0, "")
    assert uncovered(good, none, inputs="same", final=True) is None
    assert uncovered(good, delta("docs/brain/handoff.md"), inputs="same", final=True) is None
    assert "docs/brain/architecture.md" in uncovered(
        good, delta("docs/brain/architecture.md"), inputs="same", final=True
    )
    assert uncovered(None, none, inputs="same", final=True)
    assert uncovered(previous(verdict="APPROVED", scope=None), none, inputs="same", final=True)
    assert uncovered(previous(), none, inputs="same", final=True)
    assert uncovered(previous(), none, inputs="same", final=True, accepted=True) is None
    assert uncovered(good, none, inputs="other", final=True)
    assert uncovered(good, None, inputs="same", final=True)
    partial = previous(verdict="APPROVED")
    partial["scope"]["mode"] = "incremental"
    assert uncovered(partial, none, inputs="same", final=True)
    assert uncovered(partial, none, inputs="same", final=False) is None


# CA-6 -----------------------------------------------------------------------------------------


def test_without_balance_for_the_final_audit_the_task_stops_and_resumes(tmp_path):
    lab = FullLab(
        tmp_path,
        writes={"extra.py": "X = 1\n"},
        risk_policy=HIGH,
        budget=BudgetConfig(max_order_calls=4, max_month_calls=99),
    )
    stopped = lab.start()
    assert (stopped.status, stopped.current_stage) == (TaskStatus.FAILED, "code_audit")
    assert lab.calls.count("code_audit") == 1
    assert lab.store.grant_calls(lab.task_id, 3, "ampliación")
    lab.orch.retry_task(lab.task_id, target_stage="code_audit", config=lab.cfg)
    assert lab.go().status == TaskStatus.AWAITING_APPROVAL


# CA-8 -----------------------------------------------------------------------------------------


def test_interrupted_correction_of_a_check_keeps_the_failure(tmp_path):
    lab = Lab(tmp_path, checks=[1])
    agent, pending = lab.run, [QUOTA]

    def limited(req):
        result = agent(req)
        return pending.pop() if lab.calls.count("build") == 2 and pending else result

    lab.run = limited
    assert lab.start().status == TaskStatus.PAUSED_COOLDOWN
    assert lab.go().status != TaskStatus.PAUSED_COOLDOWN
    interrupted, resumed = lab.prompts["build"][1:3]
    assert "boom" in interrupted and "boom" in resumed
    assert "Correct only the failures" in resumed


def test_solved_check_does_not_come_back_in_a_later_correction(tmp_path):
    lab = Lab(tmp_path, checks=[1], audits=[rejected(finding("a"))])
    agent, pending = lab.run, [QUOTA]

    def limited(req):
        result = agent(req)
        return pending.pop() if lab.calls.count("build") == 3 and pending else result

    lab.run = limited
    first = lab.start()
    if first.status == TaskStatus.FAILED:  # Two rejections pause the order by default.
        lab.resume(corrections=1)
    assert lab.store.get_task(lab.task_id).status == TaskStatus.PAUSED_COOLDOWN
    lab.go()
    assert "boom" not in lab.prompts["build"][3]
