"""Spec 68: distinguish green checks from evidence of the requested criteria."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from order_contract_support import confirmed
from test_criteria_integration import (
    _init_git_repo,
    _make_config,
    _RecordingPrDelivery,
    _ScriptedRunner,
)

from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.adapters.workflow_loader import FileWorkflowLoader
from compass_factory.core.criteria import parse_criteria_markdown
from compass_factory.core.models import (
    CheckEvidenceItem,
    CriteriaContract,
    RunResult,
    RunStatus,
    TaskStatus,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.core.registry import RunnerRegistry
from compass_factory.core.verification import (
    build_verification_evidence,
    deserialize_verification_evidence,
    format_evidence_compact_summary,
    format_pr_evidence_markdown,
    verification_evidence_to_dict,
)

PASS = CheckEvidenceItem("pytest", True, 0, 0.1)
NOTES = (
    "Falta cubrir el caso vacío del filtro.",
    "Falta cubrir la combinación de filtros.",
    "Falta contrastar el resultado con el encargo.",
)


def run_prose_flow(
    tmp_path: Path,
    workflow: str,
    planner_output: str,
    *,
    title: str,
    context_brief: str | None = None,
    use_confirmed: bool = False,
):
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    config = _make_config(tmp_path / workflow, repo, workflow=workflow)
    store = SqliteTaskStore(config.db_path)
    store.initialize()
    runner = _ScriptedRunner("stub", lambda req, idx: _handle(req, idx))
    planning: list = []
    task_ref: dict[str, str] = {}
    seen_stages: list[str] = []

    def _handle(req, _idx):
        if "Stage: spec\n" in req.prompt:
            seen_stages.append("spec")
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output=planner_output)
        if "Stage: explore\n" in req.prompt:
            seen_stages.append("explore")
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output=planner_output)
        if "Stage: build\n" in req.prompt or "Stage: implement\n" in req.prompt:
            seen_stages.append("build")
            raw = store.get_task(task_ref["id"]).verification_evidence_json
            planning.append(deserialize_verification_evidence(raw))
            (req.workspace_dir / "app.py").write_text(
                "def ok() -> bool:\n    return True\n# build\n", encoding="utf-8"
            )
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Built.")
        if "Stage: code_audit\n" in req.prompt or "Stage: review\n" in req.prompt:
            seen_stages.append("audit")
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="OK")

    registry = RunnerRegistry()
    registry.register("stub", runner)
    orchestrator = SddPipelineOrchestrator(
        store=store,
        runner_registry=registry,
        worktree_manager=GitWorktreeManager(config.worktree_base_dir),
        checker=SubprocessChecker(),
        workflow_loader=FileWorkflowLoader(),
        pr_delivery=_RecordingPrDelivery(),
    )
    enqueue_kwargs = confirmed(title, config) if use_confirmed else {}
    if context_brief is not None:
        enqueue_kwargs["context_brief"] = context_brief
    task = orchestrator.enqueue_task(
        repo,
        title,
        config,
        workflow_name=workflow,
        **enqueue_kwargs,
    )
    task_ref["id"] = task.task_id
    final = orchestrator.run_task(task.task_id, repo, config)
    return store, task.task_id, final, planning, seen_stages


def test_prose_order_with_pending_notes_warns_in_summary_and_pr() -> None:
    plan = build_verification_evidence(
        stage_id="spec",
        criteria=CriteriaContract(pending_coverage=NOTES),
    )
    summary = format_evidence_compact_summary(plan)
    assert "criteria=0" in summary
    assert "notas=3" in summary
    assert "no se identificaron criterios" in summary.lower()
    assert "cobertura del encargo queda sin demostrar" in summary.lower()

    md = format_pr_evidence_markdown(plan)
    assert "no se identificaron criterios" in md.lower()
    assert "cobertura del encargo queda sin demostrar" in md.lower()
    for note in NOTES:
        assert note in md


@pytest.mark.parametrize("workflow", ["sdd", "odd"])
def test_pending_notes_gap_survives_green_verify_in_sdd_and_odd(tmp_path, workflow) -> None:
    planner_output = (
        "SPEC_DECISION: PROCEED\n"
        "Filtro de proyectos pedido en prosa, sin criterios declarados.\n"
        "## Registro de Cobertura Pendiente\n" + "".join(f"- {note}\n" for note in NOTES)
    )
    store, task_id, final, planning, stages = run_prose_flow(
        tmp_path,
        workflow,
        planner_output,
        title="Filtro de proyectos pedido en prosa",
    )
    assert final.status is TaskStatus.COMPLETED, final.error
    assert stages[:2] == [("spec" if workflow == "sdd" else "explore"), "build"]

    assert len(planning) == 1 and planning[0] is not None
    planned_evidence = planning[0]
    assert planned_evidence.checks == ()
    planned_summary = format_evidence_compact_summary(planned_evidence)
    assert "criteria=0" in planned_summary
    assert "notas=3" in planned_summary
    assert "no se identificaron criterios" in planned_summary.lower()

    fresh = store.get_task(task_id)
    evidence = deserialize_verification_evidence(fresh.verification_evidence_json)
    assert evidence is not None and evidence.criteria is not None
    assert evidence.checks and evidence.all_checks_passed
    assert evidence.criteria.criteria == ()
    assert evidence.criteria.pending_coverage == NOTES
    summary = format_evidence_compact_summary(evidence)
    assert "PASS" in summary
    assert "criteria=0" in summary
    assert "notas=3" in summary
    assert "no se identificaron criterios" in summary.lower()
    assert "cobertura del encargo queda sin demostrar" in summary.lower()
    md = format_pr_evidence_markdown(evidence)
    for note in NOTES:
        assert note in md
    assert "no se identificaron criterios" in md.lower()
    assert "cobertura del encargo queda sin demostrar" in md.lower()


def test_processed_empty_contract_differs_from_historical_receipt_without_criteria() -> None:
    processed = build_verification_evidence(
        stage_id="verify",
        checks=(PASS,),
        criteria=CriteriaContract(),
    )
    payload = verification_evidence_to_dict(processed)
    assert payload["criteria"]["criteria"] == []
    summary = format_evidence_compact_summary(processed)
    assert "criteria=0" in summary
    assert "no se identificaron criterios" in summary.lower()
    assert "cobertura del encargo queda sin demostrar" in summary.lower()
    md = format_pr_evidence_markdown(processed)
    assert "no se identificaron criterios" in md.lower()
    assert "cobertura del encargo queda sin demostrar" in md.lower()

    restored = deserialize_verification_evidence(json.dumps(payload))
    assert restored is not None and restored.criteria == CriteriaContract()

    historical_payload = verification_evidence_to_dict(
        build_verification_evidence(stage_id="verify", checks=(PASS,))
    )
    assert "criteria" not in historical_payload
    historical = deserialize_verification_evidence(json.dumps(historical_payload))
    assert historical is not None and historical.criteria is None
    historical_summary = format_evidence_compact_summary(historical)
    assert "criteria=0" not in historical_summary
    assert "no se identificaron criterios" not in historical_summary.lower()
    historical_md = format_pr_evidence_markdown(historical)
    assert "no se identificaron criterios" not in historical_md.lower()


@pytest.mark.parametrize("workflow", ["sdd", "odd"])
def test_new_verify_receipt_without_criteria_or_notes_shows_the_gap(tmp_path, workflow) -> None:
    title = "Filtro de proyectos pedido en prosa"
    planner_output = "SPEC_DECISION: PROCEED\nFiltro de proyectos pedido en prosa."
    store, task_id, final, _planning, stages = run_prose_flow(
        tmp_path,
        workflow,
        planner_output,
        title=title,
    )
    assert final.status is TaskStatus.COMPLETED, final.error
    assert stages[:2] == [("spec" if workflow == "sdd" else "explore"), "build"]

    fresh = store.get_task(task_id)
    raw = json.loads(fresh.verification_evidence_json)
    assert "criteria" in raw
    evidence = deserialize_verification_evidence(fresh.verification_evidence_json)
    assert evidence is not None and evidence.criteria is not None
    assert evidence.checks and evidence.all_checks_passed
    assert evidence.criteria.criteria == ()
    assert evidence.criteria.pending_coverage == ()
    assert title not in repr(evidence.criteria)
    summary = format_evidence_compact_summary(evidence)
    assert "criteria=0" in summary
    assert "no se identificaron criterios" in summary.lower()
    assert "cobertura del encargo queda sin demostrar" in summary.lower()
    md = format_pr_evidence_markdown(evidence)
    assert "no se identificaron criterios" in md.lower()
    assert "cobertura del encargo queda sin demostrar" in md.lower()
    assert not any(s.runner == "criteria_contract" for s in store.list_step_runs(task_id))


def test_declared_criteria_warn_about_individual_coverage_in_summary_and_pr() -> None:
    contract = parse_criteria_markdown(
        """
        - Criterio (`CA-1`): Verificar flujo
          Vehículo: new-seam-test (`tests/test_flow.py::test_ok`)
          Esencial: sí
        - Criterio (`CA-2`): Inspección visual
          Vehículo: manual-only
          Esencial: sí
        ## Registro de Cobertura Pendiente
        - Falta contraste visual.
        """,
        source_stage="spec",
    )
    evidence = build_verification_evidence(
        stage_id="verify",
        checks=(PASS,),
        criteria=contract,
    )
    summary = format_evidence_compact_summary(evidence)
    assert "criteria=2 (manual_veto=1)" in summary
    assert "cobertura_individual=sin_acreditar" in summary
    assert "no se identificaron criterios" not in summary.lower()
    assert "sin demostrar" not in summary.lower()

    md = format_pr_evidence_markdown(evidence)
    assert "Declaraciones (ID, texto y prueba prevista):" in md
    assert "Verificar flujo" in md
    assert "tests/test_flow.py::test_ok" in md
    assert "Inspección visual" in md
    assert "Falta contraste visual." in md
    assert "criteria:essential-manual-only" in md
    assert "Resultados por criterio:" in md
    assert "no acredita cada criterio" in md.lower()
    assert "no se identificaron criterios" not in md.lower()
    assert "cobertura del encargo queda sin demostrar" not in md.lower()


def test_confirmed_protected_criteria_are_not_reported_as_zero(tmp_path) -> None:
    title = "Filtro con contrato confirmado"
    store, task_id, final, _planning, stages = run_prose_flow(
        tmp_path,
        "sdd",
        "SPEC_DECISION: PROCEED\nFiltro descrito en prosa sin enumerar criterios.",
        title=title,
        use_confirmed=True,
    )
    assert final.status is TaskStatus.COMPLETED, final.error
    assert stages[:2] == ["spec", "build"]
    fresh = store.get_task(task_id)
    evidence = deserialize_verification_evidence(fresh.verification_evidence_json)
    assert evidence is not None and evidence.criteria is not None
    assert [c.id for c in evidence.criteria.criteria] == ["CA-1"]
    summary = format_evidence_compact_summary(evidence)
    assert "criteria=1" in summary
    assert "cobertura_individual=sin_acreditar" in summary
    assert "no se identificaron criterios" not in summary.lower()
    md = format_pr_evidence_markdown(evidence)
    assert "CA-1" in md
    assert "el valor guardado cambia" in md
    assert "tests/test_app.py" in md
    assert "Resultados por criterio:" in md
    assert "no se identificaron criterios" not in md.lower()
