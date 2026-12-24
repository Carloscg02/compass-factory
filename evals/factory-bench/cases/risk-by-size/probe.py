"""Real risk gate under a simulated consumer policy that allows automatic delivery."""

from pathlib import Path


def break_rule(source: Path) -> None:
    from compass_factory.core import risk_gate

    assert risk_gate._matches_protected_path
    risk_gate._matches_protected_path = lambda path, pattern: False


def observe(data: dict) -> str:
    from compass_factory.core.models import RiskPolicyConfig
    from compass_factory.core.risk_gate import evaluate_risk

    policy = RiskPolicyConfig(auto_merge_low_risk=True)
    paths = [name for name, _, _ in data["files"]]
    added = sum(count for _, count, _ in data["files"])
    deleted = sum(count for _, _, count in data["files"])
    result = evaluate_risk(paths, added, deleted, policy)
    return "revisar" if result.requires_human_approval else "elegible"
