"""Contract tests for legible stage output review (Spec 45)."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient

from compass_factory.adapters.config_loader import CascadeConfigLoader
from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.local_artifact_store import LocalArtifactStore
from compass_factory.adapters.local_live_log import JsonlLiveLogSink
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.adapters.web_api import WebAppContext, create_web_app
from compass_factory.adapters.workflow_loader import FileWorkflowLoader
from compass_factory.core.discovery import DiscoveryService, build_task_qa_prompt
from compass_factory.core.models import (
    ArtifactsConfig,
    FactoryConfig,
    PipelineStageConfig,
    RiskPolicyConfig,
    RoleRoutingConfig,
    RunRequest,
    RunResult,
    RunStatus,
    StageKind,
    StepRunInput,
    TaskStatus,
    TimeoutConfig,
    VerificationCommands,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator, _output_beyond
from compass_factory.core.registry import RunnerRegistry

TOKEN = "test-secret-token-0123456789abcdef"


class ScriptedRunner:
    def __init__(self, name: str, handler: Callable[[RunRequest], RunResult]) -> None:
        self.name = name
        self._handler = handler
        self.requests: list[RunRequest] = []

    def run(self, request: RunRequest) -> RunResult:
        self.requests.append(request)
        return self._handler(request)


def _init_git_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.name", "Test"], cwd=repo, check=True, capture_output=True
    )
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    (repo / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    (repo / "test_app.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)


def _stages_with_local_check(workflow: str) -> tuple[PipelineStageConfig, ...]:
    stages = FileWorkflowLoader().load(workflow).stages
    patched: list[PipelineStageConfig] = []
    for stage in stages:
        if stage.kind == StageKind.COMMAND:
            patched.append(replace(stage, commands=("test_cmd",)))
        else:
            patched.append(stage)
    return tuple(patched)


def _base_config(
    tmp_path: Path,
    *,
    workflow: str = "sdd",
    test_cmd: str = "N/A",
) -> FactoryConfig:
    return FactoryConfig(
        db_path=tmp_path / "factory.db",
        worktree_base_dir=tmp_path / ".worktrees",
        brain_path=None,
        commands=VerificationCommands(
            worktree_setup_cmd="N/A",
            test_cmd=test_cmd,
            lint_cmd="N/A",
            e2e_cmd="N/A",
        ),
        roles={
            "spec_writer": RoleRoutingConfig("fake", "spec-model"),
            "builder": RoleRoutingConfig("fake", "build-model"),
            "auditor": RoleRoutingConfig("fake", "audit-model"),
            "discovery": RoleRoutingConfig("fake", "spec-model"),
        },
        stages=_stages_with_local_check(workflow),
        timeouts=TimeoutConfig(agent_timeout_sec=30, command_timeout_sec=30),
        risk_policy=RiskPolicyConfig(auto_merge_low_risk=True, max_diff_lines=400),
    )


def _make_orchestrator(
    tmp_path: Path,
    cfg: FactoryConfig,
    handler: Callable[[RunRequest], RunResult],
) -> tuple[SddPipelineOrchestrator, SqliteTaskStore, RunnerRegistry, ScriptedRunner]:
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    worktrees = GitWorktreeManager(cfg.worktree_base_dir)
    runner = ScriptedRunner("fake", handler)
    registry = RunnerRegistry()
    registry.register("fake", runner)
    orchestrator = SddPipelineOrchestrator(
        store=store,
        worktree_manager=worktrees,
        runner_registry=registry,
        checker=SubprocessChecker(),
        workflow_loader=FileWorkflowLoader(),
    )
    return orchestrator, store, registry, runner


def _make_web_client(
    tmp_path: Path,
    cfg: FactoryConfig,
    store: SqliteTaskStore,
    orchestrator: SddPipelineOrchestrator,
    registry: RunnerRegistry,
) -> TestClient:
    worktrees = GitWorktreeManager(cfg.worktree_base_dir)
    artifact_store = LocalArtifactStore(ArtifactsConfig(root_dir=tmp_path / "artifacts"))
    live_sink = JsonlLiveLogSink(tmp_path / "live_logs")
    discovery = DiscoveryService(
        store=store,
        orchestrator=orchestrator,
        runner_registry=registry,
        worktree_manager=worktrees,
    )
    ctx = WebAppContext(
        config=cfg,
        config_loader=CascadeConfigLoader(),
        store=store,
        orchestrator=orchestrator,
        discovery_service=discovery,
        artifact_store=artifact_store,
        live_log_sink=live_sink,
        workflow_loader=FileWorkflowLoader(),
        worktree_manager=worktrees,
        events_path=tmp_path / "events.jsonl",
        auth_token=TOKEN,
        insecure_dev=False,
    )
    return TestClient(create_web_app(ctx))


def _headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {TOKEN}"}


def test_long_stage_outputs_persist_full_detail_and_api_returns_tail(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    long_prefix = "linea de salida\n" * 260
    test_cmd = (
        f'"{sys.executable}" -c "print(\'fila\\n\' * 900 + \'CMD_TAIL_CRITERION\')"'
    )
    cfg = _base_config(tmp_path, workflow="sdd", test_cmd=test_cmd)

    def handle(req: RunRequest) -> RunResult:
        if "Stage: spec" in req.prompt:
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output=long_prefix + "SPEC_TAIL_CRITERION",
            )
        if "Stage: build" in req.prompt:
            (req.workspace_dir / "feature.py").write_text("FEATURE = 1\n", encoding="utf-8")
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output=long_prefix + "BUILD_TAIL_CRITERION",
            )
        if "Stage: code_audit" in req.prompt:
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output=long_prefix + "AUDIT_TAIL_CRITERION\nVERDICT: APPROVED",
            )
        if "Stage: consolidate" in req.prompt:
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Consolidated")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok")

    orch, store, registry, _ = _make_orchestrator(tmp_path, cfg, handle)
    task = orch.enqueue_task(repo, "Long output task", cfg, task_id="task-long-output")
    result = orch.run_task(task.task_id, repo, cfg)
    assert result.status == TaskStatus.COMPLETED

    client = _make_web_client(tmp_path, cfg, store, orch, registry)
    steps = {step.stage_id: step for step in store.list_step_runs(task.task_id)}
    expected = {
        "spec": "SPEC_TAIL_CRITERION",
        "build": "BUILD_TAIL_CRITERION",
        "check": "CMD_TAIL_CRITERION",
        "code_audit": "AUDIT_TAIL_CRITERION",
    }
    for stage_id, marker in expected.items():
        step = steps[stage_id]
        assert step.has_full_output is True
        assert step.output_char_count is not None and step.output_char_count > 3000
        assert step.summary_truncated is False
        if stage_id in {"spec", "build"}:
            assert step.summary is not None and len(step.summary) <= 400
        response = client.get(
            f"/api/tasks/{task.task_id}/steps/{step.id}/output", headers=_headers()
        )
        assert response.status_code == 200
        body = response.json()
        assert body["step_id"] == step.id
        assert body["stage_id"] == stage_id
        assert body["char_count"] == step.output_char_count
        assert marker in body["output"]
        assert body["output"].rstrip().endswith(marker) or marker in body["output"][-100:]


def test_explore_handoff_separates_summary_handoff_and_full_detail(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    explore_body = "exploracion\n" * 350
    explore_tail = "EXPLORE_TAIL_CRITERION"
    implement_prompts: list[str] = []

    def handle(req: RunRequest) -> RunResult:
        if "Stage: explore" in req.prompt:
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output=explore_body + explore_tail + "\nSPEC_DECISION: PROCEED",
            )
        if "Stage: implement" in req.prompt:
            implement_prompts.append(req.prompt)
            (req.workspace_dir / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Implemented")
        if "Stage: review" in req.prompt:
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok")

    cfg = _base_config(tmp_path, workflow="odd")
    orch, store, registry, _ = _make_orchestrator(tmp_path, cfg, handle)
    task = orch.enqueue_task(
        repo, "Odd handoff separation", cfg, task_id="task-odd-handoff", workflow_name="odd"
    )
    result = orch.run_task(task.task_id, repo, cfg)
    assert result.status == TaskStatus.COMPLETED

    explore = next(s for s in store.list_step_runs(task.task_id) if s.stage_id == "explore")
    assert explore.summary is not None and len(explore.summary) <= 400
    assert explore.handoff_text is not None and len(explore.handoff_text) <= 3000
    assert explore.has_full_output is True
    assert explore.output_char_count is not None and explore.output_char_count > 3000
    assert explore_tail not in explore.handoff_text
    store_output = store.get_step_run_output(task.task_id, explore.id)
    assert store_output is not None and explore_tail in store_output.output
    assert implement_prompts
    assert explore.handoff_text in implement_prompts[0]
    assert explore_tail not in implement_prompts[0]

    client = _make_web_client(tmp_path, cfg, store, orch, registry)
    response = client.get(
        f"/api/tasks/{task.task_id}/steps/{explore.id}/output", headers=_headers()
    )
    assert response.status_code == 200
    assert explore_tail in response.json()["output"]


def test_agent_failure_persists_full_output(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    long_output = "fallo de agente\n" * 300 + "FAILURE_TAIL_CRITERION"

    def handle(req: RunRequest) -> RunResult:
        return RunResult(
            status=RunStatus.ERROR,
            exit_code=1,
            output=long_output,
            error="Agent crashed after writing diagnostics.",
        )

    cfg = _base_config(tmp_path, workflow="sdd")
    orch, store, _, _ = _make_orchestrator(tmp_path, cfg, handle)
    task = orch.enqueue_task(repo, "Failing long output", cfg, task_id="task-fail-long")
    result = orch.run_task(task.task_id, repo, cfg)
    assert result.status == TaskStatus.FAILED
    failed_step = next(
        s for s in store.list_step_runs(task.task_id) if s.stage_id == "spec"
    )
    assert failed_step.has_full_output is True
    assert failed_step.summary is not None and len(failed_step.summary) <= 400
    stored = store.get_step_run_output(task.task_id, failed_step.id)
    assert stored is not None
    assert "FAILURE_TAIL_CRITERION" in stored.output


def test_explore_handoff_falls_back_to_historical_summary(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    historical = "HISTORICAL_HANDOFF " + ("h" * 2981) + "..."
    assert len(historical) == 3003
    implement_prompts: list[str] = []

    def handle(req: RunRequest) -> RunResult:
        if "Stage: implement" in req.prompt:
            implement_prompts.append(req.prompt)
            (req.workspace_dir / "app.py").write_text("VALUE = 3\n", encoding="utf-8")
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Implemented")
        if "Stage: review" in req.prompt:
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok")

    cfg = _base_config(tmp_path, workflow="odd")
    orch, store, _, _ = _make_orchestrator(tmp_path, cfg, handle)
    task = store.create_task(
        "task-hist-handoff",
        str(repo),
        "Historical handoff",
        initial_stage="implement",
        workflow_name="odd",
    )
    store.record_step_run(
        task.task_id,
        StepRunInput(
            stage_id="explore",
            role="spec_writer",
            runner="fake",
            model="spec-model",
            attempt=1,
            exit_code=0,
            status="success",
            summary=historical,
        ),
    )
    result = orch.run_task(task.task_id, repo, cfg)
    assert result.status == TaskStatus.COMPLETED
    assert implement_prompts
    assert "HISTORICAL_HANDOFF" in implement_prompts[0]


def test_task_detail_marks_historical_truncated_summaries_without_full_output(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    cfg = _base_config(tmp_path, workflow="sdd")
    orch, store, registry, _ = _make_orchestrator(
        tmp_path,
        cfg,
        lambda req: RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok"),
    )
    task = store.create_task(
        "task-historical-flags", str(repo), "Historical summaries", initial_stage="build"
    )
    legacy_400 = ("a" * 400) + "..."
    legacy_3000 = ("b" * 3000) + "..."
    assert len(legacy_400) == 403 and len(legacy_3000) == 3003
    store.record_step_run(
        task.task_id,
        StepRunInput(stage_id="spec", status="success", summary=legacy_400),
    )
    store.record_step_run(
        task.task_id,
        StepRunInput(stage_id="explore", status="success", summary=legacy_3000),
    )
    store.record_step_run(
        task.task_id,
        StepRunInput(stage_id="build", status="success", summary="Resumen corto"),
    )
    store.record_step_run(
        task.task_id,
        StepRunInput(
            stage_id="check",
            status="success",
            summary=legacy_400,
            full_output=("c" * 400) + "... tail completo",
        ),
    )

    client = _make_web_client(tmp_path, cfg, store, orch, registry)
    response = client.get("/api/tasks/task-historical-flags", headers=_headers())
    assert response.status_code == 200
    steps = {s["stage_id"]: s for s in response.json()["step_runs"]}
    assert steps["spec"]["summary_truncated"] is True
    assert steps["spec"]["has_full_output"] is False
    assert steps["explore"]["summary_truncated"] is True
    assert steps["explore"]["has_full_output"] is False
    assert steps["build"]["summary_truncated"] is False
    assert steps["build"]["has_full_output"] is False
    assert steps["check"]["summary_truncated"] is False
    assert steps["check"]["has_full_output"] is True
    assert steps["check"]["output_char_count"] == len(("c" * 400) + "... tail completo")


def test_output_endpoint_is_readonly_and_adds_no_prompt_chars(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    full_output = "detalle completo\n" * 320 + "FULL_TAIL_CRITERION"
    handoff = "HANDOFF_MARKER " + ("h" * 600)

    def make_handler(prompts: dict[str, list[str]]) -> Callable[[RunRequest], RunResult]:
        def handle(req: RunRequest) -> RunResult:
            if "Stage: implement" in req.prompt:
                prompts.setdefault("implement", []).append(req.prompt)
                (req.workspace_dir / "app.py").write_text("VALUE = 4\n", encoding="utf-8")
                return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Implemented")
            if "Stage: review" in req.prompt:
                prompts.setdefault("review", []).append(req.prompt)
                return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED")
            if "Target Workspace:" in req.prompt:
                prompts.setdefault("ask", []).append(req.prompt)
                return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Respuesta")
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok")

        return handle

    cfg = _base_config(tmp_path, workflow="odd")
    prompts_1: dict[str, list[str]] = {}
    # Use a unique worktree base per run to avoid collisions.
    cfg1 = replace(
        cfg,
        db_path=tmp_path / "run1" / "factory.db",
        worktree_base_dir=tmp_path / "run1" / ".worktrees",
    )
    orch1, store1, registry1, _ = _make_orchestrator(
        tmp_path / "run1", cfg1, make_handler(prompts_1)
    )
    task1 = store1.create_task(
        "task-ro-1", str(repo), "Read-only check 1", initial_stage="implement", workflow_name="odd"
    )
    step1 = store1.record_step_run(
        task1.task_id,
        StepRunInput(
            stage_id="explore",
            role="spec_writer",
            runner="fake",
            model="spec-model",
            status="success",
            summary="Resumen móvil del explore",
            handoff_text=handoff,
            full_output=full_output,
        ),
    )
    client = _make_web_client(tmp_path / "run1", cfg1, store1, orch1, registry1)

    before_task = store1.get_task(task1.task_id)
    before_steps = store1.list_step_runs(task1.task_id)
    qa_before = build_task_qa_prompt(
        task=before_task,
        workspace_dir=repo,
        question="¿Qué ocurrió?",
        step_runs=before_steps,
    )

    output_resp = client.get(
        f"/api/tasks/{task1.task_id}/steps/{step1.id}/output", headers=_headers()
    )
    assert output_resp.status_code == 200
    assert output_resp.json()["output"] == full_output
    assert client.get(
        f"/api/tasks/{task1.task_id}/steps/999999/output", headers=_headers()
    ).status_code == 404
    assert client.get(
        "/api/tasks/missing-task/steps/1/output", headers=_headers()
    ).status_code == 404

    assert store1.get_task(task1.task_id) == before_task
    assert store1.list_step_runs(task1.task_id) == before_steps
    qa_after = build_task_qa_prompt(
        task=store1.get_task(task1.task_id),
        workspace_dir=repo,
        question="¿Qué ocurrió?",
        step_runs=store1.list_step_runs(task1.task_id),
    )
    assert qa_after == qa_before
    assert "FULL_TAIL_CRITERION" not in qa_after

    result1 = orch1.run_task(task1.task_id, repo, cfg1)
    assert result1.status == TaskStatus.COMPLETED

    cfg2 = replace(
        cfg,
        db_path=tmp_path / "run2" / "factory.db",
        worktree_base_dir=tmp_path / "run2" / ".worktrees",
    )
    prompts_2: dict[str, list[str]] = {}
    orch2, store2, _, _ = _make_orchestrator(tmp_path / "run2", cfg2, make_handler(prompts_2))
    task2 = store2.create_task(
        "task-ro-2", str(repo), "Read-only check 2", initial_stage="implement", workflow_name="odd"
    )
    store2.record_step_run(
        task2.task_id,
        StepRunInput(
            stage_id="explore",
            role="spec_writer",
            runner="fake",
            model="spec-model",
            status="success",
            summary="Resumen móvil del explore",
            handoff_text=handoff,
            full_output=full_output,
        ),
    )
    result2 = orch2.run_task(task2.task_id, repo, cfg2)
    assert result2.status == TaskStatus.COMPLETED

    def normalize(prompt: str) -> str:
        return prompt.replace("task-ro-1", "TASK").replace("task-ro-2", "TASK").replace(
            "Read-only check 1", "TITLE"
        ).replace("Read-only check 2", "TITLE")

    assert [normalize(p) for p in prompts_1["implement"]] == [
        normalize(p) for p in prompts_2["implement"]
    ]
    assert [normalize(p) for p in prompts_1["review"]] == [
        normalize(p) for p in prompts_2["review"]
    ]
    assert "FULL_TAIL_CRITERION" not in prompts_1["implement"][0]
    assert handoff in prompts_1["implement"][0]

    # Opening the detail again after completion does not mutate task state.
    after_run_task = store1.get_task(task1.task_id)
    after_run_steps = store1.list_step_runs(task1.task_id)
    assert client.get(
        f"/api/tasks/{task1.task_id}/steps/{step1.id}/output", headers=_headers()
    ).status_code == 200
    assert store1.get_task(task1.task_id) == after_run_task
    assert store1.list_step_runs(task1.task_id) == after_run_steps

    # /ask prompt receives only compact step summaries, never the full stored output.
    registry1.register("agy", ScriptedRunner("agy", make_handler(prompts_1)))
    ask_resp = client.post(
        f"/api/tasks/{task1.task_id}/ask",
        json={"question": "¿Qué ocurrió?"},
        headers=_headers(),
    )
    assert ask_resp.status_code == 200
    assert prompts_1.get("ask")
    assert "FULL_TAIL_CRITERION" not in prompts_1["ask"][0]
    assert full_output not in prompts_1["ask"][0]


def test_only_what_the_summary_leaves_out_is_kept_and_without_credentials() -> None:
    assert _output_beyond("corto", " corto\n") is None and _output_beyond(None, " ") is None
    secrets = ["ghp_" + "a" * 36, "GITHUB_TOKEN=abcdef123456", "https://u:clave123@host/x"]
    kept = _output_beyond("largo...", "\n".join(["largo", *secrets, "final"]))
    assert kept is not None and kept.endswith("final")
    assert not any(s in kept for s in ("ghp_", "abcdef123456", "clave123"))
