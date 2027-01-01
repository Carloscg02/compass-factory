"""Pure domain logic for FAILED task diagnostics, target stage recommendation, and retry state."""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from compass_factory.core.audit_findings import INCONCLUSIVE_PREFIX
from compass_factory.core.base_failure import BASE_NOTICE
from compass_factory.core.models import (
    DeliveryEffectsSummary,
    FailureCause,
    PipelineStageConfig,
    RecoverableChangesSummary,
    RetryStageOption,
    RoleRoutingConfig,
    StageKind,
    StepRunRecord,
    TaskRecord,
    TaskRetryDiagnostics,
    TaskStatus,
    WorktreeIntegrityStatus,
)
from compass_factory.core.quota import is_hard_quota_exhausted
from compass_factory.core.review_breaker import (
    is_review_stage,
    rejects_candidate,
    resumable_stages,
)
from compass_factory.core.verification import (
    deserialize_verification_evidence,
    format_evidence_compact_summary,
)
from compass_factory.core.workflows import (
    ROLE_LEGACY_FALLBACKS,
    apply_role_legacy_fallbacks,
    deserialize_role_overrides,
    expects_audit_verdict,
    is_decision_gate_stage,
)

DELIVERY_RETRY_STAGE_ID = "delivery"
RECOVERABLE_TASK_STATUSES: frozenset[TaskStatus] = frozenset(
    {TaskStatus.FAILED, TaskStatus.CANCELLED}
)
_NON_EXEC_RUNNERS: frozenset[str] = frozenset(
    {
        "human_governance",
        "early_feedback",
        "operational_context",
        "criteria_contract",
        "dependency_gate",
        "worker_recovery",
        "budget_breaker",
        "review_breaker",
        "order_contract",
        "final_audit",
        "brain_gate",
    }
)


class RetryIntegrityError(ValueError):
    """Raised when a retry violates worktree, base revision, or workflow integrity checks."""


def _find_builder_stage(stages: Sequence[PipelineStageConfig]) -> PipelineStageConfig | None:
    for stage in stages:
        if (
            stage.enabled
            and stage.kind == StageKind.AGENT
            and not stage.read_only
            and not is_decision_gate_stage(stage)
            and stage.id != "consolidate"
        ):
            return stage
    for stage in stages:
        if stage.enabled and stage.id in {"build", "implement"}:
            return stage
    return None


def _find_planner_stage(stages: Sequence[PipelineStageConfig]) -> PipelineStageConfig | None:
    for stage in stages:
        if stage.enabled and is_decision_gate_stage(stage):
            return stage
    for stage in stages:
        if stage.enabled and stage.id in {"spec", "explore"}:
            return stage
    return None


def _find_audit_stage(stages: Sequence[PipelineStageConfig]) -> PipelineStageConfig | None:
    for stage in stages:
        if stage.enabled and stage.kind == StageKind.AGENT and expects_audit_verdict(stage):
            return stage
    return None


def _find_command_stage(stages: Sequence[PipelineStageConfig]) -> PipelineStageConfig | None:
    for stage in stages:
        if stage.enabled and stage.kind == StageKind.COMMAND:
            return stage
    return None


