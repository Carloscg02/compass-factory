"""End-to-end integration tests for criteria contracts across Discovery, SDD, ODD, and gates."""

from __future__ import annotations

import subprocess
from dataclasses import replace
from pathlib import Path

import pytest
from order_contract_support import confirmed

from compass_factory.adapters.config_loader import load_factory_config
from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.adapters.workflow_loader import FileWorkflowLoader
from compass_factory.core.discovery import DiscoveryService
from compass_factory.core.models import (
    AcceptanceConfig,
    AcceptanceScenario,
    FactoryConfig,
    PrDeliveryResult,
    RiskLevel,
    RiskPolicyConfig,
    RoleRoutingConfig,
    RunRequest,
    RunResult,
    RunStatus,
    TaskStatus,
    VerificationCommands,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.core.registry import RunnerRegistry
from compass_factory.core.verification import (
    deserialize_verification_evidence,
    format_pr_evidence_markdown,
)


class _ScriptedRunner:
    def __init__(self, name: str, handler) -> None:
        self.name = name
        self._handler = handler
        self.requests: list[RunRequest] = []

    def run(self, request: RunRequest) -> RunResult:
        self.requests.append(request)
        return self._handler(request, len(self.requests))


class _RecordingPrDelivery:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    def deliver_pr(
        self,
        *,
        worktree_path: Path,
        branch_name: str,
        title: str,
        body: str,
        delivery_config,
        draft: bool,
        auto_merge: bool,
        existing_pr_url: str | None = None,
        **_governance: object,
    ) -> PrDeliveryResult:
        self.calls.append(
            {
                "branch_name": branch_name,
                "title": title,
                "body": body,
                "draft": draft,
                "auto_merge": auto_merge,
                "existing_pr_url": existing_pr_url,
            }
        )
        return PrDeliveryResult(
            branch_name=branch_name,
            pr_url="https://example.invalid/org/repo/pull/42",
            draft=draft,
            merged=auto_merge,
            action="created",
        )


def _init_git_repo(repo_path: Path) -> None:
    repo_path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.name", "Test User"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )
    (repo_path / ".gitignore").write_text("__pycache__/\n*.pyc\n", encoding="utf-8")
    (repo_path / "app.py").write_text("def ok() -> bool:\n    return True\n", encoding="utf-8")
    (repo_path / "test_app.py").write_text(
        "from app import ok\n\ndef test_ok() -> None:\n    assert ok()\n", encoding="utf-8"
    )
    subprocess.run(["git", "add", "."], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "initial"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )


def _make_config(
    tmp_path: Path,
    repo_path: Path,
    *,
    workflow: str = "sdd",
    acceptance: AcceptanceConfig | None = None,
    auto_merge_low_risk: bool = False,
    delivery_enabled: bool = False,
) -> FactoryConfig:
    worktrees = tmp_path / "worktrees"
    worktrees.mkdir(parents=True, exist_ok=True)
    base = load_factory_config(repo_path=repo_path)
    wf_profile = FileWorkflowLoader().load(workflow, repo_path=repo_path)
    stages = tuple(
        replace(stage, commands=("test_cmd", "lint_cmd"))
        if stage.id in {"check", "verify"}
        else stage
        for stage in wf_profile.stages
    )
    return replace(
        base,
        db_path=tmp_path / "factory.db",
        worktree_base_dir=worktrees,
        workflow=workflow,
        stages=stages,
        commands=VerificationCommands(
            worktree_setup_cmd="N/A",
            test_cmd="python3 -c 'import test_app; test_app.test_ok()'",
            lint_cmd="python3 -c 'assert True'",
            e2e_cmd="N/A",
        ),
        roles={
            "discovery": RoleRoutingConfig(runner="stub", model="m1"),
            "spec_writer": RoleRoutingConfig(runner="stub", model="m1"),
            "builder": RoleRoutingConfig(runner="stub", model="m1"),
            "auditor": RoleRoutingConfig(runner="stub", model="m1"),
        },
        risk_policy=RiskPolicyConfig(auto_merge_low_risk=auto_merge_low_risk),
        acceptance=acceptance or AcceptanceConfig(mode="off"),
        delivery=replace(
            base.delivery,
            enabled=delivery_enabled,
            base_branch="main",
        ),
        git_sync=replace(
            base.git_sync,
            merge_before_push=False,
            fetch_before_worktree=False,
        ),
    )


def test_discovery_injects_active_invariants_with_zero_extra_llm_calls(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    active_cfg = _make_config(
        tmp_path,
        repo,
        acceptance=AcceptanceConfig(
            mode="shadow",
            scenarios=(
                AcceptanceScenario(
                    id="queue-dependencies",
                    criterion="Respect dependency order",
                    command="/opt/evals/q",
                    expected_stdout="ok",
                ),
                AcceptanceScenario(
                    id="deploy",
                    criterion="Deploy witness",
                    command="/opt/evals/d",
                    expected_stdout="ok",
                    on_request=True,
                ),
            ),
        ),
    )
    store = SqliteTaskStore(active_cfg.db_path)
    store.initialize()
    runner = _ScriptedRunner(
        "stub",
        lambda _req, _idx: RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output=(
                "Propuesta lista.\n"
                "---DISCOVERY_BRIEF---\n"
                "Title: Filtrar cola\n"
                "- Criterio (`CA-1`): Respeta dependencias\n"
                "  Vehículo: invariant:queue-dependencies\n"
                "  Esencial: sí\n"
                "---END_DISCOVERY_BRIEF---"
            ),
        ),
    )
    registry = RunnerRegistry()
    registry.register("stub", runner)
    wt = GitWorktreeManager(active_cfg.worktree_base_dir)
    orch = SddPipelineOrchestrator(
        store=store,
        worktree_manager=wt,
        runner_registry=registry,
        checker=SubprocessChecker(),
        workflow_loader=FileWorkflowLoader(),
    )
    service = DiscoveryService(
        store=store,
        orchestrator=orch,
        runner_registry=registry,
        worktree_manager=wt,
    )

    _session, _reply = service.start_session(
        chat_id=101,
        repo_alias="demo",
        repo_path=repo,
        initial_idea="Añadir filtro manteniendo cola ordenada",
        config=active_cfg,
    )
    assert len(runner.requests) == 1
    first_prompt = runner.requests[0].prompt
    assert "invariant:queue-dependencies" in first_prompt
    assert "invariant:deploy" in first_prompt
    assert "[eval:deploy]" in first_prompt
    assert "new-seam-test" in first_prompt
    assert "Registro de Cobertura Pendiente" in first_prompt

    updated, _reply2 = service.reply_session(
        chat_id=101,
        message="Mantener así",
        config=active_cfg,
    )
    assert len(runner.requests) == 2
    assert "invariant:queue-dependencies" in runner.requests[1].prompt
    assert "CA-1" in (updated.latest_brief or "")

    off_cfg = replace(
        active_cfg,
        acceptance=AcceptanceConfig(
            mode="off",
            scenarios=active_cfg.acceptance.scenarios,
        ),
    )
    service.start_session(
        chat_id=102,
        repo_alias="demo",
        repo_path=repo,
        initial_idea="Otra idea",
        config=off_cfg,
    )
    assert len(runner.requests) == 3
    assert "invariant:queue-dependencies" not in runner.requests[2].prompt
    assert "No external invariants configured" in runner.requests[2].prompt


def test_sdd_pipeline_refines_propagates_and_checks_auto_merge(tmp_path: Path) -> None:
    repo = tmp_path / "repo_auto"
    _init_git_repo(repo)
    subprocess.run(
        ["git", "remote", "add", "origin", "https://example.invalid/org/repo.git"],
        cwd=repo,
        check=True,
    )
    acceptance = AcceptanceConfig(
        mode="shadow",
        scenarios=(
            AcceptanceScenario(
                id="queue-dependencies",
                criterion="Respect dependency order",
                command="python3 -c 'print(\"ok\")'",
                expected_stdout="ok",
            ),
        ),
    )
    config = _make_config(
        tmp_path,
        repo,
        workflow="sdd",
        acceptance=acceptance,
        auto_merge_low_risk=True,
        delivery_enabled=True,
    )
    store = SqliteTaskStore(config.db_path)
    store.initialize()

    def _handle_sdd(req: RunRequest, _idx: int) -> RunResult:
        if "Stage: spec\n" in req.prompt:
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output=(
                    "SPEC_DECISION: PROCEED\n"
                    "## Criterios de Aceptación\n"
                    "- Criterio (`CA-1`): Cálculo determinista\n"
                    "  Vehículo: new-seam-test (`test_app.py::test_ok`)\n"
                    "  Esencial: sí\n"
                    "- Criterio (`CA-2`): Cola ordenada\n"
                    "  Vehículo: invariant:queue-dependencies\n"
                    "  Esencial: sí\n"
                ),
            )
        if "Stage: build\n" in req.prompt:
            (req.workspace_dir / "app.py").write_text(
                "def ok() -> bool:\n    return True\n# built\n", encoding="utf-8"
            )
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Built.")
        if "Stage: code_audit\n" in req.prompt:
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED")
        if "Stage: consolidate\n" in req.prompt:
            docs = req.workspace_dir / "docs" / "brain"
            docs.mkdir(parents=True, exist_ok=True)
            (docs / "handoff.md").write_text("# Handoff\n", encoding="utf-8")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Consolidated.")

    runner = _ScriptedRunner("stub", _handle_sdd)
    registry = RunnerRegistry()
    registry.register("stub", runner)
    pr_delivery = _RecordingPrDelivery()
    orchestrator = SddPipelineOrchestrator(
        store=store,
        runner_registry=registry,
        worktree_manager=GitWorktreeManager(config.worktree_base_dir),
        checker=SubprocessChecker(),
        workflow_loader=FileWorkflowLoader(),
        pr_delivery=pr_delivery,
    )
    task = orchestrator.enqueue_task(
        repo,
        "Refinar criterios con test en seam",
        config,
        **confirmed(
            "Refinar criterios con test en seam",
            config,
            "```contrato\n"
            "resultado: el cálculo se repite igual\n"
            "criterios: [{id: CA-1, texto: Cálculo determinista, prueba: manual-only}]\n"
            "alcance: {permitir: [app.py]}\n"
            "```",
        ),
    )
    final = orchestrator.run_task(task.task_id, repo, config, auto_commit=True)
    assert final.status is TaskStatus.COMPLETED
    assert len(runner.requests) == 4  # spec, build, code_audit, consolidate (0 extra LLM)

    spec_prompt, build_prompt, audit_prompt, consolidate_prompt = [
        r.prompt for r in runner.requests
    ]
    assert "invariant:queue-dependencies" in spec_prompt
    assert "CA-1" in spec_prompt
    assert "CA-1 [new-seam-test target=test_app.py::test_ok]" in build_prompt
    assert "Criteria Verification Contract (Auditor Contrast" in audit_prompt
    assert "CA-1 [new-seam-test target=test_app.py::test_ok]" in audit_prompt
    assert "Previous Stage Feedback" not in audit_prompt
    assert "Criteria Verification Contract" not in consolidate_prompt

    steps = store.list_step_runs(task.task_id)
    assert any(s.runner == "criteria_contract" for s in steps)
    spec_agent_attempts = [
        s.attempt
        for s in steps
        if s.stage_id == "spec" and s.runner != "criteria_contract"
    ]
    assert spec_agent_attempts == [1]

    fresh = store.get_task(task.task_id)
    assert fresh is not None
    evidence = deserialize_verification_evidence(fresh.verification_evidence_json)
    assert evidence is not None
    assert evidence.criteria is not None
    assert evidence.criteria.has_essential_manual_only is False
    assert [c.id for c in evidence.criteria.criteria] == ["CA-1", "CA-2"]
    assert evidence.risk_level is RiskLevel.LOW_RISK
    assert pr_delivery.calls[-1]["auto_merge"] is True
    captured_body = str(pr_delivery.calls[-1]["body"])
    receipt = evidence.acceptance
    assert receipt is not None
    assert evidence.attempt == 1
    assert receipt.candidate == evidence.checked_digest
    assert len(receipt.fingerprint) == 64
    assert "CA-1" in captured_body and "PENDIENTE" in captured_body
    assert "CA-2" in captured_body and "queue-dependencies" in captured_body
    assert "PASS" in captured_body
    assert "shadow" in captured_body.lower()
    assert "observación" in captured_body.lower()
    assert "sin conceder permiso" in captured_body.lower()
    assert "no hay resultados individuales registrados" not in captured_body.lower()
    assert f"**Evaluated candidate**: `{receipt.candidate}`" in captured_body
    assert f"**Suite fingerprint**: `{receipt.fingerprint}`" in captured_body
    assert "Verification attempt" in captured_body and "`1`" in captured_body
    results_block = captured_body.partition("Resultados por criterio")[2].partition(
        "- **Pending Coverage**:"
    )[0]
    result_lines = results_block.splitlines()
    ca1_rows = [line for line in result_lines if line.startswith("- `CA-1`")]
    ca2_rows = [line for line in result_lines if line.startswith("- `CA-2`")]
    assert len(ca1_rows) == 1
    assert "PENDIENTE" in ca1_rows[0]
    assert "PASS" not in ca1_rows[0]
    assert len(ca2_rows) == 1
    assert "queue-dependencies" in ca2_rows[0]
    assert "PASS" in ca2_rows[0]
    assert "PENDIENTE" not in ca2_rows[0]
    assert "comprobado antes de actualizar solo la documentación" in ca2_rows[0]
    assert "cobertura_individual=sin_acreditar" in consolidate_prompt
    assert "vinculado" not in consolidate_prompt
    acceptance_steps = [step for step in steps if step.runner == "acceptance"]
    assert len(acceptance_steps) == 1
    assert acceptance_steps[0].status == "pass"


