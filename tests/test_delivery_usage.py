import pytest

from compass_factory.core.audit_findings import INCONCLUSIVE_PREFIX
from compass_factory.core.delivery_usage import summarize_usage
from compass_factory.core.models import StepRunRecord


def run(**changes):
    values = dict(
        id=1,
        task_id="t",
        stage_id="build",
        role="builder",
        runner="codex",
        model="m",
        attempt=1,
        exit_code=0,
        status="success",
        duration_sec=2,
        input_tokens=10,
        output_tokens=3,
        cached_tokens=4,
        cost_usd=0.25,
        summary=None,
        error=None,
        created_at="now",
    )
    return StepRunRecord(**(values | changes))


def test_usage_excludes_gates_and_preserves_attempts():
    result = summarize_usage(
        [
            run(status="failure", role="auditor"),
            run(attempt=2, role="auditor"),
            run(runner="risk_gate", cost_usd=0),
        ],
        "metered",
    )
    assert result["calls"] == 2
    assert result["known_cost_usd"] == 0.5
    assert result["input_tokens"] == 20
    assert result["attempts"][1]["repeat_reason"] == "audit"
    assert result["cost_kind"] == "known"


def test_subscription_and_quota_do_not_expose_text():
    result = summarize_usage(
        [run(status="cooldown", error="quota exhausted secret", cost_usd=0)], "subscription"
    )
    assert result["cost_kind"] == "subscription"
    assert result["known_cost_usd"] is None
    assert result["quota"] == "exhausted"
    assert "secret" not in str(result)


def test_unknown_cost_is_not_zero():
    assert summarize_usage([run(cost_usd=0)])["cost_kind"] == "unknown"
    result = summarize_usage([run(), run(cost_usd=0)])
    assert result["cost_kind"] == "partial"
    assert result["known_cost_usd"] == 0.25
    assert summarize_usage([run(cost_usd=0)], "metered")["known_cost_usd"] is None
    assert summarize_usage([run(cost_usd=0)], "zeros_verified")["known_cost_usd"] == 0


def test_cross_stage_failure_causes_and_subscription_cost():
    result = summarize_usage(
        [
            run(runner="agy"),
            run(stage_id="check", runner="docker_checker", status="failure", exit_code=1),
            run(runner="agy", attempt=2),
            run(stage_id="acceptance", runner="acceptance", model=None),
            run(stage_id="check", runner="docker_checker", attempt=2),
            run(stage_id="code_audit", role="auditor", status="failure"),
            run(runner="agy", attempt=3),
        ],
        "subscription",
    )
    assert result["calls"] == 4
    assert result["known_cost_usd"] == 1
    rows = result["attempts"]
    assert rows[1]["failure_reason"] == "checks"
    assert rows[2]["repeat_reason"] == "checks"
    assert rows[-2]["failure_reason"] == "audit"
    assert rows[-1]["repeat_reason"] == "audit"


def test_unidentified_runner_and_failure_are_not_invented():
    result = summarize_usage([run(runner=None, model=None), run(status="failure")])
    assert result["calls"] == 1
    assert result["attempts"][-1]["failure_reason"] is None


def test_git_sync_counts_only_the_conflict_resolver():
    usage = summarize_usage(
        [
            run(
                stage_id="git_sync",
                runner="git_sync",
                model=None,
                role=None,
                input_tokens=0,
                output_tokens=0,
                cached_tokens=0,
                cost_usd=0,
            ),
            run(stage_id="git_sync", runner="git_sync", model="resolver", role="builder"),
        ]
    )
    assert usage["calls"] == 1
    assert usage["attempts"][0]["model"] == "resolver"
    assert usage["known_cost_usd"] == 0.25


def test_odd_counts_refutation_and_review_without_charging_brain_gate():
    usage = summarize_usage(
        [
            run(stage_id="implement", role="worker"),
            run(stage_id="review", role="refuter", status="refuter_error", exit_code=1),
            run(stage_id="review", role="reviewer", status="failure"),
            run(stage_id="implement", role="worker", attempt=2),
            run(stage_id="review", role="reviewer", attempt=2),
            run(
                stage_id="consolidate",
                role="consolidator",
                runner="brain_gate",
                status="skipped_no_brain",
            ),
        ]
    )
    assert usage["calls"] == 5
    assert usage["known_cost_usd"] == 1.25
    assert usage["attempts"][1]["failure_reason"] == "infrastructure"
    assert usage["attempts"][2]["failure_reason"] == "audit"
    assert usage["attempts"][3]["repeat_reason"] == "audit"


@pytest.mark.parametrize("runner", ["subprocess_checker", "docker_checker"])
@pytest.mark.parametrize(
    ("code", "cause"),
    [
        (1, "checks"),
        (2, "checks"),
        (-1, "infrastructure"),
        (125, "infrastructure"),
        (126, "infrastructure"),
        (127, "infrastructure"),
    ],
)
def test_checker_failure_cause_and_next_repeat(runner, code, cause):
    result = summarize_usage(
        [
            run(stage_id="check", runner=runner, status="failure", exit_code=code),
            run(stage_id="build", attempt=2),
        ],
        "subscription",
    )
    assert result["attempts"][0]["failure_reason"] == cause
    assert result["attempts"][1]["repeat_reason"] == cause


@pytest.mark.parametrize(
    ("code", "error", "reason", "quota"),
    [
        (0, f"{INCONCLUSIVE_PREFIX} quota exhausted. Reintente code_audit.", "protocol", "none"),
        (1, "quota exhausted", "quota", "exhausted"),
        (1, "Cooldown retry limit reached (2/2): rate limited", "quota", "cooldown"),
        (0, None, "audit", "none"),
        (1, "socket closed", "infrastructure", "none"),
    ],
)
def test_audit_receipt_and_next_repeat(code, error, reason, quota):
    usage = summarize_usage(
        [
            run(
                stage_id="code_audit", role="auditor", status="failure", exit_code=code, error=error
            ),
            run(stage_id="code_audit", role="auditor", attempt=2),
        ],
        "subscription",
    )
    failed, repeated = usage["attempts"]
    assert failed["failure_reason"] == repeated["repeat_reason"] == reason
    assert failed["quota"] == usage["quota"] == quota


def test_repeat_reason_is_only_attributed_to_the_next_repeated_agent_call():
    result = summarize_usage(
        [
            run(stage_id="check", runner="docker_checker", status="failure", exit_code=1),
            run(stage_id="build", attempt=1),
            run(stage_id="check", runner="docker_checker", attempt=2, status="success"),
        ],
        "subscription",
    )
    assert [row["repeat_reason"] for row in result["attempts"]] == [None, None, None]


def test_checker_diagnostics_are_not_provider_receipts():
    usage = summarize_usage(
        [
            run(
                runner="docker_checker",
                status="failure",
                exit_code=127,
                error="failed checking test named quota exhausted",
            ),
            run(
                runner="subprocess_checker", status="failure", exit_code=1, error="quota exhausted"
            ),
        ]
    )
    assert usage["quota"] == "none"
    assert [a["failure_reason"] for a in usage["attempts"]] == ["infrastructure", "checks"]


def test_protocol_receipt_on_a_custom_review_role():
    step = run(role="quality", status="failure", error=f"{INCONCLUSIVE_PREFIX} sin veredicto")
    assert summarize_usage([step])["attempts"][0]["failure_reason"] == "protocol"
