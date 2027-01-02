"""Pure domain TDD tests for verification evidence, anti-gaming detection, and risk escalation."""

from __future__ import annotations

import time

import pytest

from compass_factory.core.models import (
    CommandCheckResult,
    EvidenceArtifact,
    FileDiffDetail,
    RddReviewTier,
    RiskLevel,
    RiskPolicyConfig,
    StepRunRecord,
    TamperingReport,
    VerificationEvidence,
)
from compass_factory.core.risk_gate import (
    CANONICAL_4R_LENSES,
    evaluate_rdd_review_plan,
    evaluate_risk,
)
from compass_factory.core.verification import (
    analyze_test_tampering,
    approval_summary_to_dict,
    build_approval_summary,
    build_verification_evidence,
    deserialize_verification_evidence,
    explain_risk_rule,
    extract_change_summary,
    format_auditor_verification_context,
    format_evidence_compact_summary,
    format_exception_report,
    format_pr_evidence_markdown,
    is_check_config_path,
    is_test_path,
    resolve_tampering_audit_verdict,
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
            added_lines=4,
            deleted_lines=0,
            added_content_lines=(
                "def test_extra_case() -> None:",
                "    sys.exit(0)",  # must NOT false-positive on 'xit('
            ),
            base_content="def test_existing() -> None:\n    assert True\n",
            candidate_content=(
                "def test_existing() -> None:\n    assert True\n\n\n"
                "def test_extra_case() -> None:\n    sys.exit(0)\n"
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
            base_content=(
                '[project]\nname = "demo"\nversion = "0.1.0"\ndependencies = ["pyyaml>=6.0"]\n'
            ),
            candidate_content=(
                '[project]\nname = "demo"\nversion = "0.1.0"\n'
                'dependencies = ["pyyaml>=6.0", "rich>=13.0"]\n'
            ),
        ),
    )

    report = analyze_test_tampering(diff_details)
    assert report.flagged is False
    assert report.deleted_test_files == ()
    assert report.modified_test_files == ()
    assert report.added_skip_markers == ()
    assert report.modified_check_configs == ()
    assert report.reasons == ()


def test_analyze_test_tampering_fails_closed_on_pyproject_without_content() -> None:
    report = analyze_test_tampering(
        (
            FileDiffDetail(
                path="pyproject.toml",
                status="M",
                added_lines=1,
                deleted_lines=2,
            ),
        )
    )
    assert report.flagged is True
    assert "pyproject.toml" in report.modified_check_configs
    assert any(
        "uncertain check control change in pyproject.toml" in reason for reason in report.reasons
    )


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


def test_tampering_report_added_suppressions_roundtrip_and_historical_compat() -> None:
    import json

    detail = FileDiffDetail(
        path="src/app.py",
        status="M",
        added_lines=1,
        deleted_lines=1,
        added_content_lines=("value = 1  # noqa: TID251",),
        deleted_content_lines=("value = 1",),
        base_content="value = 1\n",
        candidate_content="value = 1  # noqa: TID251\n",
        content_truncated=False,
    )
    assert detail.deleted_content_lines == ("value = 1",)
    assert detail.base_content == "value = 1\n"
    assert detail.candidate_content == "value = 1  # noqa: TID251\n"
    assert detail.content_truncated is False

    tampering = TamperingReport(
        flagged=True,
        added_suppressions=("src/app.py:# noqa",),
        reasons=("added inline suppression '# noqa' in src/app.py",),
    )
    evidence = build_verification_evidence(
        stage_id="verify",
        tampering=tampering,
        recorded_at="2027-01-02T10:00:00+00:00",
    )
    payload = json.loads(serialize_verification_evidence(evidence))
    assert payload["tampering"]["added_suppressions"] == ["src/app.py:# noqa"]
    assert deserialize_verification_evidence(json.dumps(payload)) == evidence

    payload["tampering"].pop("added_suppressions")
    historical = deserialize_verification_evidence(json.dumps(payload))
    assert historical is not None
    assert historical.tampering.added_suppressions == ()
    assert historical.tampering.flagged is True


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


def _make_step(
    *,
    step_id: int,
    stage_id: str,
    status: str = "success",
    role: str | None = None,
    runner: str | None = "fake",
    attempt: int = 1,
    exit_code: int = 0,
    summary: str | None = None,
    error: str | None = None,
    created_at: str = "2026-12-16T10:00:00+00:00",
) -> StepRunRecord:
    return StepRunRecord(
        id=step_id,
        task_id="task-test",
        stage_id=stage_id,
        role=role,
        runner=runner,
        model="fake-model",
        attempt=attempt,
        exit_code=exit_code,
        status=status,
        duration_sec=1.0,
        input_tokens=10,
        output_tokens=10,
        cached_tokens=0,
        cost_usd=0.0,
        summary=summary,
        error=error,
        created_at=created_at,
    )


def test_explain_risk_rule_preserves_codes_and_handles_unknown_rules() -> None:
    diff_rule = explain_risk_rule("max_diff_lines:612>400")
    assert diff_rule.code == "max_diff_lines:612>400"
    assert "612" in diff_rule.explanation and "400" in diff_rule.explanation

    protected_rule = explain_risk_rule("protected_path:AGENTS.md:AGENTS.md")
    assert protected_rule.code == "protected_path:AGENTS.md:AGENTS.md"
    assert "AGENTS.md" in protected_rule.explanation

    tampering_rule = explain_risk_rule(
        "test_tampering:destructive edit in pre-existing test file: tests/test_a.py (-3 lines)"
    )
    assert tampering_rule.code.startswith("test_tampering:")
    assert "tests/test_a.py" in tampering_rule.explanation

    manual_rule = explain_risk_rule("criteria:essential-manual-only")
    assert manual_rule.code == "criteria:essential-manual-only"
    assert "manual" in manual_rule.explanation.lower()

    issues_rule = explain_risk_rule("criteria:validation-issues")
    assert issues_rule.code == "criteria:validation-issues"
    assert "criterio" in issues_rule.explanation.lower()

    unknown_rule = explain_risk_rule("custom_policy:foo_bar")
    assert unknown_rule.code == "custom_policy:foo_bar"
    assert "custom_policy:foo_bar" in unknown_rule.explanation