def test_sdd_vetoes_auto_merge_when_essential_manual_only_remains(tmp_path: Path) -> None:
    repo = tmp_path / "repo_veto"
    _init_git_repo(repo)
    subprocess.run(
        ["git", "remote", "add", "origin", "https://example.invalid/org/repo.git"],
        cwd=repo,
        check=True,
    )
    config = _make_config(
        tmp_path / "veto",
        repo,
        workflow="sdd",
        auto_merge_low_risk=True,
        delivery_enabled=True,
    )
    store = SqliteTaskStore(config.db_path)
    store.initialize()

    def _handle_veto(req: RunRequest, _idx: int) -> RunResult:
        if "Stage: spec\n" in req.prompt:
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output=(
                    "SPEC_DECISION: PROCEED\n"
                    "- [CA-1] Validar DNS real | vehículo: manual-only | esencial: sí\n"
                    "## Registro de Cobertura Pendiente\n"
                    "- DNS público fuera del entorno aislado.\n"
                ),
            )
        if "Stage: build\n" in req.prompt:
            (req.workspace_dir / "app.py").write_text(
                "def ok() -> bool:\n    return True\n# updated\n", encoding="utf-8"
            )
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Done.")
        if "Stage: code_audit\n" in req.prompt:
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Consolidated.")

    runner = _ScriptedRunner("stub", _handle_veto)
    registry = RunnerRegistry()
    registry.register("stub", runner)
    pr_delivery = _RecordingPrDelivery()
    orchestrator = SddPipelineOrchestrator(
        store=store,
        runner_registry=registry,
        worktree_manager=GitWorktreeManager(config.worktree_base_dir),
        checker=SubprocessChecker(),
        workflow_loader=FileWorkflowLoader(),
        pr_delivery=pr_delivery,
    )
    task = orchestrator.enqueue_task(repo, "Cambio con criterio manual esencial", config)
    final = orchestrator.run_task(task.task_id, repo, config, auto_commit=True)
    assert final.status is TaskStatus.COMPLETED
    assert len(pr_delivery.calls) == 1
    assert pr_delivery.calls[0]["draft"] is False
    assert pr_delivery.calls[0]["auto_merge"] is False
    body = str(pr_delivery.calls[0]["body"])
    assert "Criteria Coverage" in body
    assert "criteria:essential-manual-only" in body

    fresh = store.get_task(task.task_id)
    assert fresh is not None
    evidence = deserialize_verification_evidence(fresh.verification_evidence_json)
    assert evidence is not None
    assert evidence.risk_level is RiskLevel.LOW_RISK
    assert "criteria:essential-manual-only" in evidence.triggered_risk_rules
    assert "Pending Coverage" in format_pr_evidence_markdown(evidence)


