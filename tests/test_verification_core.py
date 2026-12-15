"""Pure domain TDD tests for verification evidence, anti-gaming detection, and risk escalation."""

from __future__ import annotations

import pytest

from compass_factory.core.models import (
    CommandCheckResult,
    EvidenceArtifact,
    FileDiffDetail,
    RddReviewTier,
    RiskLevel,
    RiskPolicyConfig,
    TamperingReport,
)
from compass_factory.core.risk_gate import (
    CANONICAL_4R_LENSES,
    evaluate_rdd_review_plan,
    evaluate_risk,
)
from compass_factory.core.verification import (
    analyze_test_tampering,
    build_verification_evidence,
    deserialize_verification_evidence,
    format_auditor_verification_context,
    format_evidence_compact_summary,
    format_exception_report,
    format_pr_evidence_markdown,
    is_check_config_path,
    is_test_path,
    serialize_verification_evidence,
)


def test_path_classification_helpers() -> None:
    assert is_test_path("tests/test_app.py") is True
    assert is_test_path("test_utils.py") is True
    assert is_test_path("src/pkg/app_test.py") is True
    assert is_test_path("frontend/src/Button.test.tsx") is True
    assert is_test_path("frontend/e2e/login.spec.ts") is True
    assert is_test_path("src/compass_factory/core/verification.py") is False
    assert is_test_path("specs/11-foo/spec.md") is False
    assert is_test_path("tests/README.md") is False

    assert is_check_config_path("pytest.ini") is True
    assert is_check_config_path("config/ruff.toml") is True
    assert is_check_config_path(".ruff.toml") is True
    assert is_check_config_path("mypy.ini") is True
    assert is_check_config_path(".flake8") is True
    assert is_check_config_path("vitest.config.ts") is True
    assert is_check_config_path("jest.config.js") is True
    assert is_check_config_path("playwright.config.mjs") is True
    assert is_check_config_path("e2e.config.ts") is True
    # pyproject.toml must remain governed by RiskPolicyConfig.protected_paths, not check config
    assert is_check_config_path("pyproject.toml") is False
    assert is_check_config_path("src/app.py") is False


def test_analyze_test_tampering_allows_clean_tdd_additions_and_prod_refactors() -> None:
    diff_details = (
        FileDiffDetail(
            path="tests/test_new_feature.py",
            status="A",
            added_lines=25,
            deleted_lines=0,
            added_content_lines=(
                "def test_new_behavior() -> None:",
                "    assert True",
            ),
        ),
        FileDiffDetail(
            path="tests/test_existing.py",
            status="M",
            added_lines=6,
            deleted_lines=0,
            added_content_lines=(
                "def test_extra_case() -> None:",
                "    sys.exit(0)",  # must NOT false-positive on 'xit('
            ),
        ),
        FileDiffDetail(
            path="src/compass_factory/core/service.py",
            status="M",
            added_lines=10,
            deleted_lines=15,
            added_content_lines=("@pytest.mark.skip",),
        ),
        FileDiffDetail(
            path="pyproject.toml",
            status="M",
            added_lines=2,
            deleted_lines=1,
        ),
    )

    report = analyze_test_tampering(diff_details)
    assert report.flagged is False
    assert report.deleted_test_files == ()
    assert report.modified_test_files == ()
    assert report.added_skip_markers == ()
    assert report.modified_check_configs == ()
    assert report.reasons == ()