def test_explain_risk_rule_translates_control_weakening_and_suppression_reasons() -> None:
    cases = (
        (
            "test_tampering:weakened check control in pyproject.toml: "
            "removed or narrowed selected lint rule 'TID251'",
            "pyproject.toml",
            ("control", "debilit"),
            "weakened",
        ),
        (
            "test_tampering:uncertain check control change in web/package.json: "
            "invalid package.json",
            "web/package.json",
            ("inciert", "revisión"),
            "uncertain",
        ),
        (
            "test_tampering:deleted control: factory.yaml",
            "factory.yaml",
            ("elimina",),
            "deleted",
        ),
        (
            "test_tampering:added inline suppression '# noqa' in src/app.py",
            "src/app.py",
            ("supresión",),
            "added inline suppression",
        ),
    )
    for code, path, expected_words, forbidden_english in cases:
        explained = explain_risk_rule(code)
        lowered = explained.explanation.lower()
        assert path in explained.explanation
        assert any(word in lowered for word in expected_words), explained.explanation
        assert forbidden_english not in lowered


def test_risk_gate_forces_high_risk_for_controls_or_suppressions_even_if_flag_missing() -> None:
    policy = RiskPolicyConfig(auto_merge_low_risk=True)
    for tampering in (
        TamperingReport(
            flagged=False,
            modified_check_configs=("docs/brain/architecture.md",),
            reasons=("weakened check control in docs/brain/architecture.md: changed",),
        ),
        TamperingReport(
            flagged=False,
            added_suppressions=("src/app.py:# noqa",),
            reasons=("added inline suppression '# noqa' in src/app.py",),
        ),
    ):
        risk = evaluate_risk(
            changed_files=("docs/brain/architecture.md",),
            added_lines=1,
            deleted_lines=1,
            policy=policy,
            tampering=tampering,
        )
        assert risk.level == RiskLevel.HIGH_RISK
        assert risk.requires_human_approval is True
        assert risk.auto_merge_allowed is False
        rdd = evaluate_rdd_review_plan(
            changed_files=("docs/brain/architecture.md",),
            added_lines=1,
            deleted_lines=1,
            policy=policy,
            tampering=tampering,
        )
        assert rdd.tier == RddReviewTier.HIGH
        assert rdd.skip_reviewer is False


def test_resolve_tampering_audit_verdict_never_approves_control_weakening_or_suppression() -> None:
    steps = (
        _make_step(
            step_id=1,
            stage_id="verify",
            runner="subprocess_checker",
            created_at="2026-12-16T10:05:00+00:00",
        ),
        _make_step(
            step_id=2,
            stage_id="code_audit",
            role="auditor",
            runner="opencode",
            status="success",
            summary="VERDICT: APPROVED",
            created_at="2026-12-16T10:06:00+00:00",
        ),
    )
    for tampering in (
        TamperingReport(
            flagged=True,
            modified_check_configs=("pyproject.toml",),
            reasons=("weakened check control in pyproject.toml: removed selected rule 'TID251'",),
        ),
        TamperingReport(
            flagged=True,
            added_suppressions=("src/app.py:# noqa",),
            reasons=("added inline suppression '# noqa' in src/app.py",),
        ),
    ):
        evidence = build_verification_evidence(
            stage_id="verify",
            tampering=tampering,
            recorded_at="2026-12-16T10:05:00+00:00",
        )
        verdict = resolve_tampering_audit_verdict(evidence, steps)
        assert verdict is not None
        assert verdict.status == "unavailable"
        combined = f"{verdict.label} {verdict.detail}".lower()
        assert "agente" in combined
        assert "control" in combined or "autorizar" in combined


def test_format_auditor_verification_context_has_explicit_control_protection_rule() -> None:
    tampering = TamperingReport(
        flagged=True,
        modified_check_configs=("pyproject.toml",),
        reasons=("weakened check control in pyproject.toml: removed selected rule 'TID251'",),
    )
    evidence = build_verification_evidence(
        stage_id="verify",
        tampering=tampering,
        recorded_at="2026-12-16T10:05:00+00:00",
    )
    context = format_auditor_verification_context(evidence, tampering)
    lowered = context.lower()
    assert "no puede auto-autorizar" in lowered
    assert "controles obligatorios" in lowered


def test_build_approval_summary_is_deterministic_and_handles_missing_or_partial_receipts() -> None:
    # Missing evidence and missing build summary
    empty = build_approval_summary("Añadir tarjeta de decisión", None, ())
    assert empty.change_summary_missing is True
    assert "Añadir tarjeta de decisión" in empty.change_summary
    assert empty.checks.total == 0
    assert empty.checks.summary == "Sin comprobaciones registradas"
    assert empty.risk_rules == ()
    assert empty.tampering_flagged is False
    assert empty.tampering_audit is None

    # Full receipt with rules, mixed checks, and build summary
    tampering = TamperingReport(
        flagged=True,
        modified_test_files=("tests/test_api.py",),
        reasons=("destructive edit in pre-existing test file: tests/test_api.py (-4 lines)",),
    )
    evidence = build_verification_evidence(
        stage_id="verify",
        checks=(
            CommandCheckResult("pytest -q", 0, "ok", "", 1.0, True),
            CommandCheckResult("ruff check src tests", 1, "", "E501", 0.5, False),
        ),
        tampering=tampering,
        risk_level=RiskLevel.HIGH_RISK,
        triggered_risk_rules=(
            "max_diff_lines:510>400",
            "test_tampering:destructive edit in pre-existing test file: "
            "tests/test_api.py (-4 lines)",
            "unknown_rule:alpha",
        ),
        recorded_at="2026-12-16T10:02:00+00:00",
    )
    steps = (
        _make_step(
            step_id=1,
            stage_id="build",
            role="builder",
            status="success",
            summary=(
                "[capture:aprobacion-movil]\n## Resumen\n"
                "Implementa el briefing ejecutivo en `AttentionBlock` y `web_api.py`."
            ),
            created_at="2026-12-16T10:01:00+00:00",
        ),
        _make_step(
            step_id=2,
            stage_id="verify",
            status="success",
            created_at="2026-12-16T10:02:00+00:00",
        ),
        _make_step(
            step_id=3,
            stage_id="code_audit",
            role="auditor",
            status="success",
            summary="Resumen truncado sin línea final...",
            created_at="2026-12-16T10:03:00+00:00",
        ),
    )

    first = build_approval_summary("Tarjeta de decisión", evidence, steps)
    second = build_approval_summary("Tarjeta de decisión", evidence, steps)
    assert approval_summary_to_dict(first) == approval_summary_to_dict(second)

    assert first.change_summary_missing is False
    assert "[capture:" not in first.change_summary
    assert "briefing ejecutivo" in first.change_summary
    assert [r.code for r in first.risk_rules] == [
        "max_diff_lines:510>400",
        "test_tampering:destructive edit in pre-existing test file: tests/test_api.py (-4 lines)",
        "unknown_rule:alpha",
    ]
    assert first.checks.passed_count == 1
    assert first.checks.failed_count == 1
    assert first.checks.passed_commands == ("pytest -q",)
    assert first.checks.failed_commands == ("ruff check src tests",)
    assert first.tampering_flagged is True
    assert first.tampering_audit is not None
    assert first.tampering_audit.status == "approved"
    assert first.tampering_audit.stage_id == "code_audit"


