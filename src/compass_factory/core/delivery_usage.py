"""Summarize recorded pipeline usage without exposing free-form messages."""

from compass_factory.core.audit_findings import INCONCLUSIVE_PREFIX
from compass_factory.core.models import StepRunRecord
from compass_factory.core.quota import is_hard_quota_exhausted
from compass_factory.core.review_breaker import CHECK_RUNNERS, failure_cause

_NON_CALL_RUNNERS = frozenset(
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


def _quota(step: StepRunRecord) -> str:
    quoted = (step.error or "").startswith(INCONCLUSIVE_PREFIX)  # Words of the reviewer.
    if not quoted and is_hard_quota_exhausted(step.error):
        return "exhausted"
    if step.status == "cooldown" or (step.error or "").startswith("Cooldown retry limit reached ("):
        return "cooldown"
    return "none"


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
        checker = step.runner in CHECK_RUNNERS
        if not checker and not step.runner and not step.model:
            continue
        # Checker output can quote provider errors. It is not a provider receipt.
        quota = "none" if checker else _quota(step)
        failure = None
        if quota != "none":
            failure = "quota"
        elif step.status in {"refuter_error", "refuter_violation"}:
            failure = "infrastructure"
        elif step.status in {"failure", "escalate", "request_changes", "rejected"}:
            failure = failure_cause(
                step, command=checker, audit=(step.role or "").lower() in {"auditor", "reviewer"}
            )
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
