"""Populate the disposable smoke server's SQLite database with two demo receipts."""

import sys
from pathlib import Path

from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.core.models import (
    AcceptanceReceipt,
    AcceptanceResult,
    BaseRedReceipt,
    BaseRedStatus,
    CheckEvidenceItem,
    TaskStatus,
    VerificationEvidence,
)
from compass_factory.core.verification import serialize_verification_evidence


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


if __name__ == "__main__":
    seed(Path(sys.argv[1]), sys.argv[2])