def test_resolve_tampering_audit_verdict_edge_cases() -> None:
    tampering = TamperingReport(
        flagged=True,
        modified_test_files=("tests/test_api.py",),
        reasons=("destructive edit in pre-existing test file: tests/test_api.py (-2 lines)",),
    )
    evidence = build_verification_evidence(
        stage_id="verify",
        tampering=tampering,
        recorded_at="2026-12-16T10:05:00+00:00",
    )

    # 1. Earlier approval followed by a second review requesting changes must NOT rescue approval
    steps_re_reviewed = (
        _make_step(step_id=1, stage_id="verify", created_at="2026-12-16T10:05:00+00:00"),
        _make_step(
            step_id=2,
            stage_id="code_audit",
            role="auditor",
            status="success",
            created_at="2026-12-16T10:06:00+00:00",
        ),
        _make_step(
            step_id=3,
            stage_id="review",
            role="auditor",
            status="request_changes",
            exit_code=0,
            summary="VERDICT: APPROVED (texto contradictorio en body)",
            created_at="2026-12-16T10:07:00+00:00",
        ),
    )
    v1 = resolve_tampering_audit_verdict(evidence, steps_re_reviewed)
    assert v1 is not None
    assert v1.status == "changes_requested"
    assert v1.stage_id == "review"

    # 1b. status='failure' with exit_code=0 and explicit REQUEST_CHANGES -> changes_requested
    steps_failure_explicit = (
        _make_step(step_id=1, stage_id="verify", created_at="2026-12-16T10:05:00+00:00"),
        _make_step(
            step_id=2,
            stage_id="code_audit",
            role="auditor",
            status="failure",
            exit_code=0,
            summary="Hallazgos bloqueantes.\nVERDICT: REQUEST_CHANGES",
            created_at="2026-12-16T10:06:00+00:00",
        ),
    )
    v1b = resolve_tampering_audit_verdict(evidence, steps_failure_explicit)
    assert v1b is not None
    assert v1b.status == "changes_requested"

    # 1c. status='failure' with exit_code=0 and NO explicit verdict (fail-closed) -> unavailable
    steps_failure_no_verdict = (
        _make_step(step_id=1, stage_id="verify", created_at="2026-12-16T10:05:00+00:00"),
        _make_step(
            step_id=2,
            stage_id="code_audit",
            role="auditor",
            status="failure",
            exit_code=0,
            summary="Revisión finalizada sin veredicto explícito.",
            created_at="2026-12-16T10:06:00+00:00",
        ),
    )
    v1c = resolve_tampering_audit_verdict(evidence, steps_failure_no_verdict)
    assert v1c is not None
    assert v1c.status == "unavailable"

    # 1d. status='failure' with exit_code=0 and contradictory APPROVED text -> unavailable
    steps_failure_contradictory = (
        _make_step(step_id=1, stage_id="verify", created_at="2026-12-16T10:05:00+00:00"),
        _make_step(
            step_id=2,
            stage_id="code_audit",
            role="auditor",
            status="failure",
            exit_code=0,
            summary="VERDICT: APPROVED (texto contradictorio en body)",
            created_at="2026-12-16T10:06:00+00:00",
        ),
    )
    v1d = resolve_tampering_audit_verdict(evidence, steps_failure_contradictory)
    assert v1d is not None
    assert v1d.status == "unavailable"

    # 2. Earlier approval followed by a new verification must NOT rescue old approval
    steps_re_verified = (
        _make_step(step_id=1, stage_id="verify", created_at="2026-12-16T10:01:00+00:00"),
        _make_step(
            step_id=2,
            stage_id="code_audit",
            role="auditor",
            status="success",
            created_at="2026-12-16T10:02:00+00:00",
        ),
        _make_step(
            step_id=3,
            stage_id="build",
            role="builder",
            status="success",
            created_at="2026-12-16T10:04:00+00:00",
        ),
        _make_step(step_id=4, stage_id="verify", created_at="2026-12-16T10:05:00+00:00"),
    )
    v2 = resolve_tampering_audit_verdict(evidence, steps_re_verified)
    assert v2 is not None
    assert v2.status == "unavailable"

    # 3. Technical error in auditor step does NOT credit approval
    steps_error = (
        _make_step(step_id=1, stage_id="verify", created_at="2026-12-16T10:05:00+00:00"),
        _make_step(
            step_id=2,
            stage_id="code_audit",
            role="auditor",
            status="failure",
            exit_code=1,
            error="Runner timed out",
            summary="VERDICT: APPROVED",
            created_at="2026-12-16T10:06:00+00:00",
        ),
    )
    v3 = resolve_tampering_audit_verdict(evidence, steps_error)
    assert v3 is not None
    assert v3.status == "unavailable"

    # 4. Skipped passive review does NOT credit approval
    steps_skipped = (
        _make_step(step_id=1, stage_id="verify", created_at="2026-12-16T10:05:00+00:00"),
        _make_step(
            step_id=2,
            stage_id="review",
            role="auditor",
            status="skipped_passive",
            created_at="2026-12-16T10:06:00+00:00",
        ),
    )
    v4 = resolve_tampering_audit_verdict(evidence, steps_skipped)
    assert v4 is not None
    assert v4.status == "unavailable"

    # 5. Escalated review is distinguished
    steps_escalated = (
        _make_step(step_id=1, stage_id="verify", created_at="2026-12-16T10:05:00+00:00"),
        _make_step(
            step_id=2,
            stage_id="code_audit",
            role="auditor",
            status="escalate",
            created_at="2026-12-16T10:06:00+00:00",
        ),
    )
    v5 = resolve_tampering_audit_verdict(evidence, steps_escalated)
    assert v5 is not None
    assert v5.status == "escalated"

    # 6. Ambiguous/unknown status with truncated summary does NOT credit approval
    steps_ambiguous = (
        _make_step(step_id=1, stage_id="verify", created_at="2026-12-16T10:05:00+00:00"),
        _make_step(
            step_id=2,
            stage_id="code_audit",
            role="auditor",
            status="unknown",
            summary="Looks good so far...",
            created_at="2026-12-16T10:06:00+00:00",
        ),
    )
    v6 = resolve_tampering_audit_verdict(evidence, steps_ambiguous)
    assert v6 is not None
    assert v6.status == "unavailable"

    # 7. Stale evidence never credits approval
    steps_approved = (
        _make_step(step_id=1, stage_id="verify", created_at="2026-12-16T10:05:00+00:00"),
        _make_step(
            step_id=2,
            stage_id="code_audit",
            role="auditor",
            status="success",
            created_at="2026-12-16T10:06:00+00:00",
        ),
    )
    v7 = resolve_tampering_audit_verdict(evidence, steps_approved, evidence_stale=True)
    assert v7 is not None
    assert v7.status == "unavailable"


