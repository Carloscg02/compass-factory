from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.core.models import (
    BudgetConfig,
    FactoryConfig,
    PipelineStageConfig,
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


class _Runner:
    def __init__(self, fn) -> None:
        self.name = "fake"
        self._fn = fn

    def run(self, request: RunRequest) -> RunResult:
        return self._fn(request)


def _repo(path: Path) -> None:
    path.mkdir()
    subprocess.run(["git", "init"], cwd=path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=path, check=True)
    (path / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=path, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=path, check=True, capture_output=True)


def _config(tmp_path: Path) -> FactoryConfig:
    return FactoryConfig(
        db_path=tmp_path / "factory.db",
        worktree_base_dir=tmp_path / "worktrees",
        brain_path=None,
        commands=VerificationCommands(
            test_cmd=f"{sys.executable} -c 'from app import VALUE; assert VALUE >= 1'",
            lint_cmd="N/A",
            e2e_cmd="N/A",
        ),
        roles={
            "spec_writer": RoleRoutingConfig("fake", "spec"),
            "builder": RoleRoutingConfig("fake", "builder"),
            "auditor": RoleRoutingConfig("fake", "audit"),
        },
        stages=(
            PipelineStageConfig(id="spec", kind=StageKind.AGENT, role="spec_writer"),
            PipelineStageConfig(id="build", kind=StageKind.AGENT, role="builder"),
            PipelineStageConfig(
                id="check", kind=StageKind.COMMAND, commands=("test_cmd",), on_failure_goto="build"
            ),
            PipelineStageConfig(
                id="code_audit",
                kind=StageKind.AGENT,
                role="auditor",
                read_only=True,
                audit_verdict=True,
                on_failure_goto="build",
                on_escalate_goto="spec",
                max_retries=0,
            ),
            PipelineStageConfig(id="risk_gate", kind=StageKind.GATE, read_only=True),
        ),
        budget=BudgetConfig(max_task_tokens=0),
    )


def _orchestrator(tmp_path: Path, store: SqliteTaskStore, registry: RunnerRegistry):
    return SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(tmp_path / "worktrees"),
        runner_registry=registry,
        checker=SubprocessChecker(),
    )


def test_structured_audit_blockers_survive_sqlite_retry_and_are_isolated(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _repo(repo)
    cfg = _config(tmp_path)
    blockers = [
        {
            "cause": f"key-{n}",
            "severity": "MAJOR",
            "criterion": f"CA-{n}",
            "location": "app.py:1",
            "scenario": f"case-{n}",
            "evidence": f"secret-{n}",
        }
        for n in range(1, 4)
    ]
    report = (
        "AUDIT_V1: "
        + json.dumps({"suggestions": ["nice-to-have"], "blockers": blockers, "verified": []})
        + "\nVERDICT: REQUEST_CHANGES"
    )
    builder_prompts: list[str] = []
    auditor_prompts: list[str] = []
    audit_count = 0

    def agent(req: RunRequest) -> RunResult:
        nonlocal audit_count
        if "Stage: spec" in req.prompt:
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="SPEC_DECISION: PROCEED")
        if "Stage: build" in req.prompt:
            builder_prompts.append(req.prompt)
            (req.workspace_dir / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="built")
        if "Stage: code_audit" in req.prompt:
            auditor_prompts.append(req.prompt)
            audit_count += 1
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output=report)
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok")

    registry = RunnerRegistry()
    registry.register("fake", _Runner(agent))
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    orch = _orchestrator(tmp_path, store, registry)
    task = orch.enqueue_task(repo, "structured audit recovery", cfg)
    failed = orch.run_task(task.task_id, repo, cfg)
    assert failed.status == TaskStatus.FAILED, failed.error
    assert audit_count == 1
    step = next(s for s in store.list_step_runs(task.task_id) if s.stage_id == "code_audit")
    assert "VERDICT: REQUEST_CHANGES" in step.summary
    assert "secret-3" not in step.summary and "nice-to-have" not in step.summary

    reopened = SqliteTaskStore(cfg.db_path)
    reopened.initialize()
    orch = _orchestrator(tmp_path, reopened, registry)
    queued = orch.retry_task(task.task_id, target_stage="build", config=cfg)
    assert queued.status == TaskStatus.QUEUED
    result = orch.run_task(task.task_id, repo, cfg)
    assert result.status == TaskStatus.FAILED
    assert len(builder_prompts) == 2
    for blocker in blockers:
        assert blocker["evidence"] in builder_prompts[-1]
    assert "audit-report" in builder_prompts[-1]
    assert len(auditor_prompts) == 2
    assert "case-3" in auditor_prompts[-1]
    assert all(b["evidence"] not in auditor_prompts[-1] for b in blockers)
    assert "nice-to-have" not in builder_prompts[-1]
    assert "nice-to-have" not in " ".join(auditor_prompts)


