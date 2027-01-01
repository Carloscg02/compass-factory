"""Stop an order that keeps being rejected before paying for another build."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from compass_factory.core.audit_findings import INCONCLUSIVE_PREFIX
from compass_factory.core.models import PipelineStageConfig, StageKind, StepRunRecord
from compass_factory.core.workflows import expects_audit_verdict, is_decision_gate_stage

RUNNER = "review_breaker"
CALL_BUDGET_PREFIX = "Pausa por llamadas"
DEFAULT_REJECTIONS = 2
MAX_CORRECTIONS = 5
CHECK_RUNNERS = frozenset({"subprocess_checker", "docker_checker"})
BASE_COLLECTION_BLOCKED = "Pytest collection blocked on the untouched base"
_ACCEPTED = frozenset({"success", "skipped_passive"})
_FAILED_CHECK = re.compile(r"^(?:FAILED (\S+)|- \[FAIL\] (\S+) · .*)", re.M)
_REASONS = {
    "limit": "se alcanzó el límite de construcciones rechazadas",
    "cap": "se agotaron las correcciones autorizadas",
    "checks": "las pruebas siguen fallando tras varias correcciones seguidas",
    "no_progress": "la causa se repite sin evidencia de resolución",
    "new_critical": "apareció un fallo crítico nuevo tras corregir",
    "balance": "el saldo no alcanza para corregir y volver a revisar",
}
_OPTIONS = (
    (
        "continue",
        "Continuar con tope",
        "Autoriza una corrección más y añade las llamadas que falten.",
    ),
    ("split", "Dividir", "Aparca el trabajo para repartir el encargo en Discovery."),
    ("change_model", "Cambiar modelo", "Continúa con tope y otro modelo para el rol elegido."),
    ("park", "Dejarla aquí", "Conserva todo y deja la decisión para más tarde."),
    ("rescue", "Rescatar", "Vincula un commit que ya resolvió el encargo fuera de la fábrica."),
)
_BUDGET_OPTIONS = (
    ("continue", "Continuar con 5 más", "Añade 5 llamadas y reanuda desde la etapa pendiente."),
    ("park", "Dejarla aquí", "Conserva el trabajo y deja la tarea en pausa."),
)


@dataclass(frozen=True, slots=True)
class ReviewStop:
    reasons: tuple[str, ...]
    rejections: int
    limit: int
    calls_left: int | None
    failed: tuple[str, ...] = ()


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


def is_call_budget_pause(step: StepRunRecord) -> bool:
    """A call-limit pause, never the token circuit breaker sharing its runner name."""
    if step.runner != "budget_breaker" or step.status not in {"paused", "failure"}:
        return False
    return step.status == "failure" or (step.summary or "").startswith(CALL_BUDGET_PREFIX)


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
    steps: Sequence[StepRunRecord],
    stages: Sequence[PipelineStageConfig],
    *,
    checks: bool = False,
) -> list[StepRunRecord]:
    """One entry per build that an audit rejected. Failed checks have their own cap."""
    by_id = {stage.id: stage for stage in stages}
    rejected: list[StepRunRecord] = []
    pending = True
    for step in steps:
        stage = by_id.get(step.stage_id)
        if _builds(step, stage):
            pending = True
        elif rejects_candidate(step, stage) and (checks or stage.kind == StageKind.AGENT):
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
    rejected = _rejections(steps, stages, checks=True)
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


def build_session(
    steps: Sequence[StepRunRecord],
    stages: Sequence[PipelineStageConfig],
    stage: PipelineStageConfig,
    *,
    runner: str,
    model: str,
) -> str | None:
    """Conversation that a correction continues: the last build of the same agent and plan.

    Reviews never continue one. Their value is looking at the work without having done it.
    """
    if not is_build_stage(stage):
        return None
    by_id = {item.id: item for item in stages}
    for step in reversed(steps):
        if not step.role or step.runner == "operational_context":
            continue
        if step.stage_id == stage.id:
            same = step.status == "success" and (step.runner, step.model) == (runner, model)
            return step.session_id if same else None
        other = by_id.get(step.stage_id)
        if other and is_decision_gate_stage(other):
            return None  # There is a new plan.
    return None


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


def _check_exhausted(
    steps: Sequence[StepRunRecord], stages: Sequence[PipelineStageConfig]
) -> bool:
    """The last check used its retries in a row, since it passed or the operator intervened."""
    stage = next((stage for stage in stages if stage.id == steps[-1].stage_id), None)
    if stage is None:
        return False
    count = 0
    for step in reversed(steps):
        if step.runner == "human_governance" and step.status in {"retry", "feedback"}:
            break
        if step.stage_id != steps[-1].stage_id:
            continue
        if step.status in _ACCEPTED:
            break
        count += rejects_candidate(step, stage)
    return count > stage.max_retries


def _cap_used(
    steps: Sequence[StepRunRecord], stages: Sequence[PipelineStageConfig], corrections: int
) -> bool | None:
    """Builds since the last pause against the operator's cap. None when it no longer applies."""
    by_id = {stage.id: stage for stage in stages}
    builds = 0
    for step in reversed(steps):
        if step.runner == RUNNER:
            return builds >= corrections
        if step.runner == "human_governance" and step.status == "feedback":
            return None  # The operator asked for something else after that.
        builds += step.status == "success" and _builds(step, by_id.get(step.stage_id))
    return None