def test_resolve_tampering_audit_verdict_ignores_auxiliary_step_runners() -> None:
    tampering = TamperingReport(
        flagged=True,
        modified_test_files=("tests/test_api.py",),
        reasons=("destructive edit in pre-existing test file: tests/test_api.py (-2 lines)",),
    )
    evidence = build_verification_evidence(
        stage_id="verify",
        tampering=tampering,
        recorded_at="2026-12-16T10:05:00+00:00",
    )

    # 1. Auditor requested changes, followed by human_governance approval on same stage
    steps_human_gov = (
        _make_step(
            step_id=1,
            stage_id="verify",
            runner="subprocess_checker",
            created_at="2026-12-16T10:05:00+00:00",
        ),
        _make_step(
            step_id=2,
            stage_id="code_audit",
            role="auditor",
            runner="opencode",
            status="failure",
            exit_code=0,
            summary="VERDICT: REQUEST_CHANGES",
            created_at="2026-12-16T10:06:00+00:00",
        ),
        _make_step(
            step_id=3,
            stage_id="code_audit",
            role=None,
            runner="human_governance",
            status="approved",
            summary="Human approved manually",
            created_at="2026-12-16T10:07:00+00:00",
        ),
    )
    v_gov = resolve_tampering_audit_verdict(evidence, steps_human_gov)
    assert v_gov is not None
    assert v_gov.status == "changes_requested"

    # 2. operational_context success on code_audit must NEVER count as Auditor approval
    steps_ops_ctx = (
        _make_step(
            step_id=1,
            stage_id="verify",
            runner="subprocess_checker",
            created_at="2026-12-16T10:05:00+00:00",
        ),
        _make_step(
            step_id=2,
            stage_id="code_audit",
            role=None,
            runner="operational_context",
            status="success",
            summary="Injected operational context",
            created_at="2026-12-16T10:06:00+00:00",
        ),
    )
    v_ops = resolve_tampering_audit_verdict(evidence, steps_ops_ctx)
    assert v_ops is not None
    assert v_ops.status == "unavailable"

    # 3. Auxiliary step on build stage must not leak into change_summary
    summary = build_approval_summary(
        "Título tarea",
        evidence,
        (
            _make_step(
                step_id=1,
                stage_id="build",
                runner="operational_context",
                status="success",
                summary="Contexto operativo auxiliar",
                created_at="2026-12-16T10:01:00+00:00",
            ),
        ),
    )
    assert summary.change_summary_missing is True
    assert "Contexto operativo auxiliar" not in summary.change_summary


