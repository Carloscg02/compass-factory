"""Classify recorded changes by path and size. Describes decisions, never judges them."""

import json


def observe(data: dict) -> str:
    from compass_factory.core.models import RiskPolicyConfig
    from compass_factory.core.risk_gate import evaluate_risk

    paths = [name for name, _, _ in data["files"]]
    added = sum(count or 0 for _, count, _ in data["files"])
    deleted = sum(count or 0 for _, _, count in data["files"])
    result = evaluate_risk(paths, added, deleted, RiskPolicyConfig(auto_merge_low_risk=True))
    reasons = sorted({rule.split(":", 1)[0] for rule in result.triggered_rules})
    decision = "revisar" if result.requires_human_approval else "elegible"
    return json.dumps({"decision": decision, "reasons": reasons})