def classify_failure_cause(
    task: TaskRecord,
    step_runs: Sequence[StepRunRecord],
    stages: Sequence[PipelineStageConfig],
) -> FailureCause:
    """Deterministically classify the cause of failure for a task."""
    err_text = (task.error or "").strip()
    err_lower = err_text.lower()
    stage_map = {stage.id: stage for stage in stages}

    # It quotes the reviewer, whose words must not be read as any other failure.
    if err_text.startswith(INCONCLUSIVE_PREFIX):
        return FailureCause.AUDIT
    if err_text.startswith(BASE_NOTICE):  # It quotes the names of the tests.
        return FailureCause.CHECK

    if "blocked by failed/cancelled dependency" in err_lower:
        return FailureCause.DEPENDENCY

    for step in reversed(step_runs):
        if step.runner == "dependency_gate" and step.status == "failure":
            return FailureCause.DEPENDENCY
        if step.runner == "pr_delivery" and step.status == "failure":
            return FailureCause.DELIVERY
        if step.runner == "git_sync" and step.status == "failure":
            return FailureCause.GIT_SYNC
        if step.runner in {"human_governance", "worker_recovery"}:
            continue
        break

    if err_lower.startswith("pr delivery failed") or "deliver_pr" in err_lower:
        return FailureCause.DELIVERY
    if "pre-push git sync failed" in err_lower or "merge conflict with" in err_lower:
        return FailureCause.GIT_SYNC

    if is_hard_quota_exhausted(err_text) or "cooldown" in err_lower or "429" in err_lower:
        return FailureCause.AGENT

    failed_stage = stage_map.get(task.current_stage)
    if failed_stage is not None:
        if failed_stage.kind == StageKind.AGENT and expects_audit_verdict(failed_stage):
            return FailureCause.AUDIT
        if failed_stage.kind == StageKind.COMMAND:
            return FailureCause.CHECK
        if failed_stage.kind == StageKind.GATE:
            return FailureCause.DELIVERY
        if failed_stage.kind == StageKind.AGENT:
            return FailureCause.AGENT

    if "verdict:" in err_lower or "request_changes" in err_lower or "rejected" in err_lower:
        return FailureCause.AUDIT
    return FailureCause.UNKNOWN


def _stage_option(
    stage: PipelineStageConfig,
    *,
    label: str,
    description: str,
    recommended: bool = False,
) -> RetryStageOption:
    return RetryStageOption(
        stage_id=stage.id,
        label=label,
        description=description,
        recommended=recommended,
        delivery_only=False,
        clean_audit=(stage.kind == StageKind.AGENT and expects_audit_verdict(stage)),
    )