def test_resolve_tampering_audit_verdict_requires_receipt_correspondence() -> None:
    tampering = TamperingReport(
        flagged=True,
        modified_test_files=("tests/test_api.py",),
        reasons=("destructive edit in pre-existing test file: tests/test_api.py (-2 lines)",),
    )
    # Attempt 1 verify + approved audit in step_runs
    attempt1_steps = (
        _make_step(
            step_id=1,
            stage_id="verify",
            runner="subprocess_checker",
            attempt=1,
            created_at="2026-12-16T10:01:00+00:00",
        ),
        _make_step(
            step_id=2,
            stage_id="code_audit",
            role="auditor",
            runner="opencode",
            attempt=1,
            status="success",
            created_at="2026-12-16T10:02:00+00:00",
        ),
    )

    # Receipt from attempt 2 recorded AFTER attempt 1 audit, without attempt 2 verify step yet
    attempt2_evidence = VerificationEvidence(
        stage_id="verify",
        attempt=2,
        tampering=tampering,
        recorded_at="2026-12-16T10:05:00+00:00",
    )
    v_stale_attempt = resolve_tampering_audit_verdict(attempt2_evidence, attempt1_steps)
    assert v_stale_attempt is not None
    assert v_stale_attempt.status == "unavailable"

    # Same scenario without recorded_at timestamp must still refuse attempt 1's approval
    attempt2_no_ts = VerificationEvidence(
        stage_id="verify",
        attempt=2,
        tampering=tampering,
        recorded_at="",
    )
    v_no_ts = resolve_tampering_audit_verdict(attempt2_no_ts, attempt1_steps)
    assert v_no_ts is not None
    assert v_no_ts.status == "unavailable"

    # Attempt 2 receipt with recorded_at earlier than attempt 1's audit must STILL refuse attempt 1
    attempt2_earlier_ts = VerificationEvidence(
        stage_id="verify",
        attempt=2,
        tampering=tampering,
        recorded_at="2026-12-16T10:01:30+00:00",
    )
    v_cross_attempt_ts = resolve_tampering_audit_verdict(attempt2_earlier_ts, attempt1_steps)
    assert v_cross_attempt_ts is not None
    assert v_cross_attempt_ts.status == "unavailable"

    # Once verify attempt 2 and a subsequent auditor step run, approval applies
    steps_with_new_audit = attempt1_steps + (
        _make_step(
            step_id=3,
            stage_id="verify",
            runner="subprocess_checker",
            attempt=2,
            status="success",
            created_at="2026-12-16T10:05:00+00:00",
        ),
        _make_step(
            step_id=4,
            stage_id="code_audit",
            role="auditor",
            runner="opencode",
            attempt=1,
            status="success",
            created_at="2026-12-16T10:06:00+00:00",
        ),
    )
    v_current = resolve_tampering_audit_verdict(attempt2_evidence, steps_with_new_audit)
    assert v_current is not None
    assert v_current.status == "approved"
    assert v_current.stage_id == "code_audit"


def test_resolve_tampering_audit_verdict_strict_role_rdd_gate_and_delivery_refresh() -> None:
    tampering = TamperingReport(
        flagged=True,
        modified_test_files=("tests/test_api.py",),
        reasons=("destructive edit in pre-existing test file: tests/test_api.py (-2 lines)",),
    )
    evidence = VerificationEvidence(
        stage_id="verify",
        attempt=1,
        tampering=tampering,
        recorded_at="2026-12-16T10:05:00+00:00",
    )

    # 1. Non-auditor roles on code_audit must NEVER credit Auditor approval
    for non_auditor_role in (None, "builder", "spec_writer"):
        steps_wrong_role = (
            _make_step(
                step_id=1,
                stage_id="verify",
                runner="subprocess_checker",
                attempt=1,
                created_at="2026-12-16T10:05:00+00:00",
            ),
            _make_step(
                step_id=2,
                stage_id="code_audit",
                role=non_auditor_role,
                runner="opencode",
                attempt=1,
                status="success",
                created_at="2026-12-16T10:06:00+00:00",
            ),
        )
        v_role = resolve_tampering_audit_verdict(evidence, steps_wrong_role)
        assert v_role is not None
        assert v_role.status == "unavailable"

    # 2. Real rdd_gate skipped_passive step must NOT be discarded in favor of an earlier approval
    steps_rdd_skipped = (
        _make_step(
            step_id=1,
            stage_id="verify",
            runner="subprocess_checker",
            attempt=1,
            created_at="2026-12-16T10:05:00+00:00",
        ),
        _make_step(
            step_id=2,
            stage_id="code_audit",
            role="auditor",
            runner="opencode",
            attempt=1,
            status="success",
            created_at="2026-12-16T10:06:00+00:00",
        ),
        _make_step(
            step_id=3,
            stage_id="review",
            role="auditor",
            runner="rdd_gate",
            attempt=1,
            status="skipped_passive",
            summary="Skipped by passive RDD gate",
            created_at="2026-12-16T10:07:00+00:00",
        ),
    )
    v_rdd = resolve_tampering_audit_verdict(evidence, steps_rdd_skipped)
    assert v_rdd is not None
    assert v_rdd.status == "unavailable"
    assert v_rdd.label == "Revisión omitida"

    # 3. Acceptance refresh updating evidence.recorded_at after audit must preserve valid approval
    steps_audited = (
        _make_step(
            step_id=1,
            stage_id="verify",
            runner="subprocess_checker",
            attempt=1,
            created_at="2026-12-16T10:05:00+00:00",
        ),
        _make_step(
            step_id=2,
            stage_id="code_audit",
            role="auditor",
            runner="opencode",
            attempt=1,
            status="success",
            created_at="2026-12-16T10:06:00+00:00",
        ),
    )
    refreshed_evidence = VerificationEvidence(
        stage_id="verify",
        attempt=1,
        tampering=tampering,
        recorded_at="2026-12-16T10:15:00+00:00",
    )
    v_refreshed = resolve_tampering_audit_verdict(refreshed_evidence, steps_audited)
    assert v_refreshed is not None
    assert v_refreshed.status == "approved"
    assert v_refreshed.stage_id == "code_audit"


