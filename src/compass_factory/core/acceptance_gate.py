"""Acceptance policy and receipts. No provider calls or model-based scoring."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Iterable
from dataclasses import asdict, replace
from pathlib import Path

from compass_factory.core.acceptance import evaluate, fingerprint, format_feedback
from compass_factory.core.fsm import InvalidStateTransitionError
from compass_factory.core.models import (
    AcceptanceConfig,
    AcceptanceReceipt,
    AcceptanceResult,
    StageCheckReport,
    StepRunInput,
    StepRunRecord,
    WorktreeSnapshot,
)
from compass_factory.ports.task_store import TaskStorePort
from compass_factory.ports.worktree_manager import WorktreeManagerPort


def public_criteria(policy: AcceptanceConfig, *, auditor: bool) -> str:
    """Expose the outcome contract, not the oracle or previous reviews."""
    if policy.mode != "enforce":
        return ""
    lines = [""] if auditor else ["", "Required observable outcomes:"]
    if not auditor:  # Auditors already have the public criteria in the receipt.
        lines.extend(f"- {s.id}: {s.criterion}" for s in policy.scenarios)
    if auditor:
        lines.extend(
            [
                "Distinguish a demonstrated defect from an improvement. Non-blocking warnings "
                "or suggestions alone should end in VERDICT: APPROVED.",
                "For REQUEST_CHANGES cite a concrete reproduction or consequence on its own line: "
                "BLOCKER: <scenario-id> <evidence> or BLOCKER: RISK <evidence> for a material "
                "risk outside the suite. Passing scenarios do not rule out other defects.",
            ]
        )
    return "\n".join(lines)


def has_blocker(output: str, policy: AcceptanceConfig) -> bool:
    """A cited concern warrants a bounded repair; it is not proof of failure."""
    allowed = {"RISK", *(s.id for s in policy.scenarios)}
    for line in output.splitlines():
        match = re.fullmatch(r"BLOCKER:\s+(\S+)\s+\S.*", line.strip())
        if match and match[1] in allowed:
            return True
    return False


def needs_operator(
    output: str,
    policy: AcceptanceConfig,
    steps: list[StepRunRecord],
    stage_id: str,
    allow_repair: bool,
) -> bool:
    """One grounded repair per review stage and human-feedback cycle."""
    if not allow_repair or not has_blocker(output, policy):
        return True
    # Called after recording the current rejection. Never inject prior reviews.
    for step in reversed(steps[:-1]):
        if step.runner == "human_governance" and step.status == "feedback":
            break
        if step.stage_id == stage_id and step.status == "failure":
            return True
    return False


def candidate_digest(snapshot: WorktreeSnapshot) -> str:
    """Hash tracked and new file contents independently of absolute workspace paths."""
    files = snapshot.tracked_files | snapshot.untracked_files
    return digest_entries(
        (path, hashlib.sha256(files[path]).digest(), path in snapshot.symlinks)
        for path in sorted(files)
    )


def digest_entries(entries: Iterable[tuple[str, bytes, bool]]) -> str:
    """Combine file digests in relative path order, independent of Git staging state."""
    digest = hashlib.sha256()
    for path, file_digest, symlink in entries:
        if symlink:
            path += "/"  # A regular file path never ends in a slash.
        digest.update(path.encode("utf-8", "surrogateescape") + b"\0")
        digest.update(file_digest)
    return digest.hexdigest()


class AcceptanceGate:
    def __init__(self, store: TaskStorePort, worktrees: WorktreeManagerPort) -> None:
        self.store = store
        self.worktrees = worktrees

    def check_policy(self, task_id: str, policy: AcceptanceConfig | None) -> None:
        """Pin the enforced policy at first execution, including across approvals/restarts."""
        pins = [
            step
            for step in self.store.list_step_runs(task_id)
            if step.runner == "acceptance_policy"
        ]
        if pins:
            if policy is None or pins[0].summary != fingerprint(policy):
                raise InvalidStateTransitionError(
                    "Acceptance policy changed. Restore the original suite before resuming."
                )
        elif policy and policy.mode == "enforce":
            self.store.record_step_run(
                task_id,
                StepRunInput(
                    stage_id="acceptance_policy",
                    runner="acceptance_policy",
                    summary=fingerprint(policy),
                ),
            )

    def observe(
        self,
        task_id: str,
        policy: AcceptanceConfig,
        workspace: Path,
        run: Callable[[str], StageCheckReport],
        phase: str,
    ) -> AcceptanceReceipt:
        """Observe a candidate and append a compact trace separate from workflow retries."""
        before = self.worktrees.capture_snapshot(workspace)
        receipt = evaluate(policy, run)
        after = self.worktrees.capture_snapshot(workspace)
        receipt = replace(receipt, candidate=candidate_digest(before))
        if before != after:
            self.worktrees.restore_snapshot(workspace, before)
            if self.worktrees.capture_snapshot(workspace) != before:
                raise InvalidStateTransitionError("Could not restore the evaluation workspace.")
            mutation = AcceptanceResult(
                "_workspace",
                "Evaluator must leave candidate files unchanged.",
                "error",
                0.0,
                "Candidate changed while evaluating.",
            )
            receipt = replace(receipt, status="error", results=(*receipt.results, mutation))
        self.store.record_step_run(
            task_id,
            StepRunInput(
                stage_id="acceptance",
                runner="acceptance",
                attempt=1
                + sum(s.runner == "acceptance" for s in self.store.list_step_runs(task_id)),
                status=receipt.status,
                exit_code={"pass": 0, "fail": 1, "error": 2}[receipt.status],
                duration_sec=sum(item.duration_sec for item in receipt.results),
                summary=json.dumps({"phase": phase, **asdict(receipt)}, ensure_ascii=False),
                error=format_feedback(receipt) if receipt.status != "pass" else None,
            ),
        )
        return receipt