def propose_retry_targets(
    *,
    task: TaskRecord,
    cause: FailureCause,
    stages: Sequence[PipelineStageConfig],
    repeat_review: bool = False,
) -> tuple[str | None, str, tuple[RetryStageOption, ...]]:
    """Propose the recommended target stage and valid alternatives based on failure cause."""
    enabled_stages = tuple(stage for stage in stages if stage.enabled)
    stage_map = {stage.id: stage for stage in enabled_stages}
    current_stage = stage_map.get(task.current_stage)
    builder_stage = _find_builder_stage(enabled_stages)
    planner_stage = _find_planner_stage(enabled_stages)
    audit_stage = _find_audit_stage(enabled_stages)
    command_stage = _find_command_stage(enabled_stages)

    options: list[RetryStageOption] = []
    seen: set[str] = set()

    def _add(opt: RetryStageOption) -> None:
        if opt.stage_id not in seen:
            seen.add(opt.stage_id)
            options.append(opt)

    recommended_stage: str | None = None
    recommended_reason = ""

    if cause in {FailureCause.DELIVERY, FailureCause.GIT_SYNC}:
        recommended_stage = DELIVERY_RETRY_STAGE_ID
        recommended_reason = (
            "La implementación y verificación ya terminaron; conviene reintentar solo "
            "la entrega pendiente tras comprobar los efectos previos."
        )
        _add(
            RetryStageOption(
                stage_id=DELIVERY_RETRY_STAGE_ID,
                label="Reintentar solo entrega pendiente",
                description=(
                    "Verifica commit/rama/PR existentes y reanuda sincronización/entrega "
                    "sin repetir etapas previas."
                ),
                recommended=True,
                delivery_only=True,
            )
        )
        if current_stage is not None:
            _add(
                _stage_option(
                    current_stage,
                    label=f"Reejecutar {current_stage.id}",
                    description=f"Reanudar desde la etapa '{current_stage.id}'.",
                )
            )
        if command_stage is not None:
            _add(
                _stage_option(
                    command_stage,
                    label=f"Revalidar {command_stage.id}",
                    description=(
                        "Ejecutar de nuevo las comprobaciones deterministas antes de entregar."
                    ),
                )
            )
        if builder_stage is not None:
            _add(
                _stage_option(
                    builder_stage,
                    label=f"Volver a {builder_stage.id}",
                    description="Abrir turno del constructor para ajustar cambios o conflictos.",
                )
            )
    elif cause == FailureCause.AUDIT:
        target_builder = (
            stage_map.get(current_stage.on_failure_goto)
            if current_stage and current_stage.on_failure_goto
            else builder_stage
        ) or builder_stage
        target_planner = (
            stage_map.get(current_stage.on_escalate_goto)
            if current_stage and current_stage.on_escalate_goto
            else planner_stage
        ) or planner_stage
        target_audit = current_stage or audit_stage
        if repeat_review or (task.error or "").startswith(INCONCLUSIVE_PREFIX):
            target_builder = None

        if target_builder is not None:
            recommended_stage = target_builder.id
            recommended_reason = (
                "La auditoría rechazó el candidato; se recomienda volver al constructor "
                "con el informe de auditoría."
            )
            _add(
                _stage_option(
                    target_builder,
                    label=f"Volver a {target_builder.id} con el informe",
                    description=(
                        "Reanuda el constructor inyectando los hallazgos de la última auditoría."
                    ),
                    recommended=True,
                )
            )
        if target_audit is not None:
            if recommended_stage is None:
                recommended_stage = target_audit.id
                recommended_reason = "Solicitar una nueva auditoría independiente limpia."
            _add(
                _stage_option(
                    target_audit,
                    label=f"Nueva auditoría independiente ({target_audit.id})",
                    description=(
                        "Ejecuta un Auditor limpio sin inyectar informes previos de rechazo."
                    ),
                    recommended=(recommended_stage == target_audit.id),
                )
            )
        if target_planner is not None:
            _add(
                _stage_option(
                    target_planner,
                    label=f"Revisar {target_planner.id}",
                    description=(
                        "Replantear especificación o exploración antes de volver a implementar."
                    ),
                )
            )
    elif cause == FailureCause.CHECK:
        target_builder = (
            stage_map.get(current_stage.on_failure_goto)
            if current_stage and current_stage.on_failure_goto
            else builder_stage
        ) or builder_stage
        if target_builder is not None and not repeat_review:
            recommended_stage = target_builder.id
            recommended_reason = (
                "Falló la verificación determinista; "
                "se recomienda volver al constructor con el error."
            )
            _add(
                _stage_option(
                    target_builder,
                    label=f"Volver a {target_builder.id} con el fallo",
                    description="Reanuda el constructor con el resumen de tests/lint fallidos.",
                    recommended=True,
                )
            )
        if current_stage is not None:
            _add(
                _stage_option(
                    current_stage,
                    label=f"Reintentar {current_stage.id}",
                    description="Reejecutar los checks deterministas directamente.",
                    recommended=(recommended_stage is None),
                )
            )
            if recommended_stage is None:
                recommended_stage = current_stage.id
                recommended_reason = f"Reintentar la etapa de verificación '{current_stage.id}'."
        if planner_stage is not None:
            _add(
                _stage_option(
                    planner_stage,
                    label=f"Revisar {planner_stage.id}",
                    description="Volver a la etapa de diseño/exploración.",
                )
            )
    else:
        if current_stage is not None:
            recommended_stage = current_stage.id
            recommended_reason = (
                "Dependencia resuelta o fallo en etapa previa; reanudar desde la etapa detenida."
                if cause == FailureCause.DEPENDENCY
                else f"Reintentar la etapa '{current_stage.id}' conservando el trabajo previo."
            )
            _add(
                _stage_option(
                    current_stage,
                    label=f"Reintentar {current_stage.id}",
                    description=recommended_reason,
                    recommended=True,
                )
            )
        if builder_stage is not None:
            _add(
                _stage_option(
                    builder_stage,
                    label=f"Ir a {builder_stage.id}",
                    description="Reanudar desde la etapa de construcción.",
                )
            )
        if planner_stage is not None:
            _add(
                _stage_option(
                    planner_stage,
                    label=f"Revisar {planner_stage.id}",
                    description="Volver a la etapa inicial de especificación/exploración.",
                )
            )

    for stage in enabled_stages:
        _add(
            _stage_option(
                stage,
                label=stage.id,
                description=f"Reanudar explícitamente desde '{stage.id}'.",
            )
        )

    if recommended_stage is None and enabled_stages:
        recommended_stage = enabled_stages[0].id
        recommended_reason = f"Reanudar desde '{recommended_stage}'."

    return recommended_stage, recommended_reason, tuple(options)