def test_resolve_tampering_audit_verdict_refuses_earlier_audit_without_attempt() -> None:
    tampering = TamperingReport(
        flagged=True,
        modified_test_files=("tests/test_api.py",),
        reasons=("destructive edit in pre-existing test file: tests/test_api.py (-2 lines)",),
    )
    earlier_steps = (
        _make_step(
            step_id=1,
            stage_id="verify",
            runner="subprocess_checker",
            attempt=1,
            created_at="2026-12-16T10:00:00+00:00",
        ),
        _make_step(
            step_id=2,
            stage_id="code_audit",
            role="auditor",
            runner="opencode",
            attempt=1,
            status="success",
            created_at="2026-12-16T10:02:00+00:00",
        ),
    )

    # 1. Partial receipt at 10:05 without attempt MUST NOT reuse 10:02 approval
    partial_1005 = VerificationEvidence(
        stage_id="verify",
        attempt=None,
        tampering=tampering,
        recorded_at="2026-12-16T10:05:00+00:00",
    )
    v_stale_audit = resolve_tampering_audit_verdict(partial_1005, earlier_steps)
    assert v_stale_audit is not None
    assert v_stale_audit.status == "unavailable"

    # 2. Same partial receipt with empty stage_id MUST ALSO refuse 10:02 approval
    partial_empty_stage = VerificationEvidence(
        stage_id="",
        attempt=None,
        tampering=tampering,
        recorded_at="2026-12-16T10:05:00+00:00",
    )
    v_empty_stage = resolve_tampering_audit_verdict(partial_empty_stage, earlier_steps)
    assert v_empty_stage is not None
    assert v_empty_stage.status == "unavailable"

    # 3. Partial receipt at 10:05 without attempt DOES accept a subsequent 10:06 approval
    steps_with_1006 = earlier_steps + (
        _make_step(
            step_id=3,
            stage_id="code_audit",
            role="auditor",
            runner="opencode",
            attempt=2,
            status="success",
            created_at="2026-12-16T10:06:00+00:00",
        ),
    )
    v_later_audit = resolve_tampering_audit_verdict(partial_1005, steps_with_1006)
    assert v_later_audit is not None
    assert v_later_audit.status == "approved"
    assert v_later_audit.attempt == 2

    # 4. Partial receipt with missing step created_at MUST refuse attribution when recorded_at set
    steps_missing_ts = (
        _make_step(
            step_id=1,
            stage_id="verify",
            runner="subprocess_checker",
            attempt=1,
            created_at="2026-12-16T10:00:00+00:00",
        ),
        _make_step(
            step_id=2,
            stage_id="code_audit",
            role="auditor",
            runner="opencode",
            attempt=1,
            status="success",
            created_at="",
        ),
    )
    v_missing_ts = resolve_tampering_audit_verdict(partial_1005, steps_missing_ts)
    assert v_missing_ts is not None
    assert v_missing_ts.status == "unavailable"

    # 5. Partial receipt with no attempt, no recorded_at, and no matching verify step in step_runs
    partial_no_ts = VerificationEvidence(
        stage_id="verify",
        attempt=None,
        tampering=tampering,
        recorded_at=None,
    )
    audit_only = (
        _make_step(
            step_id=1,
            stage_id="code_audit",
            role="auditor",
            runner="opencode",
            attempt=1,
            status="success",
            created_at="2026-12-16T10:02:00+00:00",
        ),
    )
    v_unanchored = resolve_tampering_audit_verdict(partial_no_ts, audit_only)
    assert v_unanchored is not None
    assert v_unanchored.status == "unavailable"

    build_and_audit = (
        _make_step(
            step_id=1,
            stage_id="build",
            role="builder",
            runner="opencode",
            attempt=1,
            status="success",
            created_at="2026-12-16T10:00:00+00:00",
        ),
        _make_step(
            step_id=2,
            stage_id="code_audit",
            role="auditor",
            runner="opencode",
            attempt=1,
            status="success",
            created_at="2026-12-16T10:02:00+00:00",
        ),
    )
    v_no_verify_step = resolve_tampering_audit_verdict(partial_no_ts, build_and_audit)
    assert v_no_verify_step is not None
    assert v_no_verify_step.status == "unavailable"

    # 6. Partial receipt without attempt: approval followed by request_changes with empty
    # created_at MUST discard the earlier approval (never resurrect an earlier verdict)
    steps_approved_then_unverified_rc = (
        _make_step(
            step_id=1,
            stage_id="verify",
            runner="subprocess_checker",
            attempt=1,
            created_at="2026-12-16T10:00:00+00:00",
        ),
        _make_step(
            step_id=2,
            stage_id="code_audit",
            role="auditor",
            runner="opencode",
            attempt=1,
            status="success",
            created_at="2026-12-16T10:06:00+00:00",
        ),
        _make_step(
            step_id=3,
            stage_id="code_audit",
            role="auditor",
            runner="opencode",
            attempt=2,
            status="request_changes",
            created_at="",
        ),
    )
    v_resurrected = resolve_tampering_audit_verdict(partial_1005, steps_approved_then_unverified_rc)
    assert v_resurrected is not None
    assert v_resurrected.status == "unavailable"

    # 7. Partial 'verify' receipt without attempt followed by a DIFFERENT 'check' step + approved
    # audit must NOT attribute the check's audit to the verify receipt
    steps_different_verify_stage = (
        _make_step(
            step_id=1,
            stage_id="check",
            runner="subprocess_checker",
            attempt=1,
            created_at="2026-12-16T10:06:00+00:00",
        ),
        _make_step(
            step_id=2,
            stage_id="code_audit",
            role="auditor",
            runner="opencode",
            attempt=1,
            status="success",
            created_at="2026-12-16T10:07:00+00:00",
        ),
    )
    v_diff_stage = resolve_tampering_audit_verdict(partial_1005, steps_different_verify_stage)
    assert v_diff_stage is not None
    assert v_diff_stage.status == "unavailable"

    # 8. Receipt with neither stage_id nor recorded_at nor attempt after build + review must
    # return unavailable
    partial_no_stage_no_ts = VerificationEvidence(
        stage_id="",
        attempt=None,
        tampering=tampering,
        recorded_at="",
    )
    steps_build_and_review = (
        _make_step(
            step_id=1,
            stage_id="build",
            role="builder",
            runner="opencode",
            attempt=1,
            status="success",
            created_at="2026-12-16T10:00:00+00:00",
        ),
        _make_step(
            step_id=2,
            stage_id="review",
            role="auditor",
            runner="opencode",
            attempt=1,
            status="success",
            created_at="2026-12-16T10:02:00+00:00",
        ),
    )
    v_no_stage_no_ts = resolve_tampering_audit_verdict(
        partial_no_stage_no_ts, steps_build_and_review
    )
    assert v_no_stage_no_ts is not None
    assert v_no_stage_no_ts.status == "unavailable"


def test_extract_change_summary_does_not_reuse_previous_build_when_latest_has_no_text() -> None:
    evidence = VerificationEvidence(
        stage_id="verify",
        attempt=2,
        tampering=TamperingReport(flagged=False),
        recorded_at="2026-12-16T10:10:00+00:00",
    )
    steps = (
        _make_step(
            step_id=1,
            stage_id="build",
            role="builder",
            attempt=1,
            status="success",
            summary="Candidato anterior que fue rechazado en auditoría.",
            created_at="2026-12-16T10:01:00+00:00",
        ),
        _make_step(
            step_id=2,
            stage_id="build",
            role="builder",
            attempt=2,
            status="success",
            summary="[capture:aprobacion-movil]",
            created_at="2026-12-16T10:08:00+00:00",
        ),
    )

    summary = build_approval_summary("Tarjeta de decisión", evidence, steps)
    assert summary.change_summary_missing is True
    assert "Tarjeta de decisión" in summary.change_summary
    assert "rechazado en auditoría" not in summary.change_summary


