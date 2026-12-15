"""Populate the disposable smoke server's SQLite database with two demo receipts."""

import sys
from pathlib import Path

from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.core.models import (
    AcceptanceReceipt,
    AcceptanceResult,
    BacklogItemKind,
    BacklogItemStatus,
    BacklogPriority,
    BaseRedReceipt,
    BaseRedStatus,
    CheckEvidenceItem,
    StepRunInput,
    TaskStatus,
    VerificationEvidence,
)
from compass_factory.core.verification import serialize_verification_evidence
from compass_factory.ports.backlog_store import BacklogItemNotFoundError


def seed(db: Path, repo: str) -> None:
    store = SqliteTaskStore(db)
    store.initialize()
    for task_id, title, scenario, criterion, outcome, status in (
        (
            "task-demo-import", "Importar tareas", "importar-fechas",
            "La importación conserva las fechas.", "fail", TaskStatus.FAILED,
        ),
        (
            "task-demo-export", "Exportar tareas", "exportar-lista",
            "El archivo contiene todas las tareas.", "pass", TaskStatus.COMPLETED,
        ),
    ):
        if store.get_task(task_id) is not None:
            continue
        store.create_task(task_id, repo, title)
        store.transition_task(task_id, TaskStatus.RUNNING, current_stage="verify")
        base_red = (
            BaseRedReceipt(
                mode="shadow",
                status=BaseRedStatus.FAIL_THEN_PASS,
                base_ref="main",
                test_files=("tests/test_export.py",),
                command="pytest -q tests/test_export.py",
                base_exit_code=1,
                candidate_passed=True,
                duration_sec=0.35,
                reason="Candidate tests failed on base_ref and passed on candidate.",
            )
            if outcome == "pass"
            else None
        )
        evidence = VerificationEvidence(
            stage_id="verify",
            checks=(CheckEvidenceItem("pytest", True, 0, 0.4),),
            acceptance=AcceptanceReceipt(
                mode="enforce",
                status=outcome,
                fingerprint="ab" * 32,
                results=(AcceptanceResult(scenario, criterion, outcome, 0.25, ""),),
                candidate=("cd" if outcome == "pass" else "ef") * 32,
            ),
            base_red=base_red,
        )
        store.save_verification_evidence(task_id, serialize_verification_evidence(evidence))
        store.transition_task(task_id, status)

    # Seed a FAILED task with step runs and a linked QUEUED backlog item for retry E2E
    retry_task_id = "task-demo-retry"
    if store.get_task(retry_task_id) is None:
        store.create_task(retry_task_id, repo, "Recuperar flujo fallido")
        store.transition_task(
            retry_task_id,
            TaskStatus.RUNNING,
            current_stage="code_audit",
            branch_name=f"factory/{retry_task_id}",
        )
        store.record_step_run(
            retry_task_id,
            StepRunInput(
                stage_id="build",
                role="builder",
                runner="agy",
                model="fast",
                attempt=1,
                exit_code=0,
                status="success",
                duration_sec=1.2,
                input_tokens=400,
                output_tokens=150,
                cost_usd=0.02,
                summary="Built initial candidate",
            ),
        )
        store.record_step_run(
            retry_task_id,
            StepRunInput(
                stage_id="code_audit",
                role="auditor",
                runner="opencode",
                model="fast",
                attempt=1,
                exit_code=0,
                status="failure",
                duration_sec=0.8,
                input_tokens=300,
                output_tokens=100,
                cost_usd=0.01,
                summary="VERDICT: REQUEST_CHANGES\nMissing regression test.",
            ),
        )
        store.transition_task(
            retry_task_id,
            TaskStatus.FAILED,
            current_stage="code_audit",
            error="VERDICT: REQUEST_CHANGES\nMissing regression test.",
        )
    try:
        store.get_backlog_item("bl-demo-retry")
    except BacklogItemNotFoundError:
        store.create_backlog_item(
            item_id="bl-demo-retry",
            repo_alias="demo",
            repo_path=repo,
            title="Recuperar flujo fallido",
            kind=BacklogItemKind.FEATURE,
            summary="Spec fallida en auditoría lista para reintentar",
            priority=BacklogPriority.P1,
            status=BacklogItemStatus.QUEUED,
            task_id=retry_task_id,
        )


if __name__ == "__main__":
    seed(Path(sys.argv[1]), sys.argv[2])
