"""Local delivery evidence. Never infer a merge from pipeline completion."""

import json
import re
from collections import defaultdict
from datetime import UTC, datetime

from compass_factory.core.delivery_usage import summarize_usage
from compass_factory.core.models import (
    DiscoverySessionRecord,
    DiscoveryStatus,
    RiskLevel,
    StepRunRecord,
    TaskRecord,
)
from compass_factory.core.verification import deserialize_verification_evidence

DeliveryRecord = tuple[TaskRecord, list[StepRunRecord], list[DiscoverySessionRecord], list[dict]]
# Conversations that divided each (repository, order) and its parts still to launch.
SplitOrders = dict[tuple[str, str], tuple[list[DiscoverySessionRecord], int]]
_METRICS = ("calls", "input_tokens", "cached_tokens", "output_tokens", "duration_sec")
_INTERVENTIONS = ("autonomous", "assisted", "rescued", "unknown")
_USAGE_CATEGORIES = (*_INTERVENTIONS, "undelivered", "shared")
_RISK_ORDER = (RiskLevel.HIGH_RISK.value, RiskLevel.LOW_RISK.value)
_STATES = ("pr_opened", "merge_requested", "merged", "deployed")
_ACTIONS = {
    "draft_created": "pr_opened",
    "pr_created": "pr_opened",
    "pr_ready": "pr_opened",
    "pr_updated": "pr_opened",
    "pr_auto_merge_enabled": "merge_requested",
    "pr_merged": "merged",
    "already_merged": "merged",
}


def observation(kind: str, source: str, at: str, revision: str | None, value: str | None) -> dict:
    """Validate an explicit operator observation before touching the database."""
    if kind not in {*_STATES, "rescued", "assisted", "approval", "version", "billing"}:
        raise ValueError("Unknown observation kind")
    if not re.fullmatch(r"[a-zA-Z0-9._/-]{1,100}", source):
        raise ValueError("Use a short source identifier")
    timestamp = datetime.fromisoformat(at)
    if timestamp.tzinfo is None:
        raise ValueError("Include the UTC offset in --at")
    if revision or kind in {"merged", "deployed", "approval"}:
        if not re.fullmatch(r"[0-9a-fA-F]{40}|[0-9a-fA-F]{64}", revision or ""):
            raise ValueError("Provide the full commit SHA with --revision")
    if kind == "billing":
        if value not in {"subscription", "zeros_verified"}:
            raise ValueError("Specify --value subscription or zeros_verified")
    elif kind == "version":
        if not re.fullmatch(r"[a-zA-Z0-9._+-]{1,100}", value or ""):
            raise ValueError("Specify the factory version using --value")
    elif value is not None:
        raise ValueError("--value applies only to billing or version")
    return dict(
        kind=kind,
        source=source,
        observed_at=timestamp.astimezone(UTC).isoformat(),
        revision=revision.lower() if revision else None,
        value=value,
    )


def _events(task: TaskRecord, runs: list[StepRunRecord], recorded: list[dict]) -> list[dict]:
    events = list(recorded)

    def add(kind, source, at, revision=None):
        events.append(dict(kind=kind, source=source, observed_at=at, revision=revision))

    add("execution", "tasks", task.updated_at)
    # The orchestrator records both human_governance and merge_governance
    # for the same final decision. Only pair the closest matching checkpoint.
    checkpoints = {}
    for run in runs:
        if run.runner == "pr_delivery" and run.status == "success":
            action = (run.summary or "").partition(":")[0]
            if action in _ACTIONS:
                add(_ACTIONS[action], run.runner, run.created_at)
        elif run.runner == "human_governance" and run.stage_id != "contract_limits":
            if run.status == "approved":
                checkpoints[run.id] = run
            elif run.status == "resolved_manually":
                add("rescued", run.runner, run.created_at)
            elif run.status in {"feedback", "retry"}:
                add("assisted", run.runner, run.created_at)
        elif run.runner == "merge_governance" and run.status in {"approved_only", "approved_merge"}:
            for key, checkpoint in reversed(checkpoints.items()):
                if checkpoint.stage_id == run.stage_id:
                    del checkpoints[key]
                    break
            match = re.search(r"\bhead_sha=([a-fA-F0-9]{40,64})\b", run.summary or "")
            add("approval", run.runner, run.created_at, match[1] if match else None)
    for checkpoint in checkpoints.values():
        add("assisted", "human_governance", checkpoint.created_at)
    if task.pr_url and not any(e["kind"] in _STATES[:3] for e in events):
        # The task records the last observation, not the creation time of the PR.
        add("pr_opened", "tasks", task.updated_at)
    if not any(e["kind"] == "approval" for e in events):
        evidence = deserialize_verification_evidence(task.verification_evidence_json)
        receipt = evidence.merge_governance if evidence else None
        if receipt and receipt.decision in {"approved_only", "approved_merge"}:
            add("approval", "merge_governance", receipt.recorded_at, receipt.candidate_head_sha)
    return sorted(events, key=lambda e: e["observed_at"])


