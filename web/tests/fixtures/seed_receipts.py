"""Populate the disposable smoke server's SQLite database with demo receipts."""

import base64
import hashlib
import sys
from pathlib import Path

from compass_factory.adapters.git_worktree import GitWorktreeManager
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
    EvidenceArtifact,
    RiskLevel,
    StepRunInput,
    TamperingReport,
    TaskStatus,
    VerificationEvidence,
)
from compass_factory.core.verification import serialize_verification_evidence
from compass_factory.ports.backlog_store import BacklogItemNotFoundError

_SYNTHETIC_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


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

    # Seed a risk_gate task with valid capture, audit approval, and Base-Red missing module
    risk_task_id = "task-demo-risk-gate"
    if store.get_task(risk_task_id) is None:
        repo_path = Path(repo)
        wt_manager = GitWorktreeManager(db.parent.parent / "worktrees")
        candidate_digest = wt_manager.candidate_digest(repo_path)
        artifacts_dir = db.parent / "artifacts" / risk_task_id
        artifacts_dir.mkdir(parents=True, exist_ok=True)
        capture_path = artifacts_dir / "aprobacion-movil.png"
        capture_path.write_bytes(_SYNTHETIC_PNG)
        capture_sha = hashlib.sha256(_SYNTHETIC_PNG).hexdigest()

        store.create_task(risk_task_id, repo, "Aprobación comprensible en kband")
        store.transition_task(
            risk_task_id,
            TaskStatus.RUNNING,
            current_stage="verify",
            worktree_path=str(repo_path),
            branch_name=f"factory/{risk_task_id}",
        )
        store.record_step_run(
            risk_task_id,
            StepRunInput(
                stage_id="build",
                role="builder",
                runner="agy",
                model="fast",
                attempt=1,
                exit_code=0,
                status="success",
                duration_sec=1.1,
                input_tokens=320,
                output_tokens=140,
                cost_usd=0.015,
                summary=(
                    "Añade resumen ejecutivo de aprobación y capturas clicables antes de mergear."
                ),
            ),
        )
        store.record_step_run(
            risk_task_id,
            StepRunInput(
                stage_id="verify",
                runner="subprocess_checker",
                attempt=1,
                exit_code=0,
                status="success",
                duration_sec=0.9,
            ),
        )
        store.record_step_run(
            risk_task_id,
            StepRunInput(
                stage_id="code_audit",
                role="auditor",
                runner="opencode",
                model="fast",
                attempt=1,
                exit_code=0,
                status="success",
                duration_sec=0.7,
                input_tokens=250,
                output_tokens=90,
                cost_usd=0.01,
                summary="VERDICT: APPROVED",
            ),
        )
        risk_evidence = VerificationEvidence(
            stage_id="verify",
            attempt=1,
            candidate_digest=candidate_digest,
            checks=(
                CheckEvidenceItem("pytest -q", True, 0, 0.5),
                CheckEvidenceItem("ruff check src tests", True, 0, 0.2),
            ),
            all_checks_passed=True,
            tampering=TamperingReport(
                flagged=True,
                modified_test_files=("tests/test_existing.py",),
                reasons=(
                    "destructive edit in pre-existing test file: tests/test_existing.py (-2 lines)",
                ),
            ),
            risk_level=RiskLevel.HIGH_RISK,
            triggered_risk_rules=(
                "max_diff_lines:460>400",
                "test_tampering:destructive edit in pre-existing test file: "
                "tests/test_existing.py (-2 lines)",
            ),
            artifacts=(
                EvidenceArtifact(
                    path="aprobacion-movil.png",
                    kind="screenshot",
                    mime_type="image/png",
                    size_bytes=len(_SYNTHETIC_PNG),
                    sha256=capture_sha,
                    stage_id="verify",
                    attempt=1,
                ),
            ),
            base_red=BaseRedReceipt(
                mode="shadow",
                status=BaseRedStatus.INCONCLUSIVE,
                base_ref="main",
                test_files=("tests/test_approval_new.py",),
                command="pytest -q tests/test_approval_new.py",
                base_exit_code=2,
                candidate_passed=True,
                duration_sec=0.25,
                reason="Pytest collection failed on base_ref (exit 2).",
                error_excerpt=(
                    "tests/test_approval_new.py:1: in <module>\n"
                    "ModuleNotFoundError: No module named 'demo_pkg.core.approval_new'"
                ),
            ),
        )
        store.save_verification_evidence(
            risk_task_id,
            serialize_verification_evidence(risk_evidence),
        )
        store.transition_task(
            risk_task_id,
            TaskStatus.AWAITING_APPROVAL,
            current_stage="risk_gate",
            pr_url="https://github.com/example/demo/pull/101",
        )


if __name__ == "__main__":
    seed(Path(sys.argv[1]), sys.argv[2])