def validate_retry_target(
    *,
    target_stage: str | None,
    cause: FailureCause,
    stages: Sequence[PipelineStageConfig],
) -> tuple[str, bool]:
    """Validate target_stage and return (resolved_stage_id, delivery_only)."""
    enabled_ids = {stage.id for stage in stages if stage.enabled}
    if target_stage is None or not target_stage.strip():
        raise ValueError("target_stage must not be empty.")
    cleaned = target_stage.strip()
    if cleaned == DELIVERY_RETRY_STAGE_ID:
        if cause not in {FailureCause.DELIVERY, FailureCause.GIT_SYNC}:
            raise ValueError(
                f"Target stage '{DELIVERY_RETRY_STAGE_ID}' is only valid after a delivery or "
                f"git_sync failure (detected cause: '{cause.value}')."
            )
        return DELIVERY_RETRY_STAGE_ID, True
    if cleaned not in enabled_ids:
        raise ValueError(
            f"Target stage '{cleaned}' does not exist or is disabled in the workflow."
        )
    return cleaned, False


def _active_roles(stages: Sequence[PipelineStageConfig], enable_refuter: bool) -> set[str]:
    roles: set[str] = set()
    for stage in stages:
        if not stage.enabled or stage.kind != StageKind.AGENT:
            continue
        if stage.role:
            roles.add(stage.role)
        if enable_refuter and stage.refuter_role:
            roles.add(stage.refuter_role)
    return roles


def merge_role_overrides(
    existing_json: str | None,
    updates: Mapping[str, RoleRoutingConfig] | None,
    *,
    stages: Sequence[PipelineStageConfig] = (),
    enable_refuter: bool = False,
) -> dict[str, RoleRoutingConfig]:
    """Merge existing task role_overrides_json with new per-role overrides."""
    merged = deserialize_role_overrides(existing_json)
    if updates:
        for role_name, routing in updates.items():
            cleaned_role = role_name.strip()
            if not cleaned_role:
                raise ValueError("Role name in overrides must not be empty.")
            merged[cleaned_role] = routing

        # A retired legacy runner must not block recovery after its last user switches.
        # Keep it when another active role (e.g. refuter) still inherits the route.
        active = _active_roles(stages, enable_refuter)
        inherited_by = {
            role: legacy for role, legacy in ROLE_LEGACY_FALLBACKS.items() if role in active
        }
        for legacy in set(inherited_by.values()) - active:
            if all(role in merged for role, source in inherited_by.items() if source == legacy):
                merged.pop(legacy, None)
    return merged