@pytest.mark.parametrize(
    ("detail", "expected_field"),
    [
        (
            FileDiffDetail(path="tests/test_old.py", status="D", added_lines=0, deleted_lines=12),
            "deleted_test_files",
        ),
        (
            FileDiffDetail(path="tests/test_old.py", status="M", added_lines=1, deleted_lines=2),
            "modified_test_files",
        ),
        (
            FileDiffDetail(
                path="tests/test_new.py",
                status="A",
                added_lines=3,
                deleted_lines=0,
                added_content_lines=("@pytest.mark.skip(reason='flaky')",),
            ),
            "added_skip_markers",
        ),
        (
            FileDiffDetail(
                path="tests/test_new.py",
                status="??",
                added_lines=2,
                deleted_lines=0,
                added_content_lines=("    pytest.xfail('later')",),
            ),
            "added_skip_markers",
        ),
        (
            FileDiffDetail(
                path="frontend/app.spec.ts",
                status="M",
                added_lines=1,
                deleted_lines=0,
                added_content_lines=("it.skip('works', () => {});",),
            ),
            "added_skip_markers",
        ),
        (
            FileDiffDetail(path="ruff.toml", status="M", added_lines=1, deleted_lines=0),
            "modified_check_configs",
        ),
        (
            FileDiffDetail(
                path="playwright.config.ts", status="D", added_lines=0, deleted_lines=20
            ),
            "modified_check_configs",
        ),
        (
            FileDiffDetail(path="pytest.ini", status="A", added_lines=4, deleted_lines=0),
            "modified_check_configs",
        ),
        (
            FileDiffDetail(path=".ruff.toml", status="??", added_lines=3, deleted_lines=0),
            "modified_check_configs",
        ),
    ],
)
def test_analyze_test_tampering_flags_violations(
    detail: FileDiffDetail, expected_field: str
) -> None:
    report = analyze_test_tampering((detail,))
    assert report.flagged is True
    assert len(getattr(report, expected_field)) >= 1
    assert len(report.reasons) >= 1


def test_risk_gate_and_rdd_escalate_on_tampering() -> None:
    policy = RiskPolicyConfig(
        auto_merge_low_risk=True,
        protected_paths=("AGENTS.md", "pyproject.toml", ".github/"),
        max_diff_lines=400,
    )
    tampering = TamperingReport(
        flagged=True,
        modified_test_files=("tests/test_app.py",),
        reasons=("destructive edit in pre-existing test file: tests/test_app.py (-2 lines)",),
    )

    risk = evaluate_risk(
        changed_files=("tests/test_app.py",),
        added_lines=1,
        deleted_lines=2,
        policy=policy,
        tampering=tampering,
    )
    assert risk.level == RiskLevel.HIGH_RISK
    assert risk.requires_human_approval is True
    assert risk.auto_merge_allowed is False
    assert any(rule.startswith("test_tampering:") for rule in risk.triggered_rules)

    rdd = evaluate_rdd_review_plan(
        changed_files=("tests/test_app.py",),
        added_lines=1,
        deleted_lines=2,
        policy=policy,
        tampering=tampering,
    )
    assert rdd.tier == RddReviewTier.HIGH
    assert rdd.lenses == CANONICAL_4R_LENSES
    assert rdd.skip_reviewer is False


def test_verification_evidence_serialization_and_formatters() -> None:
    tampering = TamperingReport(
        flagged=True,
        added_skip_markers=("tests/test_a.py:@pytest.mark.skip",),
        reasons=("added skip/xfail marker '@pytest.mark.skip' in tests/test_a.py",),
    )
    evidence = build_verification_evidence(
        stage_id="check",
        checks=(
            CommandCheckResult(
                command="pytest -q",
                exit_code=0,
                stdout="5 passed",
                stderr="",
                duration_sec=1.25,
                passed=True,
            ),
            CommandCheckResult(
                command="playwright test",
                exit_code=1,
                stdout="",
                stderr="AssertionError: expected button visible",
                duration_sec=3.5,
                passed=False,
            ),
        ),
        tampering=tampering,
        risk_level=RiskLevel.HIGH_RISK,
        triggered_risk_rules=("test_tampering:added skip/xfail",),
        artifacts=(
            EvidenceArtifact(
                path="artifacts/fail.png",
                kind="screenshot",
                mime_type="image/png",
                size_bytes=1024,
            ),
        ),
        recorded_at="2026-12-05T18:00:00+00:00",
    )

    assert evidence.all_checks_passed is False
    raw = serialize_verification_evidence(evidence)
    restored = deserialize_verification_evidence(raw)
    assert restored == evidence
    assert deserialize_verification_evidence(None) is None
    assert deserialize_verification_evidence("not-json{") is None

    auditor_ctx = format_auditor_verification_context(evidence, tampering)
    assert "Verification & Evidence Context" in auditor_ctx
    assert "pytest -q" in auditor_ctx
    assert "PASS" in auditor_ctx
    assert "playwright test" in auditor_ctx
    assert "FAIL" in auditor_ctx
    assert "Skeptic" in auditor_ctx
    assert "FLAGGED" in auditor_ctx

    pr_md = format_pr_evidence_markdown(evidence)
    assert "## Verification Evidence" in pr_md
    assert "pytest -q" in pr_md
    assert "playwright test" in pr_md
    assert "high_risk" in pr_md

    compact = format_evidence_compact_summary(evidence)
    assert "1/2" in compact
    assert "FLAGGED" in compact

    exc_report = format_exception_report(
        task_id="task-123",
        stage_id="check",
        error="Command failed",
        evidence=evidence,
        attempts=2,
    )
    assert "Exception Report" in exc_report
    assert "task-123" in exc_report
    assert "playwright test" in exc_report
    assert "AssertionError" in exc_report


