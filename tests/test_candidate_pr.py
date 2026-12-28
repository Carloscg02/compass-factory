"""Spec 69: the three candidate PR delivery routes share one verified publication seam."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from test_order_contract import git, reviewed_revision
from test_review_breaker import Lab

from compass_factory.core.merge_governance import MergeAuthorization, MergeAuthorizationError
from compass_factory.core.models import (
    DeliveryConfig,
    GovernanceConfig,
    PrDeliveryResult,
    RiskPolicyConfig,
    TaskStatus,
)
from compass_factory.ports.pr_delivery import PrDeliveryError

REMOTE = "github.com/a/b"
DRAFT_URL = f"https://{REMOTE}/pull/1"
READY_URL = f"https://{REMOTE}/pull/2"
EVIL_URL = "https://github.com/evil/other/pull/9"
UNPARSEABLE_URL = "not-a-pull-request-url"


class RecordingPrDelivery:
    def __init__(self, *, url: str = DRAFT_URL, action: str = "draft_created") -> None:
        self.url = url
        self.action = action
        self.failure: PrDeliveryError | None = None
        self.calls: list[dict[str, Any]] = []

    def deliver_pr(self, **kwargs: Any) -> PrDeliveryResult:
        self.calls.append(dict(kwargs))
        if self.failure is not None:
            raise self.failure
        return PrDeliveryResult(
            branch_name=kwargs["branch_name"],
            pr_url=self.url,
            draft=kwargs["draft"],
            merged=kwargs["auto_merge"] and not kwargs["draft"],
            action=self.action,
        )


def prepare(tmp_path: Path, route: str) -> tuple[Lab, RecordingPrDelivery]:
    high_risk = route in {"gate", "approve"}
    risk_policy = RiskPolicyConfig(
        protected_paths=("app.py",) if high_risk else (),
    )
    lab = Lab(tmp_path, risk_policy=risk_policy)
    git(lab.repo, "remote", "add", "origin", f"https://{REMOTE}.git")
    delivery = RecordingPrDelivery()
    lab.orch._pr_delivery = delivery
    lab.cfg = replace(
        lab.cfg,
        governance=(
            GovernanceConfig(protected_repos=(REMOTE,))
            if high_risk
            else lab.cfg.governance
        ),
        delivery=DeliveryConfig(enabled=True, draft_on_high_risk=True),
        git_sync=replace(
            lab.cfg.git_sync,
            fetch_before_worktree=False,
            merge_before_push=False,
        ),
    )
    lab.task_id = lab.orch.enqueue_task(lab.repo, "Publicar candidato", lab.cfg).task_id
    return lab, delivery


def gate_draft(lab: Lab, delivery: RecordingPrDelivery) -> None:
    delivery.url, delivery.action = DRAFT_URL, "draft_created"
    awaiting = lab.orch.run_task(lab.task_id, lab.repo, lab.cfg)
    assert awaiting.status is TaskStatus.AWAITING_APPROVAL
    assert awaiting.pr_url == DRAFT_URL


def publish_by_approval(
    lab: Lab,
    delivery: RecordingPrDelivery,
    *,
    url: str,
    action: str,
):
    gate_draft(lab, delivery)
    delivery.url, delivery.action = url, action
    return lab.orch.approve_task(
        lab.task_id,
        merge=True,
        config=lab.cfg,
        approved_by="web:operator",
        expected_revision=reviewed_revision(lab),
    )


def delivery_steps(lab: Lab):
    return [
        step
        for step in lab.store.list_step_runs(lab.task_id)
        if step.runner == "pr_delivery"
    ]


@pytest.mark.parametrize("route", ["gate", "final", "approve"])
def test_each_route_delivers_once_with_original_args_url_action_and_trace(
    tmp_path: Path,
    route: str,
) -> None:
    lab, delivery = prepare(tmp_path, route)
    if route == "approve":
        result = publish_by_approval(lab, delivery, url=READY_URL, action="pr_merged")
        expected = [(DRAFT_URL, "draft_created"), (READY_URL, "pr_merged")]
    else:
        url, action = (READY_URL, "pr_ready") if route == "final" else (
            DRAFT_URL,
            "draft_created",
        )
        delivery.url, delivery.action = url, action
        result = lab.orch.run_task(lab.task_id, lab.repo, lab.cfg)
        expected = [(url, action)]

    expected_status = {
        "gate": TaskStatus.AWAITING_APPROVAL,
        "final": TaskStatus.COMPLETED,
        "approve": TaskStatus.COMPLETED,
    }[route]
    assert result.status is expected_status
    assert result.pr_url == expected[-1][0]
    assert len(delivery.calls) == len(expected)

    steps = delivery_steps(lab)
    assert len(steps) == len(expected)
    assert [step.summary for step in steps] == [
        f"{action}: {url}" for url, action in expected
    ]
    assert all(
        step.task_id == lab.task_id
        and step.stage_id == "risk_gate"
        and step.status == "success"
        for step in steps
    )

    task = lab.store.get_task(lab.task_id)
    expected_drafts = {
        "gate": [True],
        "final": [False],
        "approve": [True, False],
    }[route]
    expected_merges = {
        "gate": [False],
        "final": [False],
        "approve": [False, True],
    }[route]
    expected_existing = {
        "gate": [None],
        "final": [None],
        "approve": [None, DRAFT_URL],
    }[route]
    expected_required = {
        "gate": [True],
        "final": [False],
        "approve": [True, True],
    }[route]
    assert [call["draft"] for call in delivery.calls] == expected_drafts
    assert [call["auto_merge"] for call in delivery.calls] == expected_merges
    assert [call["existing_pr_url"] for call in delivery.calls] == expected_existing
    assert [
        call["require_explicit_merge_authorization"] for call in delivery.calls
    ] == expected_required
    assert [call["expected_repo_remote"] for call in delivery.calls] == [
        REMOTE
    ] * len(expected)
    assert all(call["worktree_path"] == Path(task.worktree_path) for call in delivery.calls)
    assert all(call["branch_name"] == task.branch_name for call in delivery.calls)
    assert all(call["title"] == task.title for call in delivery.calls)
    assert all(
        call["body"].startswith(f"Task ID: {lab.task_id}")
        for call in delivery.calls
    )
    assert all(call["delivery_config"] == lab.cfg.delivery for call in delivery.calls)
    if route in {"gate", "final"}:
        assert delivery.calls[0]["merge_authorization"] is None
    else:
        assert delivery.calls[0]["merge_authorization"] is None
        authorization = delivery.calls[1]["merge_authorization"]
        assert isinstance(authorization, MergeAuthorization)
        assert authorization.approved_by == "web:operator"


def mismatch_message(url: str) -> str:
    slug = "github.com/evil/other" if url == EVIL_URL else "unparseable"
    return (
        f"Refusing delivery: PR '{url}' ({slug}) does not match verified "
        f"repository '{REMOTE}'."
    )


@pytest.mark.parametrize("route", ["gate", "final", "approve"])
@pytest.mark.parametrize("bad_url", [EVIL_URL, UNPARSEABLE_URL])
def test_bad_delivery_url_is_not_success_nor_adopted(
    tmp_path: Path,
    route: str,
    bad_url: str,
) -> None:
    lab, delivery = prepare(tmp_path, route)
    expected = mismatch_message(bad_url)

    if route == "approve":
        gate_draft(lab, delivery)
        delivery.url, delivery.action = bad_url, "pr_merged"
        with pytest.raises(MergeAuthorizationError) as caught:
            lab.orch.approve_task(
                lab.task_id,
                merge=True,
                config=lab.cfg,
                approved_by="web:operator",
                expected_revision=reviewed_revision(lab),
            )
        assert caught.value.status_code == 409
        assert caught.value.reason_code == "pr_url_remote_mismatch"
        assert str(caught.value) == expected
        task = lab.store.get_task(lab.task_id)
        assert task.status is TaskStatus.AWAITING_APPROVAL
        assert task.pr_url == DRAFT_URL
        assert len(delivery.calls) == 2
        steps = delivery_steps(lab)
        assert [step.status for step in steps] == ["success"]
        assert steps[0].summary == f"draft_created: {DRAFT_URL}"
        return

    delivery.url = bad_url
    delivery.action = "draft_created" if route == "gate" else "pr_ready"
    result = lab.orch.run_task(lab.task_id, lab.repo, lab.cfg)
    assert result.status is (
        TaskStatus.AWAITING_APPROVAL if route == "gate" else TaskStatus.FAILED
    )
    assert result.pr_url is None
    assert len(delivery.calls) == 1

    steps = delivery_steps(lab)
    assert len(steps) == 1
    assert steps[0].task_id == lab.task_id
    assert steps[0].stage_id == "risk_gate"
    assert steps[0].status == "failure"
    assert steps[0].error == expected

    if route == "gate":
        awaiting = [
            event
            for event in lab.events
            if event.event_type == "task_awaiting_approval"
        ]
        assert len(awaiting) == 1
        assert f"PR delivery warning: {expected}" in awaiting[0].message
    else:
        assert result.error == f"PR delivery failed: {expected}"


@pytest.mark.parametrize(
    ("failure", "expected_type", "status", "reason", "failure_trace"),
    [
        (
            PrDeliveryError("publish failed", reason_code="publish_failed"),
            PrDeliveryError,
            None,
            "publish_failed",
            True,
        ),
        (
            PrDeliveryError("forbidden", reason_code="denied", status_code=403),
            MergeAuthorizationError,
            403,
            "denied",
            False,
        ),
        (
            PrDeliveryError("conflict", reason_code="remote_conflict", status_code=409),
            MergeAuthorizationError,
            409,
            "remote_conflict",
            False,
        ),
    ],
)
def test_approval_keeps_authorization_errors_distinct_from_publication_errors(
    tmp_path: Path,
    failure: PrDeliveryError,
    expected_type: type[Exception],
    status: int | None,
    reason: str,
    failure_trace: bool,
) -> None:
    lab, delivery = prepare(tmp_path, "approve")
    gate_draft(lab, delivery)
    delivery.url, delivery.action = READY_URL, "pr_merged"
    delivery.failure = failure
    with pytest.raises(expected_type) as caught:
        lab.orch.approve_task(
            lab.task_id,
            merge=True,
            config=lab.cfg,
            approved_by="web:operator",
            expected_revision=reviewed_revision(lab),
        )

    assert str(caught.value) == str(failure)
    if status is not None:
        assert isinstance(caught.value, MergeAuthorizationError)
        assert (caught.value.status_code, caught.value.reason_code) == (status, reason)
    else:
        assert isinstance(caught.value, PrDeliveryError)
        assert caught.value.reason_code == reason
    task = lab.store.get_task(lab.task_id)
    assert task.status is TaskStatus.AWAITING_APPROVAL
    assert task.pr_url == DRAFT_URL
    assert len(delivery.calls) == 2

    steps = delivery_steps(lab)
    assert [step.status for step in steps] == (
        ["success", "failure"] if failure_trace else ["success"]
    )
    if failure_trace:
        assert steps[-1].task_id == lab.task_id
        assert steps[-1].stage_id == "risk_gate"
        assert steps[-1].error == str(failure)
