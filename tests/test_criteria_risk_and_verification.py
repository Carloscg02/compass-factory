"""Tests for RiskGate manual-only veto and VerificationEvidence criteria serialization."""

from __future__ import annotations

import json

from compass_factory.core.criteria import parse_criteria_markdown
from compass_factory.core.models import (
    CheckEvidenceItem,
    CriteriaContract,
    RiskLevel,
    RiskPolicyConfig,
    TamperingReport,
    VerificationVehicleKind,
)
from compass_factory.core.risk_gate import evaluate_risk
from compass_factory.core.verification import (
    build_verification_evidence,
    deserialize_verification_evidence,
    format_evidence_compact_summary,
    format_pr_evidence_markdown,
    verification_evidence_to_dict,
)


def test_evaluate_risk_vetoes_auto_merge_on_essential_manual_only() -> None:
    contract = parse_criteria_markdown(
        """
        - [CA-1] Cambio en producción DNS | vehículo: manual-only | esencial: sí
        - [CA-2] Respuesta health | vehículo: existing-test (tests/test_h.py) | esencial: sí
        """,
        source_stage="spec",
    )
    policy = RiskPolicyConfig(auto_merge_low_risk=True)
    evaluation = evaluate_risk(
        changed_files=["src/app.py"],
        added_lines=10,
        deleted_lines=2,
        policy=policy,
        criteria=contract,
    )
    assert evaluation.level is RiskLevel.LOW_RISK
    assert evaluation.auto_merge_allowed is False
    assert evaluation.requires_human_approval is True
    assert "criteria:essential-manual-only" in evaluation.triggered_rules


def test_evaluate_risk_allows_auto_merge_when_manual_only_is_non_essential() -> None:
    contract = parse_criteria_markdown(
        """
        - [CA-1] Texto aclaratorio opcional | vehículo: manual-only | esencial: no
        - [CA-2] Contrato core cubierto | vehículo: new-seam-test | esencial: sí
        """,
        source_stage="explore",
    )
    policy = RiskPolicyConfig(auto_merge_low_risk=True)
    evaluation = evaluate_risk(
        changed_files=["src/app.py"],
        added_lines=8,
        deleted_lines=1,
        policy=policy,
        criteria=contract,
    )
    assert evaluation.level is RiskLevel.LOW_RISK
    assert evaluation.auto_merge_allowed is True
    assert evaluation.requires_human_approval is False
    assert evaluation.triggered_rules == ()


def test_evaluate_risk_vetoes_auto_merge_on_validation_issues_and_high_risk() -> None:
    bad_contract = parse_criteria_markdown(
        "- [CA-1] Criterio inválido | vehículo: arbitrary-oracle | esencial: sí",
        source_stage="spec",
    )
    policy = RiskPolicyConfig(auto_merge_low_risk=True, protected_paths=("deploy/",))
    low_eval = evaluate_risk(
        changed_files=["src/app.py"],
        added_lines=4,
        deleted_lines=0,
        policy=policy,
        criteria=bad_contract,
    )
    assert low_eval.level is RiskLevel.LOW_RISK
    assert low_eval.auto_merge_allowed is False
    assert low_eval.requires_human_approval is True
    assert "criteria:validation-issues" in low_eval.triggered_rules

    high_eval = evaluate_risk(
        changed_files=["deploy/nginx.conf"],
        added_lines=4,
        deleted_lines=0,
        policy=policy,
        tampering=TamperingReport(flagged=False),
        criteria=parse_criteria_markdown(
            "- [CA-1] TLS | vehículo: manual-only | esencial: sí",
            source_stage="spec",
        ),
    )
    assert high_eval.level is RiskLevel.HIGH_RISK
    assert high_eval.auto_merge_allowed is False
    assert "criteria:essential-manual-only" in high_eval.triggered_rules
    assert any(rule.startswith("protected_path:") for rule in high_eval.triggered_rules)