def serialize_retry_state(
    *,
    requested_by: str,
    from_stage: str,
    to_stage: str,
    delivery_only: bool,
    retry_count: int,
    previous_error: str | None = None,
    note: str | None = None,
    overrides: Mapping[str, RoleRoutingConfig] | None = None,
    existing_json: str | None = None,
    requested_at: str | None = None,
    pause_id: int | None = None,
    review_limit: int | None = None,
    corrections: int | None = None,
) -> str:
    """Serialize cumulative retry metadata and history for TaskRecord.retry_state_json."""
    prior = deserialize_retry_state(existing_json) or {}
    history = list(prior.get("history", []))
    entry: dict[str, Any] = {
        "retry_number": retry_count,
        "requested_by": requested_by,
        "requested_at": requested_at or datetime.now(UTC).isoformat(),
        "from_stage": from_stage,
        "to_stage": to_stage,
        "delivery_only": delivery_only,
    }
    if previous_error:
        entry["previous_error"] = previous_error[:500]
    if note:
        entry["note"] = note[:500]
    if overrides:
        entry["overrides"] = {
            role: {"runner": cfg.runner, "model": cfg.model}
            for role, cfg in sorted(overrides.items())
        }
    if pause_id is not None:
        entry["pause_id"] = pause_id
    review_limit = review_limit or prior.get("review_limit")
    corrections = corrections or prior.get("corrections")
    history.append(entry)
    payload: dict[str, Any] = {
        "requested_by": entry["requested_by"],
        "requested_at": entry["requested_at"],
        "from_stage": from_stage,
        "to_stage": to_stage,
        "delivery_only": delivery_only,
        "retry_count": retry_count,
        "history": history[-20:],
    }
    if overrides:
        payload["overrides"] = entry["overrides"]
    if review_limit:
        payload["review_limit"] = review_limit
    if corrections:
        payload["corrections"] = corrections
    return json.dumps(payload, ensure_ascii=False, sort_keys=True)


def deserialize_retry_state(raw_json: str | None) -> dict[str, Any] | None:
    """Deserialize TaskRecord.retry_state_json safely."""
    if not raw_json or not raw_json.strip():
        return None
    try:
        parsed = json.loads(raw_json)
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def detect_spec_files(paths: Sequence[str]) -> tuple[str, ...]:
    """Identify spec/plan/tasks/odd-tracker artifacts among candidate paths."""
    matched: list[str] = []
    for raw in paths:
        norm = raw.replace("\\", "/").strip()
        if not norm:
            continue
        lower = norm.lower()
        name = lower.rsplit("/", 1)[-1]
        if (
            lower.startswith("specs/")
            or lower.startswith("odd/tasks/")
            or name in {"spec.md", "plan.md", "tasks.md"}
        ):
            matched.append(norm)
    return tuple(sorted(set(matched)))


def stage_attempt_counts(
    step_runs: Sequence[StepRunRecord], stages: Sequence[PipelineStageConfig]
) -> Counter[str]:
    """A refutation belongs to the review attempt, even if it is interrupted."""
    refuters = {s.id: s.refuter_role for s in stages if s.refuter_role}
    return Counter(
        step.stage_id
        for step in step_runs
        if step.runner not in _NON_EXEC_RUNNERS
        and step.status != "cooldown"
        and not (step.role and refuters.get(step.stage_id) == step.role)
    )