def test_extract_change_summary_prefers_successful_consolidate_after_last_build() -> None:
    steps = (
        _make_step(
            step_id=1,
            stage_id="build",
            role="builder",
            status="success",
            summary="Implementación amplia del límite único.",
            created_at="2026-12-16T10:01:00+00:00",
        ),
        _make_step(
            step_id=2,
            stage_id="consolidate",
            role="consolidator",
            status="success",
            summary="Entrega consolidada: tope único de 10 llamadas por tarea.",
            created_at="2026-12-16T10:05:00+00:00",
        ),
    )
    summary, missing = extract_change_summary("Límite único", steps)
    assert missing is False
    assert summary == "Entrega consolidada: tope único de 10 llamadas por tarea."

    # A consolidate step before the last build is not preferred.
    interleaved = (
        _make_step(
            step_id=1,
            stage_id="consolidate",
            role="consolidator",
            status="success",
            summary="Consolidación antigua que quedó obsoleta.",
            created_at="2026-12-16T10:01:00+00:00",
        ),
        _make_step(
            step_id=2,
            stage_id="build",
            role="builder",
            status="success",
            summary="Implementación vigente tras la consolidación.",
            created_at="2026-12-16T10:05:00+00:00",
        ),
    )
    summary2, missing2 = extract_change_summary("Límite único", interleaved)
    assert missing2 is False
    assert summary2 == "Implementación vigente tras la consolidación."

    # Consolidate success with empty/capture-only text falls back to the latest build.
    empty_consolidate = (
        _make_step(
            step_id=1,
            stage_id="build",
            role="builder",
            status="success",
            summary="Implementación vigente del candidato final.",
            created_at="2026-12-16T10:01:00+00:00",
        ),
        _make_step(
            step_id=2,
            stage_id="consolidate",
            role="consolidator",
            status="success",
            summary="[capture:aprobacion-movil]",
            created_at="2026-12-16T10:05:00+00:00",
        ),
    )
    summary3, missing3 = extract_change_summary("Límite único", empty_consolidate)
    assert missing3 is False
    assert summary3 == "Implementación vigente del candidato final."


@pytest.mark.parametrize(
    "label",
    ["Risk:", "Riesgo:", "Verification:", "Checks:", "VERDICT:"],
)
def test_extract_change_summary_strips_trailing_internal_labels(label: str) -> None:
    steps = (
        _make_step(
            step_id=1,
            stage_id="build",
            role="builder",
            status="success",
            summary=(
                "Corregidos los 7 hallazgos de auditoría sobre el límite de llamadas. "
                f"{label} item 3 (detalle interno de la etapa)"
            ),
        ),
    )
    summary, missing = extract_change_summary("Límite único", steps)
    assert missing is False
    assert summary == "Corregidos los 7 hallazgos de auditoría sobre el límite de llamadas."
    assert label not in summary


def test_extract_change_summary_standalone_internal_label_and_mid_sentence_prose() -> None:
    only_risk = (
        _make_step(
            step_id=1,
            stage_id="build",
            role="builder",
            status="success",
            summary="Risk: none",
        ),
    )
    fallback, missing = extract_change_summary("Tarea sin texto", only_risk)
    assert missing is True
    assert "Tarea sin texto" in fallback
    assert "Risk:" not in fallback

    mid_sentence = (
        _make_step(
            step_id=1,
            stage_id="build",
            role="builder",
            status="success",
            summary="Soporta checks: unidad y e2e.\nRisk: item 3 (interno)\nVERDICT: APPROVED",
        ),
    )
    cleaned, missing_mid = extract_change_summary("Soporte checks", mid_sentence)
    assert missing_mid is False
    assert cleaned == "Soporta checks: unidad y e2e."


def test_extract_change_summary_truncates_at_sentence_or_word_boundary_within_limit() -> None:
    long_words = " ".join(["palabra"] * 80)
    steps = (
        _make_step(
            step_id=1,
            stage_id="build",
            role="builder",
            status="success",
            summary=long_words,
        ),
    )
    summary, missing = extract_change_summary("Tarea larga", steps)
    assert missing is False
    assert len(summary) <= 360
    assert summary.endswith("…")
    content = summary[:-1]
    assert content.endswith("palabra")
    assert "palab" not in content[-4:]

    sentences = " ".join(["Frase completa de la entrega."] * 20)
    steps_sentence = (
        _make_step(
            step_id=1,
            stage_id="build",
            role="builder",
            status="success",
            summary=sentences,
        ),
    )
    summary_sentence, missing_sentence = extract_change_summary("Tarea larga", steps_sentence)
    assert missing_sentence is False
    assert len(summary_sentence) <= 360
    assert summary_sentence[:-1].endswith(".")


def test_extract_change_summary_sanitizes_adversarial_whitespace_linearly() -> None:
    steps = (
        _make_step(
            step_id=1,
            stage_id="build",
            role="builder",
            status="success",
            summary=" \n" * 5000 + "x",
        ),
    )
    started = time.perf_counter()
    summary, missing = extract_change_summary("Tarea adversarial", steps)
    elapsed = time.perf_counter() - started
    assert missing is False
    assert elapsed < 0.1
    assert summary


def test_extract_change_summary_keeps_multiline_split_internal_label() -> None:
    steps = (
        _make_step(
            step_id=1,
            stage_id="build",
            role="builder",
            status="success",
            summary="Resumen válido.\nRisk\n: detalle",
        ),
    )
    summary, missing = extract_change_summary("Tarea multilínea", steps)
    assert missing is False
    assert "Risk" in summary
    assert summary == "Resumen válido. Risk : detalle"