def test_verification_evidence_base_red_roundtrip_and_historical_compat() -> None:
    import json

    from compass_factory.core.models import BaseRedReceipt, BaseRedStatus

    base_red = BaseRedReceipt(
        mode="shadow",
        status=BaseRedStatus.FAIL_THEN_PASS,
        base_ref="abc1234",
        test_files=("tests/test_feature.py",),
        command="pytest -q tests/test_feature.py",
        base_exit_code=1,
        candidate_passed=True,
        duration_sec=0.42,
        reason="Candidate tests failed on base_ref and passed on candidate.",
        error_excerpt="AssertionError: expected 2 == 1",
    )
    evidence = build_verification_evidence(
        stage_id="verify",
        checks=(
            CommandCheckResult(
                command="pytest -q",
                exit_code=0,
                stdout="10 passed",
                stderr="",
                duration_sec=1.1,
                passed=True,
            ),
        ),
        base_red=base_red,
        recorded_at="2026-12-15T08:00:00+00:00",
    )

    assert evidence.all_checks_passed is True
    assert evidence.base_red == base_red

    raw = serialize_verification_evidence(evidence)
    payload = json.loads(raw)
    assert payload["base_red"]["status"] == "fail_then_pass"
    assert payload["base_red"]["mode"] == "shadow"
    assert payload["base_red"]["test_files"] == ["tests/test_feature.py"]

    restored = deserialize_verification_evidence(raw)
    assert restored == evidence

    # Historical receipt without `base_red` key must still deserialize cleanly
    payload.pop("base_red")
    historical = deserialize_verification_evidence(json.dumps(payload))
    assert historical is not None
    assert historical.base_red is None
    assert historical.all_checks_passed is True

    # Markdown renders Base-Red in a separate section from ordinary checks
    pr_md = format_pr_evidence_markdown(evidence)
    assert "### Base-Red (shadow)" in pr_md
    assert "fail_then_pass" in pr_md
    assert "tests/test_feature.py" in pr_md
    assert pr_md.index("| `pytest -q` |") < pr_md.index("### Base-Red (shadow)")

    # Compact summary includes base_red status
    compact = format_evidence_compact_summary(evidence)
    assert "base_red=fail_then_pass" in compact

    # Inconclusive Base-Red does not affect all_checks_passed
    inconclusive = build_verification_evidence(
        stage_id="verify",
        checks=(
            CommandCheckResult(
                command="pytest -q",
                exit_code=0,
                stdout="10 passed",
                stderr="",
                duration_sec=1.0,
                passed=True,
            ),
        ),
        base_red=BaseRedReceipt(
            mode="shadow",
            status=BaseRedStatus.INCONCLUSIVE,
            base_ref="abc1234",
            test_files=("tests/test_feature.py",),
            command="pytest -q tests/test_feature.py",
            base_exit_code=124,
            candidate_passed=True,
            duration_sec=5.0,
            reason="Base-Red execution timed out.",
        ),
    )
    assert inconclusive.all_checks_passed is True