@pytest.mark.parametrize(
    ("scenario", "context_brief", "spec_line", "planner_output", "run_odd"),
    [
        pytest.param(
            "sin_salida_original",
            None,
            "- [CA-1] Extraído de spec.md | vehículo: new-seam-test | esencial: sí\n",
            "SPEC_DECISION: PROCEED",
            True,
            id="original-sin-salida",
        ),
        pytest.param(
            "bogus_ultima_revision",
            None,
            "- [CA-1] Extraído de spec.md | vehículo: new-seam-test | esencial: sí\n",
            (
                "SPEC_DECISION: PROCEED\n"
                "```contrato\n"
                "version: 2\n"
                "resultado: contrato del planificador\n"
                "criterios:\n"
                "  - id: CA-1\n"
                '    texto: "Criterio A de la salida."\n'
                "    prueba: bogus\n"
                '    objetivo: "a.py::test_a"\n'
                "```\n"
            ),
            False,
            id="bogus-ultima-revision",
        ),
        pytest.param(
            "tres_ids_archivo",
            "- [CA-2] Anterior | vehículo: existing-test | objetivo: a.py::test_old",
            (
                "- [CA-1] Explicito | vehículo: existing-test "
                "| objetivo: a.py::test_spec\n"
            ),
            (
                "SPEC_DECISION: PROCEED\n"
                "```contrato\n"
                "version: 2\n"
                "resultado: contrato del planificador\n"
                "criterios:\n"
                "  - texto: \"Automatico\"\n"
                "    prueba: existing-test\n"
                '    objetivo: "a.py::test_auto"\n'
                "```\n"
            ),
            False,
            id="tres-ids-archivo",
        ),
    ],
)
def test_sdd_extracts_from_changed_worktree_spec_and_odd_explore(
    tmp_path: Path,
    scenario: str,
    context_brief: str | None,
    spec_line: str,
    planner_output: str,
    run_odd: bool,
) -> None:
    repo = tmp_path / "repo_odd"
    _init_git_repo(repo)

    # 1) SDD reading criteria written into changed specs/**/spec.md
    sdd_cfg = _make_config(tmp_path / "sdd_wt", repo, workflow="sdd")
    sdd_store = SqliteTaskStore(sdd_cfg.db_path)
    sdd_store.initialize()

    def _sdd_with_file(req: RunRequest, _idx: int) -> RunResult:
        if "Stage: spec\n" in req.prompt:
            spec_path = req.workspace_dir / "specs/99-demo/spec.md"
            spec_path.parent.mkdir(parents=True, exist_ok=True)
            spec_path.write_text(spec_line, encoding="utf-8")
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output=planner_output,
            )
        if "Stage: code_audit\n" in req.prompt:
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="OK")

    sdd_runner = _ScriptedRunner("stub", _sdd_with_file)
    sdd_reg = RunnerRegistry()
    sdd_reg.register("stub", sdd_runner)
    sdd_orch = SddPipelineOrchestrator(
        store=sdd_store,
        runner_registry=sdd_reg,
        worktree_manager=GitWorktreeManager(sdd_cfg.worktree_base_dir),
        checker=SubprocessChecker(),
        workflow_loader=FileWorkflowLoader(),
    )
    t1 = sdd_orch.enqueue_task(
        repo,
        "Leer spec.md",
        sdd_cfg,
        workflow_name="sdd",
        context_brief=context_brief,
    )
    res1 = sdd_orch.run_task(t1.task_id, repo, sdd_cfg, auto_commit=False)
    assert res1.status is TaskStatus.COMPLETED
    ev1 = deserialize_verification_evidence(
        (sdd_store.get_task(t1.task_id) or res1).verification_evidence_json
    )
    assert ev1 is not None and ev1.criteria is not None
    if scenario == "sin_salida_original":
        assert "CA-1 [new-seam-test]" in sdd_runner.requests[1].prompt
        assert [
            (criterion.id, criterion.criterion) for criterion in ev1.criteria.criteria
        ] == [("CA-1", "Extraído de spec.md")]
        assert ev1.criteria.validation_issues == ()
        assert ev1.criteria.auto_merge_veto_reason is None
    elif scenario == "bogus_ultima_revision":
        assert "CA-1 [new-seam-test]" in sdd_runner.requests[1].prompt
        assert [
            (criterion.id, criterion.criterion) for criterion in ev1.criteria.criteria
        ] == [("CA-1", "Extraído de spec.md")]
        assert any("bogus" in issue for issue in ev1.criteria.validation_issues)
        assert ev1.criteria.auto_merge_veto_reason == "criteria:validation-issues"
        assert "criteria:validation-issues" in ev1.triggered_risk_rules
    else:
        assert [
            (criterion.id, criterion.criterion, criterion.target)
            for criterion in ev1.criteria.criteria
        ] == [
            ("CA-2", "Anterior", "a.py::test_old"),
            ("CA-3", "Automatico", "a.py::test_auto"),
            ("CA-1", "Explicito", "a.py::test_spec"),
        ]
        assert ev1.criteria.validation_issues == ()
        assert ev1.criteria.auto_merge_veto_reason is None
        assert ev1.triggered_risk_rules == ()

    if not run_odd:
        return

    # 2) ODD explore -> implement -> verify -> review -> risk_gate
    odd_cfg = _make_config(tmp_path / "odd_wt", repo, workflow="odd")
    odd_store = SqliteTaskStore(odd_cfg.db_path)
    odd_store.initialize()

    def _odd_handler(req: RunRequest, _idx: int) -> RunResult:
        if "Stage: explore\n" in req.prompt:
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output=(
                    "SPEC_DECISION: PROCEED\n"
                    "## Allowed edit surfaces\n- app.py\n"
                    "- [CA-1] ODD outcome | vehículo: existing-test (test_app.py) | esencial: sí\n"
                ),
            )
        if "Stage: implement\n" in req.prompt:
            (req.workspace_dir / "app.py").write_text(
                "def ok() -> bool:\n    return True\n# odd\n", encoding="utf-8"
            )
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Implemented.")
        if "Stage: review\n" in req.prompt:
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="OK")

    odd_runner = _ScriptedRunner("stub", _odd_handler)
    odd_reg = RunnerRegistry()
    odd_reg.register("stub", odd_runner)
    odd_orch = SddPipelineOrchestrator(
        store=odd_store,
        runner_registry=odd_reg,
        worktree_manager=GitWorktreeManager(odd_cfg.worktree_base_dir),
        checker=SubprocessChecker(),
        workflow_loader=FileWorkflowLoader(),
    )
    t2 = odd_orch.enqueue_task(repo, "Flujo ODD con criterios", odd_cfg, workflow_name="odd")
    res2 = odd_orch.run_task(t2.task_id, repo, odd_cfg, auto_commit=False)
    assert res2.status is TaskStatus.COMPLETED
    impl_prompt = odd_runner.requests[1].prompt
    review_prompt = odd_runner.requests[2].prompt
    assert "CA-1 [existing-test target=test_app.py]" in impl_prompt
    assert "Explore Stage Handoff:\nSPEC_DECISION: PROCEED\n## Allowed edit surfaces\n- app.py" in (
        impl_prompt
    )
    assert "Explore Stage Handoff:\ncriteria=" not in impl_prompt
    assert "CA-1 [existing-test target=test_app.py]" in review_prompt
    ev2 = deserialize_verification_evidence(
        (odd_store.get_task(t2.task_id) or res2).verification_evidence_json
    )
    assert ev2 is not None and ev2.criteria is not None
    assert ev2.criteria.source_stage == "explore"