def build_retry_diagnostics(
    *,
    task: TaskRecord,
    step_runs: Sequence[StepRunRecord],
    stages: Sequence[PipelineStageConfig],
    integrity: WorktreeIntegrityStatus,
    changed_files: Sequence[str],
    untracked_files: Sequence[str],
    added_lines: int,
    deleted_lines: int,
    spec_files: Sequence[str],
    delivery_effects: DeliveryEffectsSummary,
    dependency_met: bool,
    dependency_error: str | None = None,
    pause: dict[str, object] | None = None,
    order_change: str | None = None,
) -> TaskRetryDiagnostics:
    """Assemble deterministic TaskRetryDiagnostics from store, config, and Git inspection."""
    cause = classify_failure_cause(task, step_runs, stages)
    attempts_counter = stage_attempt_counts(step_runs, stages)
    previous_attempts = dict(sorted(attempts_counter.items()))
    total_attempts = sum(previous_attempts.values())
    total_tokens = task.total_input_tokens + task.total_output_tokens

    evidence = deserialize_verification_evidence(task.verification_evidence_json)
    evidence_summary = format_evidence_compact_summary(evidence)
    evidence_stale = bool(evidence.evidence_stale) if evidence is not None else False
    checks_passed = evidence.all_checks_passed if evidence is not None and evidence.checks else None
    artifact_paths = (
        tuple(art.path for art in evidence.artifacts) if evidence is not None else ()
    )

    untracked_set = set(untracked_files)
    all_changed = tuple(sorted(set(changed_files) | untracked_set))
    detected_specs = detect_spec_files((*all_changed, *spec_files))

    recoverable = RecoverableChangesSummary(
        worktree_path=task.worktree_path,
        branch_name=task.branch_name,
        changed_files=all_changed,
        untracked_files=tuple(sorted(untracked_set)),
        added_lines=added_lines,
        deleted_lines=deleted_lines,
        has_uncommitted_changes=bool(all_changed),
        spec_files=detected_specs,
        has_spec_artifacts=bool(detected_specs),
        pr_url=task.pr_url or delivery_effects.pr_url,
    )

    failed_stage = next((s for s in stages if s.id == task.current_stage), None)
    last_review = next(
        (s for s in reversed(step_runs) if s.runner not in _NON_EXEC_RUNNERS), None
    )
    repeat_review = (
        pause is None
        and is_review_stage(failed_stage)
        and last_review is not None
        and last_review.stage_id == task.current_stage
        and last_review.status == "failure"
        and not rejects_candidate(last_review, failed_stage)
    )
    rec_stage, rec_reason, options = propose_retry_targets(
        task=task,
        cause=cause,
        stages=stages,
        repeat_review=repeat_review,
    )
    if pause is not None:
        reachable = resumable_stages(stages, str(pause["stage"]))
        options = tuple(option for option in options if option.stage_id in reachable)
        pending = str(pause["stage"])
        if pause.get("kind") == "call_budget" and any(
            option.stage_id == pending for option in options
        ):
            rec_stage = pending
            rec_reason = "Reanuda desde la etapa pendiente con las llamadas ampliadas."
            options = tuple(
                replace(option, recommended=(option.stage_id == pending))
                for option in options
            )
        elif rec_stage not in reachable:
            rec_stage = options[0].stage_id if options else None
            rec_reason = "La etapa que rechazó el trabajo ya no está en el workflow."

    blocking_integrity = (
        not integrity.worktree_exists
        or not integrity.branch_matches
        or not integrity.repo_matches
        or not integrity.workflow_available
        or integrity.has_merge_conflict
        or not integrity.base_ref_resolvable
    )
    can_retry = (
        task.status in RECOVERABLE_TASK_STATUSES
        and dependency_met
        and not blocking_integrity
    )

    retry_state = deserialize_retry_state(task.retry_state_json) or {}
    raw_history = retry_state.get("history", [])
    retry_history = tuple(item for item in raw_history if isinstance(item, dict))
    roles = _active_roles(stages, task.enable_refuter)
    overrides = apply_role_legacy_fallbacks(deserialize_role_overrides(task.role_overrides_json))

    return TaskRetryDiagnostics(
        task_id=task.task_id,
        task_status=task.status,
        failed_stage=task.current_stage,
        failure_reason=(task.error or "Sin detalle de error").strip(),
        failure_cause=cause,
        previous_attempts=previous_attempts,
        total_attempts=total_attempts,
        total_cost_usd=task.total_cost_usd,
        total_tokens=total_tokens,
        evidence_summary=evidence_summary,
        evidence_stale=evidence_stale,
        checks_passed=checks_passed,
        artifact_paths=artifact_paths,
        recoverable_changes=recoverable,
        delivery_effects=delivery_effects,
        integrity=integrity,
        recommended_stage=rec_stage,
        recommended_reason=rec_reason,
        target_options=options,
        dependency_met=dependency_met,
        dependency_error=dependency_error,
        can_retry=can_retry,
        parked=bool(task.parked_at),
        parked_at=task.parked_at,
        parked_reason=task.parked_reason,
        current_role_overrides={role: cfg for role, cfg in overrides.items() if role in roles},
        retry_history=retry_history,
        pause=pause,
        order_change=order_change,
    )