def test_verification_evidence_criteria_roundtrip_and_legacy_compat() -> None:
    legacy_evidence = build_verification_evidence(
        stage_id="check",
        checks=(CheckEvidenceItem(command="pytest", passed=True, exit_code=0, duration_sec=0.2),),
    )
    legacy_dict = verification_evidence_to_dict(legacy_evidence)
    assert "criteria" not in legacy_dict
    assert format_evidence_compact_summary(legacy_evidence) == "checks=1/1 PASS | tampering=CLEAN"

    legacy_restored = deserialize_verification_evidence(json.dumps(legacy_dict))
    assert legacy_restored is not None
    assert legacy_restored.criteria is None

    contract = parse_criteria_markdown(
        """
        - Criterio (`CA-1`): Verificar flujo
          Vehículo: new-seam-test (`tests/test_flow.py::test_ok`)
          Esencial: sí
        - Criterio (`CA-2`): Inspección visual sin auto-test
          Vehículo: manual-only
          Esencial: sí
          Cobertura pendiente: Validar contraste visual manualmente.
        """,
        source_stage="spec",
    )
    evidence = build_verification_evidence(
        stage_id="risk_gate",
        checks=(CheckEvidenceItem(command="pytest", passed=True, exit_code=0, duration_sec=0.3),),
        risk_level=RiskLevel.LOW_RISK,
        triggered_risk_rules=("criteria:essential-manual-only",),
        criteria=contract,
    )
    payload = verification_evidence_to_dict(evidence)
    assert payload["criteria"]["has_essential_manual_only"] is True
    assert payload["criteria"]["source_stage"] == "spec"

    restored = deserialize_verification_evidence(json.dumps(payload))
    assert restored is not None
    assert isinstance(restored.criteria, CriteriaContract)
    assert restored.criteria.has_essential_manual_only is True
    assert len(restored.criteria.criteria) == 2
    assert restored.criteria.criteria[0].vehicle_kind is VerificationVehicleKind.NEW_SEAM_TEST
    assert restored.criteria.criteria[0].target == "tests/test_flow.py::test_ok"
    assert restored.criteria.criteria[1].vehicle_kind is VerificationVehicleKind.MANUAL_ONLY

    # Malformed historical/corrupt criteria payload degrades gracefully without crashing reads.
    malformed_payload = dict(payload)
    malformed_payload["criteria"] = {
        "criteria": [{"id": "CA-1", "vehicle_kind": "unknown-legacy-kind"}],
        "source_stage": "spec",
    }
    degraded = deserialize_verification_evidence(json.dumps(malformed_payload))
    assert degraded is not None
    assert degraded.criteria is not None
    assert degraded.criteria.criteria == ()

    md = format_pr_evidence_markdown(restored)
    assert "Criteria Coverage" in md
    assert "CA-1" in md
    assert "CA-2" in md
    assert "manual-only" in md
    compact = format_evidence_compact_summary(restored)
    assert "criteria=2 (manual_veto=1)" in compact


def test_deserialize_criteria_contract_guards_json_null_fields() -> None:
    payload = {
        "stage_id": "risk_gate",
        "checks": [],
        "tampering": {"flagged": False},
        "criteria": {
            "criteria": [
                {"id": None, "vehicle_kind": "manual-only", "criterion": "ignored"},
                {
                    "id": "CA-1",
                    "vehicle_kind": "manual-only",
                    "vehicle_raw": None,
                    "criterion": None,
                    "target": None,
                    "essential": None,
                    "pending_coverage": None,
                    "source_stage": None,
                },
            ],
            "pending_coverage": [None, "Valid pending gap"],
            "validation_issues": [None],
            "source_stage": None,
        },
    }
    restored = deserialize_verification_evidence(json.dumps(payload))
    assert restored is not None
    assert restored.criteria is not None
    assert len(restored.criteria.criteria) == 1
    c = restored.criteria.criteria[0]
    assert c.id == "CA-1"
    assert c.criterion == ""
    assert c.vehicle_raw == "manual-only"
    assert c.target == ""
    assert c.essential is True
    assert c.pending_coverage == ""
    assert c.source_stage == ""
    assert restored.criteria.pending_coverage == ("Valid pending gap",)
    assert restored.criteria.validation_issues == ()
    assert restored.criteria.source_stage == ""