def test_workflow_profiles_include_criteria_contract_instructions() -> None:
    loader = FileWorkflowLoader()
    for wf_name, stage_id in [
        ("sdd", "spec"),
        ("odd", "explore"),
        ("compass-odd", "explore"),
        ("odd-no-rdd", "explore"),
    ]:
        stages = {stage.id: stage for stage in loader.load(wf_name).stages}
        inst = stages[stage_id].prompt_instructions or ""
        assert "existing-test" in inst
        assert "new-seam-test" in inst
        assert "invariant:<id>" in inst
        assert "visual-check" in inst
        assert "manual-only" in inst
        assert "Registro de Cobertura Pendiente" in inst


def test_sdd_clean_auditor_after_request_changes_and_validation_issue_veto(tmp_path: Path) -> None:
    # 1) Clean re-audit isolation after REQUEST_CHANGES + repair + validation_issues veto
    repo = tmp_path / "repo_reaudit"
    _init_git_repo(repo)
    subprocess.run(
        ["git", "remote", "add", "origin", "https://example.invalid/org/repo.git"],
        cwd=repo,
        check=True,
    )
    config = _make_config(
        tmp_path / "reaudit",
        repo,
        workflow="sdd",
        acceptance=AcceptanceConfig(mode="off"),
        auto_merge_low_risk=True,
        delivery_enabled=True,
    )
    store = SqliteTaskStore(config.db_path)
    store.initialize()

    audit_calls = 0

    def _handler(req: RunRequest, _idx: int) -> RunResult:
        nonlocal audit_calls
        if "Stage: spec\n" in req.prompt:
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output=(
                    "SPEC_DECISION: PROCEED\n"
                    "- [CA-1] Check invented invariant | vehículo: invariant:unregistered | "
                    "esencial: sí\n"
                ),
            )
        if "Stage: build\n" in req.prompt:
            (req.workspace_dir / "app.py").write_text(
                "def ok() -> bool:\n    return True\n# pass\n", encoding="utf-8"
            )
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Built.")
        if "Stage: code_audit\n" in req.prompt:
            audit_calls += 1
            if audit_calls == 1:
                return RunResult(
                    status=RunStatus.SUCCESS,
                    exit_code=0,
                    output="VERDICT: REQUEST_CHANGES\nBLOCKER: RISK PRIOR_AUDIT_DEFECT_SENTINEL",
                )
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Done.")

    runner = _ScriptedRunner("stub", _handler)
    reg = RunnerRegistry()
    reg.register("stub", runner)
    pr_delivery = _RecordingPrDelivery()
    orch = SddPipelineOrchestrator(
        store=store,
        runner_registry=reg,
        worktree_manager=GitWorktreeManager(config.worktree_base_dir),
        checker=SubprocessChecker(),
        workflow_loader=FileWorkflowLoader(),
        pr_delivery=pr_delivery,
    )
    task = orch.enqueue_task(repo, "Reaudit and invalid invariant veto", config)
    final = orch.run_task(task.task_id, repo, config, auto_commit=True)
    assert final.status is TaskStatus.COMPLETED
    assert audit_calls == 2

    build_repair_prompts = [r.prompt for r in runner.requests if "Stage: build\n" in r.prompt]
    assert "PRIOR_AUDIT_DEFECT_SENTINEL" in build_repair_prompts[-1]

    audit_prompts = [r.prompt for r in runner.requests if "Stage: code_audit\n" in r.prompt]
    assert "Criteria Validation Issues:" in audit_prompts[1]
    assert "PRIOR_AUDIT_DEFECT_SENTINEL" not in audit_prompts[1]

    assert pr_delivery.calls[-1]["auto_merge"] is False
    ev = deserialize_verification_evidence(
        (store.get_task(task.task_id) or final).verification_evidence_json
    )
    assert ev is not None
    assert ev.risk_level is RiskLevel.LOW_RISK
    assert "criteria:validation-issues" in ev.triggered_risk_rules


