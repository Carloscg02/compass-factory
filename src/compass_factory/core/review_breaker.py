"""Stop an order that keeps being rejected before paying for another build."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from compass_factory.core.audit_findings import INCONCLUSIVE_PREFIX
from compass_factory.core.models import PipelineStageConfig, StageKind, StepRunRecord
from compass_factory.core.workflows import expects_audit_verdict, is_decision_gate_stage

RUNNER = "review_breaker"
DEFAULT_REJECTIONS = 2
MAX_CORRECTIONS = 5
CHECK_RUNNERS = frozenset({"subprocess_checker", "docker_checker"})
BASE_COLLECTION_BLOCKED = "Pytest collection blocked on the untouched base"
_ACCEPTED = frozenset({"success", "skipped_passive"})
_FAILED_CHECK = re.compile(
    r"^(?:Command `(.+)` failed \(exit_code=-?\d+\):|- \[FAIL\] (\S+) · .*)$", re.M
)
_REASONS = {
    "limit": "se alcanzó el límite de construcciones rechazadas",
    "no_progress": "la causa se repite sin evidencia de resolución",
    "new_critical": "apareció un fallo crítico nuevo tras corregir",
    "balance": "el saldo no alcanza para corregir y volver a revisar",
}
_OPTIONS = (
    ("continue", "Continuar con tope", "Autoriza un número limitado de correcciones."),
    ("split", "Dividir", "Aparca el trabajo para repartir el encargo en Discovery."),
    ("change_model", "Cambiar modelo", "Continúa con tope y otro modelo para el rol elegido."),
    ("park", "Aparcar", "Conserva todo y deja la decisión para más tarde."),
    ("rescue", "Rescatar", "Vincula un commit que ya resolvió el encargo fuera de la fábrica."),
)


@dataclass(frozen=True, slots=True)
class ReviewStop:
    reasons: tuple[str, ...]
    rejections: int
    limit: int
    calls_left: int | None


def is_infrastructure_exit(code: int | None) -> bool:
    """The command never judged the candidate. Same rule as the acceptance evaluator."""
    return code is not None and (code < 0 or code in {125, 126, 127})


def is_base_collection_blocked(step: StepRunRecord) -> bool:
    """Recognize the orchestrator receipt, independent of check output or historical errors."""
    return (
        step.runner in CHECK_RUNNERS
        and step.status == "failure"
        and step.exit_code == 2
        and step.summary == BASE_COLLECTION_BLOCKED
    )


def is_review_stage(stage: PipelineStageConfig | None) -> bool:
    return stage is not None and (
        stage.kind == StageKind.COMMAND
        or (stage.kind == StageKind.AGENT and expects_audit_verdict(stage))
    )


def failure_cause(step: StepRunRecord, *, command: bool, audit: bool) -> str | None:
    """Cause of a failed step. Only checks and audit judged the candidate."""
    if command:
        if step.runner not in CHECK_RUNNERS:
            return None
        blocked = is_infrastructure_exit(step.exit_code) or is_base_collection_blocked(step)
        return "infrastructure" if blocked else "checks"
    if (step.error or "").startswith(INCONCLUSIVE_PREFIX):
        return "protocol"
    if step.exit_code != 0 or step.error:
        return "infrastructure"
    return "audit" if audit and step.role is not None else None


def rejects_candidate(step: StepRunRecord, stage: PipelineStageConfig | None) -> bool:
    """Use the configured stage for decisions, never a guess from the recorded role."""
    if not is_review_stage(stage) or step.status not in {"failure", "escalate"}:
        return False
    cause = failure_cause(
        step, command=stage.kind == StageKind.COMMAND, audit=stage.kind == StageKind.AGENT
    )
    return cause in {"checks", "audit"}


def is_build_stage(stage: PipelineStageConfig | None) -> bool:
    return (
        stage is not None
        and stage.kind == StageKind.AGENT
        and not stage.read_only
        and not is_decision_gate_stage(stage)
        and stage.id != "consolidate"
    )


def _builds(step: StepRunRecord, stage: PipelineStageConfig | None) -> bool:
    return is_build_stage(stage) and step.role is not None


def _rejections(
    steps: Sequence[StepRunRecord], stages: Sequence[PipelineStageConfig]
) -> list[StepRunRecord]:
    """One entry per rejected build, whichever review rejected it."""
    by_id = {stage.id: stage for stage in stages}
    rejected: list[StepRunRecord] = []
    pending = True
    for step in steps:
        stage = by_id.get(step.stage_id)
        if _builds(step, stage):
            pending = True
        elif rejects_candidate(step, stage):
            if pending:
                rejected.append(step)
            pending = False
    return rejected


def count_rejections(
    steps: Sequence[StepRunRecord], stages: Sequence[PipelineStageConfig]
) -> int:
    return len(_rejections(steps, stages))


def is_new_rejection(
    steps: Sequence[StepRunRecord], stages: Sequence[PipelineStageConfig]
) -> bool:
    """False when the same build was only reviewed again."""
    rejected = _rejections(steps, stages)
    return bool(rejected) and rejected[-1].id == steps[-1].id


def awaits_correction(
    steps: Sequence[StepRunRecord], stages: Sequence[PipelineStageConfig]
) -> bool:
    """Some review rejected the work and neither it nor a new plan has settled that since."""
    open_reviews: dict[str, bool] = {}
    by_id = {stage.id: stage for stage in stages}
    for step in steps:
        stage = by_id.get(step.stage_id)
        if rejects_candidate(step, stage):
            open_reviews[step.stage_id] = True
        elif is_review_stage(stage) and step.status in _ACCEPTED:
            open_reviews[step.stage_id] = False
        elif step.role and step.status == "success" and stage and is_decision_gate_stage(stage):
            open_reviews.clear()
    return any(open_reviews.values())


def open_check_failure(
    steps: Sequence[StepRunRecord], stages: Sequence[PipelineStageConfig]
) -> StepRunRecord | None:
    """Failed check that the next build still has to correct."""
    by_id = {stage.id: stage for stage in stages}
    failed = None
    for step in steps:
        stage = by_id.get(step.stage_id)
        if rejects_candidate(step, stage):
            failed = step if stage.kind == StageKind.COMMAND else failed
        elif step.role and step.status == "success" and stage and is_decision_gate_stage(stage):
            failed = None
        elif failed and step.stage_id == failed.stage_id and step.status in _ACCEPTED:
            failed = None
    return failed


def _causes(step: StepRunRecord) -> set[str]:
    return {command or scenario for command, scenario in _FAILED_CHECK.findall(step.error or "")}


def _repeats(rejected: list[StepRunRecord], report: dict | None) -> bool:
    """Only targeted evidence counts as progress, never wording or a shorter list."""
    earlier = [step for step in rejected[:-1] if step.stage_id == rejected[-1].stage_id]
    if not earlier:
        return False
    if report is None:
        before, now = _causes(earlier[-1]), _causes(rejected[-1])
        return not before or not now or bool(before & now)
    if not report.get("structured"):
        return True
    return not report["resolved"] and any(item["state"] != "new" for item in report["open"])


def evaluate(
    steps: Sequence[StepRunRecord],
    stages: Sequence[PipelineStageConfig],
    report: dict | None,
    *,
    limit: int,
    calls_left: int | None,
    calls_needed: int,
) -> ReviewStop | None:
    """Decide after a rejection. The report belongs to that same review, if it was an audit."""
    rejected = _rejections(steps, stages)
    reasons = []
    if len(rejected) >= limit:
        reasons.append("limit")
    if _repeats(rejected, report):
        reasons.append("no_progress")
    if len(rejected) > 1 and any(
        item["severity"] == "CRITICAL" and item["state"] in {"new", "regression"}
        for item in (report or {}).get("open", ())
    ):
        reasons.append("new_critical")
    if calls_left is not None and calls_left < calls_needed:
        reasons.append("balance")
    if not reasons:
        return None
    return ReviewStop(tuple(reasons), len(rejected), limit, calls_left)


def calls_to_review(
    stages: Sequence[PipelineStageConfig], start: PipelineStageConfig, rejecting: str
) -> int:
    """Agent calls needed to correct and reach an independent verdict again."""
    enabled = [stage for stage in stages if stage.enabled]
    last = max(
        index
        for index, stage in enumerate(enabled)
        if stage.id == rejecting
        or (stage.kind == StageKind.AGENT and expects_audit_verdict(stage))
    )
    return sum(stage.kind == StageKind.AGENT for stage in enabled[enabled.index(start) : last + 1])


def format_stop(stop: ReviewStop, revision: str | None) -> str:
    """Readable in the thread and stable enough to be read back."""
    fields = [
        f"rechazos={stop.rejections}/{stop.limit}",
        f"motivos={','.join(stop.reasons)}",
        f"revision={revision or 'desconocida'}",
    ]
    if stop.calls_left is not None:
        fields.append(f"llamadas={stop.calls_left}")
    return "Revisión en pausa · " + " · ".join(fields)


def explain_stop(stop: ReviewStop) -> str:
    reasons = "; ".join(_REASONS[reason] for reason in stop.reasons)
    text = (
        f"Revisión en pausa antes de otra construcción. Construcciones rechazadas: "
        f"{stop.rejections} (límite {stop.limit}). Motivo: {reasons}."
    )
    if "balance" in stop.reasons:
        text += " Amplía el saldo con factory budget-grant antes de continuar."
    return text


def current_pause(steps: Sequence[StepRunRecord], reports: Sequence[dict]) -> dict | None:
    """Describe the pause awaiting a decision. Parking keeps it open."""
    for index in range(len(steps) - 1, -1, -1):
        step = steps[index]
        if step.runner == "human_governance" and step.status == "parked":
            continue
        if step.runner != RUNNER:
            return None
        fields = dict(
            part.split("=", 1) for part in (step.summary or "").split(" · ") if "=" in part
        )
        rejections, _, limit = fields["rechazos"].partition("/")
        reasons = fields["motivos"].split(",")
        audit = next((r for r in reversed(reports) if r["step_id"] < step.id), None)
        last = steps[index - 1]
        return dict(
            id=step.id,
            stage=step.stage_id,
            reasons=reasons,
            explanation="; ".join(_REASONS[reason] for reason in reasons),
            rejections=int(rejections),
            limit=int(limit),
            revision=fields["revision"],
            calls_left=int(fields["llamadas"]) if "llamadas" in fields else None,
            audit_step=audit["step_id"] if audit else None,
            detail=last.error or last.summary,
            max_corrections=MAX_CORRECTIONS,
            options=[dict(id=i, label=label, description=text) for i, label, text in _OPTIONS],
        )
    return None


def validate_corrections(value: object) -> int:
    if type(value) is not int or not 1 <= value <= MAX_CORRECTIONS:
        raise ValueError(f"Indica entre 1 y {MAX_CORRECTIONS} correcciones.")
    return value


def reviews_block_merge(
    steps: Sequence[StepRunRecord], stages: Sequence[PipelineStageConfig]
) -> bool:
    """Require every review to have accepted the last build. Skipping one authorizes nothing."""
    enabled = [stage for stage in stages if stage.enabled]
    for position, stage in enumerate(enabled):
        if not is_review_stage(stage):
            continue
        runs = [
            index
            for index, step in enumerate(steps)
            if step.stage_id == stage.id
            and (step.runner in CHECK_RUNNERS if stage.kind == StageKind.COMMAND else step.role)
        ]
        if not runs or steps[runs[-1]].status not in _ACCEPTED:
            return True
        earlier = {item.id: item for item in enabled[:position]}
        builders = [i for i, item in enumerate(enabled[:position]) if is_build_stage(item)]
        rebuilding = {item.id for item in enabled[: builders[-1] + 1]} if builders else set()
        for step in steps[runs[-1] + 1 :]:
            # A build that was ordered counts even if its worker died before recording it.
            ordered = step.runner == "human_governance" and (
                step.status == "feedback"
                or (step.status == "retry" and step.stage_id in rebuilding)
            )
            if ordered or _builds(step, earlier.get(step.stage_id)):
                return True
    return False


def resumable_stages(stages: Sequence[PipelineStageConfig], rejecting: str) -> set[str]:
    """Stages that lead back through the review that rejected the work."""
    enabled = [stage for stage in stages if stage.enabled]
    order = [stage.id for stage in enabled]
    if rejecting in order:
        return set(order[: order.index(rejecting) + 1])
    # The workflow changed after the pause. Building again passes through whatever review is left.
    builder = next((i for i, stage in enumerate(enabled) if is_build_stage(stage)), -1)
    return set(order[: builder + 1])