def _repeats(rejected: list[StepRunRecord], report: dict) -> bool:
    """Only targeted evidence counts as progress, never wording or a shorter list."""
    if not any(step.stage_id == rejected[-1].stage_id for step in rejected[:-1]):
        return False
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
    corrections: int | None = None,
) -> ReviewStop | None:
    """Decide after a rejection. The report belongs to that same review, if it was an audit.

    The operator's corrections after a pause count every build, whatever rejected it.
    """
    rejected = _rejections(steps, stages)
    reasons = []
    failed: tuple[str, ...] = ()
    cap = _cap_used(steps, stages, corrections) if corrections else None
    if report is None:
        if cap is None and _check_exhausted(steps, stages):
            reasons.append("checks")
        found = _FAILED_CHECK.findall(steps[-1].error or "")
        failed = tuple(dict.fromkeys(test or scenario for test, scenario in found))
    else:
        if len(rejected) >= limit:
            reasons.append("limit")
        if _repeats(rejected, report):
            reasons.append("no_progress")
    if cap and "limit" not in reasons:
        reasons.append("cap")
    if report is not None and len(rejected) > 1 and any(
        item["severity"] == "CRITICAL" and item["state"] in {"new", "regression"}
        for item in report.get("open", ())
    ):
        reasons.append("new_critical")
    if calls_left is not None and calls_left < calls_needed:
        reasons.append("balance")
    if not reasons:
        return None
    return ReviewStop(tuple(reasons), len(rejected), limit, calls_left, failed)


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
    text = "Revisión en pausa antes de otra construcción. "
    if stop.rejections >= stop.limit:
        text += f"Construcciones rechazadas: {stop.rejections} (límite {stop.limit}). "
    text += f"Motivo: {reasons}."
    if stop.failed:
        more = f" y {len(stop.failed) - 3} más" if len(stop.failed) > 3 else ""
        text += f" Falla {', '.join(stop.failed[:3])}{more}."
    if "balance" in stop.reasons:
        text += " Continúa desde la web para ampliar la tarea."
    return text


def format_budget_pause(
    *, used: int, limit: int, remaining: int, revision: str | None = None
) -> str:
    fields = [
        f"usadas={used}",
        f"limite={limit}",
        f"llamadas={remaining}",
        f"revision={revision or 'desconocida'}",
    ]
    return "Pausa por llamadas · " + " · ".join(fields)


def _fields(text: str | None) -> dict[str, str]:
    return dict(part.split("=", 1) for part in (text or "").split(" · ") if "=" in part)


def current_pause(steps: Sequence[StepRunRecord], reports: Sequence[dict]) -> dict | None:
    """Describe the pause awaiting a decision. Parking keeps it open."""
    for index in range(len(steps) - 1, -1, -1):
        step = steps[index]
        if step.runner == "human_governance" and step.status == "parked":
            continue
        if step.runner == "budget_breaker" and step.status in {"paused", "failure"}:
            if not is_call_budget_pause(step):
                return None
            fields = _fields(step.summary)
            last = steps[index - 1] if index else step
            used = int(fields.get("usadas", 0))
            limit = int(fields.get("limite", 0))
            remaining = int(fields.get("llamadas", 0))
            return dict(
                id=step.id,
                kind="call_budget",
                stage=step.stage_id,
                reasons=["balance"],
                explanation="Se agotó el límite de llamadas de la tarea.",
                rejections=0,
                limit=0,
                revision=fields.get("revision", "desconocida"),
                calls_left=remaining,
                calls_used=used,
                calls_limit=limit,
                calls_remaining=remaining,
                audit_step=None,
                detail=last.error or last.summary or step.error or step.summary,
                max_corrections=1,
                options=[
                    dict(id=i, label=label, description=text) for i, label, text in _BUDGET_OPTIONS
                ],
            )
        if step.runner != RUNNER:
            return None
        fields = _fields(step.summary)
        rejections, _, limit = fields["rechazos"].partition("/")
        reasons = fields["motivos"].split(",")
        audit = next((r for r in reversed(reports) if r["step_id"] < step.id), None)
        last = steps[index - 1]
        return dict(
            id=step.id,
            kind="review",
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