def _discovery(sessions: list[DiscoverySessionRecord], billing: str | None) -> dict:
    cost = sum(s.total_cost_usd for s in sessions)
    known = billing == "zeros_verified" or all(s.total_cost_usd > 0 for s in sessions)
    return {
        "sessions": len(sessions),
        "calls": sum(turn.role == "assistant" for s in sessions for turn in s.turns),
        **{
            key: sum(getattr(s, "total_" + key) for s in sessions)
            for key in ("input_tokens", "cached_tokens", "output_tokens")
        },
        "known_cost_usd": cost if cost or (known and sessions) else None,
        "cost_kind": "known" if known else billing or ("partial" if cost else "unknown"),
    }


def _task(record: DeliveryRecord) -> dict:
    task, runs, sessions, recorded = record
    events = _events(task, runs, recorded)
    values = {e["kind"]: e.get("value") for e in events}
    state = next((s for s in reversed(_STATES) if s in values), None)
    sessions = [s for s in sessions if s.status == DiscoveryStatus.CONFIRMED]
    usage = summarize_usage(runs, values.get("billing"))
    # Older databases can retain task-level counters without detailed receipts.
    # Take the unallocated remainder only, never add the same tokens twice.
    incomplete = False
    for key in ("input_tokens", "cached_tokens", "output_tokens"):
        total = getattr(task, "total_" + key)
        if total > usage[key]:
            incomplete = True
            usage[key] = total
    if task.total_cost_usd > (usage["known_cost_usd"] or 0) + 1e-10:
        incomplete = True
        usage["known_cost_usd"] = task.total_cost_usd
    if incomplete and usage["known_cost_usd"] is not None:
        usage["cost_kind"] = "partial"
    usage["detail_incomplete"] = incomplete
    # Older tasks lack a reliable start to the observation window. A later
    # version annotation must not retroactively grant autonomous status.
    tracked = any(
        e["kind"] == "version" and e["source"] == "factory" and e["observed_at"] == task.created_at
        for e in recorded
    )
    local_delivery = any(e["source"] == "pr_delivery" and e["kind"] in _STATES for e in events)
    intervention = "unknown"
    if "rescued" in values:
        intervention = "rescued"
    elif "assisted" in values:
        intervention = "assisted"
    elif (
        tracked
        and local_delivery
        and sessions
        and not incomplete
        and any(a["calls"] and a["status"] == "success" for a in usage["attempts"])
        and task.status.value == "COMPLETED"
    ):
        intervention = "autonomous"
    evidence = deserialize_verification_evidence(task.verification_evidence_json)
    return {
        "task_id": task.task_id,
        "origin": _origin(task.contract_json),
        "risk": evidence.risk_level.value if evidence and evidence.risk_level else None,
        "repo": task.repo_path,
        "workflow": task.workflow_name,
        "version": values.get("version"),
        "preset": task.model_preset,
        "execution": task.status.value,
        "delivery": state,
        "events": events,
        "useful": state in {"merged", "deployed"},
        "intervention": intervention,
        "approval": "approval" in values,
        "usage": usage,
        "discovery": _discovery(sessions, values.get("billing")),
    }


def _sum(rows: list[dict]) -> dict:
    costs = [r["known_cost_usd"] for r in rows if r["known_cost_usd"] is not None]
    return {
        **{k: sum(r.get(k, 0) for r in rows) for k in _METRICS},
        "known_cost_usd": sum(costs) if costs else None,
    }