@pytest.mark.parametrize(
    "status, raw",
    [
        (RunStatus.SUCCESS, 'AUDIT_V1: {"blockers":[{"cause":"cut"'),
        (RunStatus.TIMEOUT, 'AUDIT_V1: {"blockers":[{"cause":"cut"'),
        (RunStatus.TIMEOUT, ""),
        (RunStatus.SUCCESS, "VERDICT: REQUEST_CHANGES\ncut"),
    ],
)
def test_truncated_audit_output_fails_recoverably_without_rebuilding(
    tmp_path: Path, status, raw
) -> None:
    repo = tmp_path / "repo"
    _repo(repo)
    cfg = _config(tmp_path)

    cfg = replace(
        cfg,
        stages=tuple(
            replace(stage, max_retries=2) if stage.id == "code_audit" else stage
            for stage in cfg.stages
        ),
    )
    build_calls = 0
    audit_calls = 0

    def agent(req: RunRequest) -> RunResult:
        nonlocal build_calls, audit_calls
        if "Stage: spec" in req.prompt:
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="SPEC_DECISION: PROCEED")
        if "Stage: build" in req.prompt:
            build_calls += 1
            (req.workspace_dir / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="built")
        if "Stage: code_audit" in req.prompt:
            audit_calls += 1
            return RunResult(
                status=status,
                exit_code=0 if status == RunStatus.SUCCESS else 124,
                output=raw,
            )
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok")

    registry = RunnerRegistry()
    registry.register("fake", _Runner(agent))
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    orch = _orchestrator(tmp_path, store, registry)
    task = orch.enqueue_task(repo, "truncated audit recovery", cfg)
    child = orch.enqueue_task(repo, "dependent", cfg, depends_on_task_id=task.task_id)
    failed = orch.run_task(task.task_id, repo, cfg)
    assert failed.status == TaskStatus.FAILED, failed.error
    assert build_calls == 1
    assert audit_calls == 1
    assert failed.current_stage == "code_audit"
    assert failed.error
    assert "inconclus" in failed.error.lower()
    assert store.get_task(child.task_id).status == TaskStatus.FAILED
    assert orch.diagnose_retry(task.task_id, config=cfg).recommended_stage == "code_audit"
    (report,) = store.list_audit_reports(task.task_id)
    assert report["verdict"] == "INCONCLUSIVE"
    assert report["raw"] == raw


def test_repair_in_pipeline_is_bound_to_both_reviewed_revisions(tmp_path: Path):
    repo = tmp_path / "repo"
    _repo(repo)
    cfg = _config(tmp_path)
    cfg = replace(
        cfg,
        stages=tuple(
            replace(stage, max_retries=1) if stage.id == "code_audit" else stage
            for stage in cfg.stages
        ),
    )
    build = 0

    def agent(req):
        nonlocal build
        output = "SPEC_DECISION: PROCEED"
        if "Stage: build" in req.prompt:
            build += 1
            (req.workspace_dir / "app.py").write_text(f"VALUE = {1 + build}\n")
            output = "all fixed!"
        if "Stage: code_audit" in req.prompt:
            value = (req.workspace_dir / "app.py").read_text().strip()
            case = dict(location="app.py:1", scenario="read VALUE")
            blockers, proofs = [], []
            if value == "VALUE = 2":
                blockers.append(
                    dict(
                        case,
                        cause="constant",
                        severity="HIGH",
                        criterion="CA-1",
                        evidence="expected 3, found 2",
                    )
                )
            else:
                assert "expected 3, found 2" not in req.prompt
                proofs.append(dict(case, observed=value, evidence="read VALUE => 3"))
            output = "AUDIT_V1: " + json.dumps(
                dict(blockers=blockers, suggestions=[], verified=proofs)
            )
            output += "\nVERDICT: " + ("REQUEST_CHANGES" if blockers else "APPROVED")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output=output)

    registry = RunnerRegistry()
    registry.register("fake", _Runner(agent))
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    orch = _orchestrator(tmp_path, store, registry)
    task = orch.enqueue_task(repo, "verify a correction", cfg)
    result = orch.run_task(task.task_id, repo, cfg)
    assert result.status != TaskStatus.FAILED, result.error
    first, second = store.list_audit_reports(task.task_id)
    assert second["verdict"] == "APPROVED" and second["open"] == []
    (fix,) = second["resolved"]
    assert fix["before"] == first["open"][0]
    assert fix["after"]["revision"] == second["revision"] != first["revision"]
    assert fix["after"]["observed"] == "VALUE = 3"