def test_discovery_multi_turn_refinement_compass_odd_and_no_planner_command_stage(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo_multi"
    _init_git_repo(repo)
    cfg = _make_config(
        tmp_path / "multi",
        repo,
        workflow="compass-odd",
        auto_merge_low_risk=True,
    )
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()

    disc_runner = _ScriptedRunner(
        "stub",
        lambda _req, idx: RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output=(
                "---DISCOVERY_BRIEF---\n"
                "Title: Multi-turn criteria\n"
                "- [CA-1] Flujo principal | vehículo: manual-only | esencial: sí\n"
                "---END_DISCOVERY_BRIEF---"
                if idx == 1
                else "---DISCOVERY_BRIEF---\n"
                "Title: Multi-turn criteria\n"
                "- [CA-1] Flujo principal | vehículo: new-seam-test (`test_app.py`) | "
                "esencial: sí\n"
                "---END_DISCOVERY_BRIEF---"
            ),
        ),
    )
    reg = RunnerRegistry()
    reg.register("stub", disc_runner)
    wt = GitWorktreeManager(cfg.worktree_base_dir)
    orch = SddPipelineOrchestrator(
        store=store,
        worktree_manager=wt,
        runner_registry=reg,
        checker=SubprocessChecker(),
        workflow_loader=FileWorkflowLoader(),
    )
    discovery = DiscoveryService(
        store=store,
        orchestrator=orch,
        runner_registry=reg,
        worktree_manager=wt,
    )
    session, _ = discovery.start_session(
        chat_id=202,
        repo_alias="demo",
        repo_path=repo,
        initial_idea="Refinar criterio en dos turnos",
        config=cfg,
    )
    discovery.reply_session(chat_id=202, message="Usar test automatizado", config=cfg)
    _conf, task = discovery.confirm_session(session_id=session.session_id, config=cfg)

    def _compass_odd(req: RunRequest, _idx: int) -> RunResult:
        if "Stage: explore\n" in req.prompt:
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output="SPEC_DECISION: PROCEED\n## Allowed edit surfaces\n- app.py",
            )
        if "Stage: implement\n" in req.prompt:
            (req.workspace_dir / "app.py").write_text(
                "def ok() -> bool:\n    return True\n# c-odd\n", encoding="utf-8"
            )
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Implemented.")
        if "Stage: review\n" in req.prompt:
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Done.")

    disc_runner._handler = _compass_odd
    final = orch.run_task(task.task_id, repo, cfg)
    assert final.status is TaskStatus.COMPLETED
    ev = deserialize_verification_evidence(
        (store.get_task(task.task_id) or final).verification_evidence_json
    )
    assert ev is not None and ev.criteria is not None
    # Turn 2 refined CA-1 to new-seam-test, so stale turn-1 manual-only must NOT leak through.
    assert len(ev.criteria.criteria) == 1
    assert ev.criteria.has_essential_manual_only is False
    assert ev.risk_level is RiskLevel.LOW_RISK

    # Workflow without planner stage still preserves Discovery criteria during command stage
    no_planner_base = _make_config(tmp_path / "no_planner", repo, workflow="odd-no-rdd")
    no_planner_cfg = replace(
        no_planner_base,
        stages=tuple(s for s in no_planner_base.stages if s.id != "explore"),
    )
    t_np = orch.enqueue_task(
        repo,
        "No planner stage",
        no_planner_cfg,
        context_brief="- [CA-1] Sólo comando | vehículo: existing-test | esencial: sí",
    )
    res_np = orch.run_task(t_np.task_id, repo, no_planner_cfg)
    assert res_np.status is TaskStatus.COMPLETED
    ev_np = deserialize_verification_evidence(
        (store.get_task(t_np.task_id) or res_np).verification_evidence_json
    )
    assert ev_np is not None and ev_np.criteria is not None
    assert [c.id for c in ev_np.criteria.criteria] == ["CA-1"]

    # Full end-to-end odd-no-rdd flow (explore -> implement -> verify -> risk_gate)
    odd_no_rdd_cfg = _make_config(tmp_path / "odd_no_rdd_full", repo, workflow="odd-no-rdd")
    odd_no_rdd_runner = _ScriptedRunner(
        "stub",
        lambda req, _idx: (
            RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output=(
                    "SPEC_DECISION: PROCEED\n"
                    "## Allowed edit surfaces\n- app.py\n"
                    "- [CA-1] Sin RDD conserva handoff | vehículo: existing-test | esencial: sí\n"
                ),
            )
            if "Stage: explore\n" in req.prompt
            else RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Implemented odd-no-rdd.")
        ),
    )
    odd_no_rdd_reg = RunnerRegistry()
    odd_no_rdd_reg.register("stub", odd_no_rdd_runner)
    odd_no_rdd_orch = SddPipelineOrchestrator(
        store=store,
        runner_registry=odd_no_rdd_reg,
        worktree_manager=GitWorktreeManager(odd_no_rdd_cfg.worktree_base_dir),
        checker=SubprocessChecker(),
        workflow_loader=FileWorkflowLoader(),
    )
    t_nr = odd_no_rdd_orch.enqueue_task(
        repo,
        "Full odd-no-rdd criteria flow",
        odd_no_rdd_cfg,
        workflow_name="odd-no-rdd",
    )
    res_nr = odd_no_rdd_orch.run_task(t_nr.task_id, repo, odd_no_rdd_cfg)
    assert res_nr.status is TaskStatus.COMPLETED
    impl_nr_prompt = odd_no_rdd_runner.requests[1].prompt
    assert "Explore Stage Handoff:\nSPEC_DECISION: PROCEED\n## Allowed edit surfaces\n- app.py" in (
        impl_nr_prompt
    )
    ev_nr = deserialize_verification_evidence(
        (store.get_task(t_nr.task_id) or res_nr).verification_evidence_json
    )
    assert ev_nr is not None and ev_nr.criteria is not None
    assert [c.id for c in ev_nr.criteria.criteria] == ["CA-1"]