def _cohort(tasks: list[dict], shared: list[dict] | None = None) -> dict:
    useful = sum(t["useful"] for t in tasks)
    rows = list(shared or [])
    by_category = {kind: [] for kind in _USAGE_CATEGORIES}
    by_category["shared"].extend(rows)
    category_tasks = dict.fromkeys(_USAGE_CATEGORIES, 0)
    missing_execution = set()
    stages = defaultdict(list)
    repeats = defaultdict(list)
    for t in tasks:
        category = t["intervention"] if t["useful"] else "undelivered"
        category_tasks[category] += 1
        usage = t["usage"]
        direct = []
        if t["execution"] != "QUEUED" or usage["attempts"] or usage["detail_incomplete"]:
            direct.append(usage)
        else:
            # An external merge observation can exist without an execution receipt.
            missing_execution.add(category)
        if t["discovery"]["sessions"]:
            direct.append(t["discovery"])
        rows.extend(direct)
        by_category[category].extend(direct)
        for attempt in t["usage"]["attempts"]:
            if attempt["repeat_reason"]:
                repeats[attempt["repeat_reason"]].append(attempt)
            stages[attempt["stage_id"], attempt["runner"], attempt["model"]].append(attempt)
    totals = _sum(rows)
    complete = bool(rows) and all(r["cost_kind"] == "known" for r in rows)
    per_delivery = None
    if useful:
        per_delivery = {k: totals[k] / useful for k in _METRICS}
        per_delivery["cost_usd"] = totals["known_cost_usd"] / useful if complete else None
    interventions = {kind: category_tasks[kind] for kind in _INTERVENTIONS}
    usage_by_intervention = {}
    for kind in _USAGE_CATEGORIES:
        group_rows = by_category[kind]
        group_totals = _sum(group_rows)
        group_complete = (
            bool(group_rows)
            and all(r["cost_kind"] == "known" for r in group_rows)
            and kind not in missing_execution
        )
        price = None
        if kind in _INTERVENTIONS and category_tasks[kind] and group_complete:
            price = group_totals["known_cost_usd"] / category_tasks[kind]
        usage_by_intervention[kind] = {
            "tasks": category_tasks[kind],
            "totals": group_totals,
            "cost_complete": group_complete,
            "cost_per_delivery_usd": price,
        }
    return {
        "tasks": len(tasks),
        "useful": useful,
        "autonomous": interventions["autonomous"],
        "interventions": interventions,
        "totals": totals,
        "cost_complete": complete,
        "per_delivery": per_delivery,
        "usage_by_intervention": usage_by_intervention,
        "repeats": {reason: _sum(group) for reason, group in repeats.items()},
        "stages": [
            dict(stage_id=s, runner=r, model=m, **_sum(group))
            for (s, r, m), group in stages.items()
        ],
    }


def _origin(raw: str | None) -> str:
    """Order that a task is a part of. The queue loads this module without third-party packages."""
    try:
        return str(json.loads(raw or "{}").get("origin") or "")
    except (AttributeError, ValueError):
        return ""


def _orders(tasks: list[dict], splits: SplitOrders) -> list[dict]:
    """Parts of a divided order measured together, so that splitting hides nothing."""
    groups = defaultdict(list)
    for task in tasks:
        if task["origin"]:
            groups[task["repo"], task["origin"]].append(task)
    result = []
    for repo, origin in dict.fromkeys([*groups, *splits]):
        parts = groups.get((repo, origin), [])
        sessions, pending = splits.get((repo, origin), ([], 0))
        talks = _discovery(sessions, None)
        cohort = _cohort(parts, [talks] if sessions else [])
        risks = [part["risk"] for part in parts]
        result.append(
            {
                "repo": repo,
                "origin": origin,
                "parts": [part["task_id"] for part in parts],
                "pending": pending,
                "discovery": talks,
                "risk": next((r for r in _RISK_ORDER if r in risks), None),
                "risk_unknown": risks.count(None),
                **{
                    key: cohort[key]
                    for key in (
                        "useful",
                        "totals",
                        "cost_complete",
                        "usage_by_intervention",
                    )
                },
            }
        )
    return result


def summarize_delivery(records: list[DeliveryRecord], splits: SplitOrders | None = None) -> dict:
    tasks = [_task(record) for record in records]
    keys = ("repo", "workflow", "version", "preset")
    groups = defaultdict(list)
    for task in tasks:
        groups[tuple(task[k] for k in keys)].append(task)
    cohorts = [{**dict(zip(keys, k, strict=True)), **_cohort(v)} for k, v in groups.items()]
    return {"tasks": tasks, "cohorts": cohorts, "orders": _orders(tasks, splits or {})}
