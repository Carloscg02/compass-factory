"""Summarize recorded pipeline usage without exposing free-form messages."""

from compass_factory.core.audit_findings import INCONCLUSIVE_PREFIX
from compass_factory.core.base_failure import PREEXISTING_PREFIX
from compass_factory.core.models import StepRunRecord
from compass_factory.core.quota import is_hard_quota_exhausted

_NON_CALL_RUNNERS = frozenset(
    {
        "human_governance",
        "operational_context",
        "criteria_contract",
        "dependency_gate",
        "worker_recovery",
        "budget_breaker",
        "review_breaker",
        "order_contract",
        "final_audit",
        "rdd_gate",
        "brain_gate",
        "risk_gate",
        "semantic_decision_gate",
        "merge_governance",
        "pr_delivery",
        "acceptance",
        "acceptance_policy",
    }
)
_CHECK_RUNNERS = frozenset({"docker_checker", "subprocess_checker"})


def _quota(step: StepRunRecord) -> str:
    # Words of the reviewer or names of tests.
    quoted = (step.error or "").startswith((INCONCLUSIVE_PREFIX, PREEXISTING_PREFIX))
    if not quoted and is_hard_quota_exhausted(step.error):
        return "exhausted"
    return "cooldown" if step.status == "cooldown" else "none"


def summarize_usage(runs: list[StepRunRecord], billing: str | None = None) -> dict:
    attempts = []
    pending: str | None = None
    costs: list[float] = []
    for step in runs:
        if step.runner in _NON_CALL_RUNNERS:
            continue
        # git_sync also labels the agent used to resolve conflicts.
        if step.runner == "git_sync" and not (step.model or step.role):
            continue
        checker = step.runner in _CHECK_RUNNERS
        if not checker and not step.runner and not step.model:
            continue
        quota = _quota(step)
        failure = None
        if quota != "none":
            failure = "quota"
        elif step.status in {"refuter_error", "refuter_violation"}:
            failure = "infrastructure"
        elif step.status in {"failure", "escalate", "request_changes", "rejected"}:
            if checker:
                failure = "checks"
            elif (
                (step.role or "").lower() in {"auditor", "reviewer"}
                and step.exit_code == 0
                and not step.error
            ):
                failure = "audit"
            elif step.exit_code != 0 or step.error:
                failure = "infrastructure"
        reason = pending if not checker and step.attempt > 1 else None
        if reason is not None:
            pending = None
        if failure is not None:
            pending = failure
        cost = None
        if not checker and (step.cost_usd > 0 or billing == "zeros_verified"):
            cost = float(step.cost_usd)
        if cost is not None:
            costs.append(cost)
        attempts.append(
            {
                "stage_id": step.stage_id,
                "model": step.model,
                "attempt": step.attempt,
                "runner": step.runner,
                "status": step.status,
                "calls": int(not checker),
                "repeat_reason": reason,
                "failure_reason": failure,
                "duration_sec": step.duration_sec,
                "input_tokens": step.input_tokens,
                "cached_tokens": step.cached_tokens,
                "output_tokens": step.output_tokens,
                "known_cost_usd": cost,
                "quota": quota,
            }
        )
    calls = sum(row["calls"] for row in attempts)
    if billing == "subscription":
        kind = "subscription"
    elif costs and len(costs) == calls:
        kind = "known"
    elif costs:
        kind = "partial"
    else:
        kind = "unknown"
    quotas = {row["quota"] for row in attempts}
    return {
        "attempts": attempts,
        "calls": calls,
        **{
            key: sum(row[key] for row in attempts)
            for key in ("duration_sec", "input_tokens", "cached_tokens", "output_tokens")
        },
        "known_cost_usd": sum(costs) if costs else None,
        "cost_kind": kind,
        "quota": "exhausted"
        if "exhausted" in quotas
        else "cooldown"
        if "cooldown" in quotas
        else "none",
    }