def test_clean_auditor_receives_criteria_and_test_diff_without_extra_llm_or_consolidate_leak(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo_audit_diff"
    _init_git_repo(repo)
    brain_dir = repo / "docs" / "brain"
    brain_dir.mkdir(parents=True, exist_ok=True)
    (brain_dir / "handoff.md").write_text("# Handoff\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "add brain"], cwd=repo, check=True, capture_output=True)
    config = _make_config(
        tmp_path / "audit_diff_cfg",
        repo,
        workflow="compass-odd",
    )
    # Force review stage to run (not skipped_passive) by setting max_diff_lines=1
    config = replace(
        config,
        risk_policy=RiskPolicyConfig(auto_merge_low_risk=False, max_diff_lines=1),
    )
    store = SqliteTaskStore(config.db_path)
    store.initialize()

    stage_prompts: dict[str, list[str]] = {}

    def _handler(req: RunRequest, _idx: int) -> RunResult:
        for stage_name in ("explore", "implement", "review", "consolidate"):
            if f"Stage: {stage_name}\n" in req.prompt:
                stage_prompts.setdefault(stage_name, []).append(req.prompt)
                break
        if "Stage: explore\n" in req.prompt:
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output=(
                    "SPEC_DECISION: PROCEED\n"
                    "## Allowed edit surfaces\n- app.py\n- test_app.py\n"
                    "- [CA-1] ok() returns True on public seam "
                    "| vehículo: new-seam-test (test_app.py) | esencial: sí\n"
                ),
            )
        if "Stage: implement\n" in req.prompt:
            (req.workspace_dir / "app.py").write_text(
                "def ok() -> bool:\n    return True\n\ndef greet() -> str:\n    return 'hi'\n",
                encoding="utf-8",
            )
            (req.workspace_dir / "test_app.py").write_text(
                "from app import greet, ok\n\n"
                "def test_ok() -> None:\n    assert ok() is True\n    assert greet() == 'hi'\n",
                encoding="utf-8",
            )
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Implemented greet.")
        if "Stage: review\n" in req.prompt:
            if len(stage_prompts.get("review", [])) == 1:
                return RunResult(
                    status=RunStatus.SUCCESS,
                    exit_code=0,
                    output="PRIOR_AUDIT_SECRET_NOTE\nVERDICT: REQUEST_CHANGES",
                )
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Consolidated.")

    runner = _ScriptedRunner("stub", _handler)
    registry = RunnerRegistry()
    registry.register("stub", runner)
    orch = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(config.worktree_base_dir),
        runner_registry=registry,
        checker=SubprocessChecker(),
        workflow_loader=FileWorkflowLoader(),
    )
    task = orch.enqueue_task(
        repo, "Test auditor test-diff contrast", config, workflow_name="compass-odd"
    )
    final_task = orch.run_task(task.task_id, repo, config)
    assert final_task.status is TaskStatus.AWAITING_APPROVAL

    # Zero extra LLM calls per stage: explore(1) + implement(2) + review(2) + consolidate(1) = 6
    assert len(runner.requests) == 6
    assert len(stage_prompts.get("review", [])) == 2
    second_review_prompt = stage_prompts["review"][1]
    assert "Criteria Verification Contract" in second_review_prompt
    assert "Candidate Test Diff & Criteria Contrast" in second_review_prompt
    assert "assert greet() == 'hi'" in second_review_prompt
    assert "tautolog" in second_review_prompt.lower()
    # Prior review output must NOT leak into the clean Auditor prompt
    assert "PRIOR_AUDIT_SECRET_NOTE" not in second_review_prompt

    # Consolidate stage must remain untouched (no test-diff contrast injected)
    assert len(stage_prompts.get("consolidate", [])) == 1
    assert "Candidate Test Diff & Criteria Contrast" not in stage_prompts["consolidate"][0]