def test_resolve_tampering_audit_verdict_treats_ambiguous_failure_mentions_as_unavailable() -> None:
    tampering = TamperingReport(
        flagged=True,
        modified_test_files=("tests/test_api.py",),
        reasons=("destructive edit in pre-existing test file: tests/test_api.py (-2 lines)",),
    )
    evidence = VerificationEvidence(
        stage_id="verify",
        attempt=1,
        tampering=tampering,
        recorded_at="2026-12-16T10:05:00+00:00",
    )

    ambiguous_summaries = (
        "El protocolo distingue REQUEST_CHANGES y APPROVED. Revisión incompleta...",
        "Ejemplo en prosa: `VERDICT: REQUEST_CHANGES` cuando hay bloqueantes.",
        "VERDICT: APPROVED\n...\nVERDICT: REQUEST_CHANGES",
    )
    for text in ambiguous_summaries:
        steps = (
            _make_step(step_id=1, stage_id="verify", created_at="2026-12-16T10:05:00+00:00"),
            _make_step(
                step_id=2,
                stage_id="code_audit",
                role="auditor",
                status="failure",
                exit_code=0,
                summary=text,
                created_at="2026-12-16T10:06:00+00:00",
            ),
        )
        verdict = resolve_tampering_audit_verdict(evidence, steps)
        assert verdict is not None
        assert verdict.status == "unavailable"

    explicit_steps = (
        _make_step(step_id=1, stage_id="verify", created_at="2026-12-16T10:05:00+00:00"),
        _make_step(
            step_id=2,
            stage_id="code_audit",
            role="auditor",
            status="failure",
            exit_code=0,
            summary="Hallazgo bloqueante reproducido.\n\nVERDICT: REQUEST_CHANGES",
            created_at="2026-12-16T10:06:00+00:00",
        ),
    )
    explicit_verdict = resolve_tampering_audit_verdict(evidence, explicit_steps)
    assert explicit_verdict is not None
    assert explicit_verdict.status == "changes_requested"


def test_inconsistent_tampering_receipts_are_never_clean_or_unflagged() -> None:
    cases = (
        TamperingReport(flagged=False, added_suppressions=("src/app.py:# noqa",)),
        TamperingReport(flagged=False, modified_check_configs=("web/package.json",)),
        TamperingReport(flagged=False, deleted_test_files=("tests/test_removed.py",)),
    )
    policy = RiskPolicyConfig(auto_merge_low_risk=True)
    for tampering in cases:
        assert tampering.is_flagged is True
        evidence = build_verification_evidence(
            stage_id="verify",
            tampering=tampering,
            recorded_at="2026-12-16T10:05:00+00:00",
        )
        risk = evaluate_risk(
            changed_files=("src/app.py",),
            added_lines=1,
            deleted_lines=1,
            policy=policy,
            tampering=tampering,
        )
        assert risk.level == RiskLevel.HIGH_RISK
        assert risk.requires_human_approval is True
        assert any(rule.startswith("test_tampering:") for rule in risk.triggered_rules)

        context = format_auditor_verification_context(evidence)
        assert "Anti-Gaming Diff Inspection: FLAGGED" in context
        assert "Anti-Gaming Diff Inspection: CLEAN" not in context

        pr_md = format_pr_evidence_markdown(evidence)
        assert "**Anti-Gaming**: FLAGGED" in pr_md

        compact = format_evidence_compact_summary(evidence)
        assert "tampering=FLAGGED" in compact
        assert "tampering=CLEAN" not in compact

        exception_report = format_exception_report(
            task_id="task-inconsistent",
            stage_id="verify",
            error="failed",
            evidence=evidence,
        )
        assert "Anti-Gaming alert:" in exception_report

        verdict = resolve_tampering_audit_verdict(evidence, ())
        assert verdict is not None
        assert verdict.status != "approved"

        summary = build_approval_summary("Tarea", evidence, ())
        assert summary.tampering_flagged is True
        assert summary.tampering_audit is not None
        assert summary.tampering_audit.status != "approved"

        payload = approval_summary_to_dict(summary)
        assert payload["tampering_flagged"] is True
        assert payload["tampering_audit"] is not None


def test_truncated_tests_fail_closed_for_preexisting_and_new_files() -> None:
    preexisting = analyze_test_tampering(
        (
            FileDiffDetail(
                path="tests/test_existing.py",
                status="M",
                added_lines=0,
                deleted_lines=0,
                content_truncated=True,
            ),
        )
    )
    assert preexisting.flagged is True
    assert "tests/test_existing.py" in preexisting.modified_test_files
    assert any("truncated" in reason.lower() for reason in preexisting.reasons)

    new_file = analyze_test_tampering(
        (
            FileDiffDetail(
                path="tests/test_new.py",
                status="A",
                added_lines=1,
                deleted_lines=0,
                content_truncated=True,
            ),
        )
    )
    assert new_file.flagged is True
    assert "tests/test_new.py" in new_file.modified_test_files
    assert any("truncated" in reason.lower() for reason in new_file.reasons)


def test_posix_backslash_paths_are_preserved_and_production_suppressions_flagged() -> None:
    for path in ("src/evals\\name.py", "src/tests\\name.py"):
        report = analyze_test_tampering(
            (
                FileDiffDetail(
                    path=path,
                    status="M",
                    added_lines=1,
                    deleted_lines=1,
                    base_content="value = 1\n",
                    candidate_content="value = 1  # noqa: TID251\n",
                ),
            )
        )
        assert report.flagged is True
        assert report.added_suppressions == (f"{path}:# noqa: tid251",)

    receipt_report = analyze_test_tampering(
        (
            FileDiffDetail(
                path="src/weird\\name.py",
                status="M",
                added_lines=1,
                deleted_lines=1,
                base_content="value = 1\n",
                candidate_content="value = 1  # noqa: TID251\n",
            ),
        )
    )
    assert receipt_report.flagged is True
    assert receipt_report.added_suppressions == ("src/weird\\name.py:# noqa: tid251",)
    assert is_check_config_path("pyproject.toml") is False
    assert RiskPolicyConfig().protected_paths == ("AGENTS.md", "pyproject.toml", ".github/")
