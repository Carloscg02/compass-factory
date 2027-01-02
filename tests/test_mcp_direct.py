"""Spec 91: BotLevel.DIRECT ("Dirigir") nativo en el servidor /mcp único."""

from __future__ import annotations

import asyncio
import secrets
import socket
import threading
import time
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
import uvicorn
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.exceptions import MCPError
from test_web_api_auth_and_rest import TEST_TOKEN, _build_test_context, _init_git_repo

from compass_factory.adapters.mcp_door import STATUS_RESOURCE_URI
from compass_factory.adapters.notifiers import (
    CompositeNotifier,
    JsonlFileNotifier,
    NullNotifier,
    TelegramNotifier,
    resolve_oob_notifiers,
)
from compass_factory.adapters.sqlite_bots import SqliteBotStore
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.web_api import _build_hitl_gate, create_web_app
from compass_factory.core.bots import (
    Bot,
    BotDesk,
    BotLevel,
    Grant,
    OperatorCallbacks,
    Proposal,
    key_hash,
    new_key,
)
from compass_factory.core.decision_gate import serialize_human_decision
from compass_factory.core.mcp_hitl import HitlError, HitlGate, HitlMode, HitlTicket
from compass_factory.core.merge_governance import is_valid_human_actor
from compass_factory.core.models import (
    CheckEvidenceItem,
    HumanDecisionPrompt,
    NotificationEvent,
    RiskLevel,
    StepRunInput,
    TaskStatus,
    VerificationEvidence,
)
from compass_factory.core.verification import serialize_verification_evidence

# ---- T1 · HitlGate puro y gobernanza de merge ------------------------------------------------


def test_hitl_default_mode_is_hybrid_and_inline_for_low_risk() -> None:
    gate = HitlGate()
    assert gate.mode is HitlMode.HYBRID

    ticket, inline = gate.prepare(
        action="approve",
        bot_id="bot-1",
        task_id="task-1",
        stage="risk_gate",
        summary="Approve low risk",
        merge=False,
        risk_level="low_risk",
    )

    assert inline is not None and inline.startswith("KB-")
    assert ticket.bot_id == "bot-1"
    assert ticket.out_of_band_required is False
    verified = gate.verify(
        ticket.ticket_id, inline.lower(), expected_action="approve", bot_id="bot-1"
    )
    assert verified.consumed is True
    assert verified.merge is False


def test_hitl_hybrid_merge_and_high_risk_require_out_of_band() -> None:
    seen: list[tuple[HitlTicket, str]] = []
    gate = HitlGate(mode=HitlMode.HYBRID, on_code=lambda t, c: seen.append((t, c)))

    merge_ticket, merge_inline = gate.prepare(
        action="approve",
        bot_id="bot-1",
        task_id="task-merge",
        stage="risk_gate",
        summary="Merge",
        merge=True,
        risk_level="low_risk",
    )
    assert merge_inline is None
    assert merge_ticket.out_of_band_required is True

    high_ticket, high_inline = gate.prepare(
        action="approve",
        bot_id="bot-1",
        task_id="task-high",
        stage="risk_gate",
        summary="High risk",
        merge=False,
        risk_level="high_risk",
    )
    assert high_inline is None
    assert high_ticket.out_of_band_required is True
    assert len(seen) == 2
    assert seen[0][0].ticket_id == merge_ticket.ticket_id
    assert seen[0][1].startswith("KB-")


def test_hitl_fails_closed_when_oob_channel_missing_or_raising() -> None:
    gate = HitlGate(mode=HitlMode.HYBRID, on_code=None)
    with pytest.raises(HitlError):
        gate.prepare(
            action="approve",
            bot_id="bot-1",
            task_id="task-merge",
            stage="risk_gate",
            summary="Merge",
            merge=True,
        )

    issued: list[HitlTicket] = []

    def broken_sink(ticket: HitlTicket, code: str) -> None:
        issued.append(ticket)
        raise RuntimeError("notifier down")

    failing = HitlGate(mode=HitlMode.HYBRID, on_code=broken_sink)
    with pytest.raises(HitlError):
        failing.prepare(
            action="approve",
            bot_id="bot-1",
            task_id="task-merge",
            stage="risk_gate",
            summary="Merge",
            merge=True,
        )
    assert issued
    with pytest.raises(HitlError):
        failing.verify(
            issued[0].ticket_id, "KB-ZZZZ", expected_action="approve", bot_id="bot-1"
        )


def test_hitl_verify_binds_bot_action_ttl_lockout_and_single_use() -> None:
    now = [100.0]
    codes: dict[str, str] = {}
    gate = HitlGate(
        mode=HitlMode.OUT_OF_BAND,
        ttl_sec=30,
        on_code=lambda t, c: codes.__setitem__(t.ticket_id, c),
        clock=lambda: now[0],
    )
    ticket, inline = gate.prepare(
        action="approve",
        bot_id="bot-1",
        task_id="task-1",
        stage="risk_gate",
        summary="Approve",
        merge=True,
    )
    assert inline is None
    code = codes[ticket.ticket_id]

    with pytest.raises(HitlError):
        gate.verify(ticket.ticket_id, code, expected_action="decide", bot_id="bot-1")
    with pytest.raises(HitlError):
        gate.verify(ticket.ticket_id, code, expected_action="approve", bot_id="bot-2")

    for expected in ("2 attempts", "1 attempts", "locked"):
        with pytest.raises(HitlError, match=expected):
            gate.verify(ticket.ticket_id, "KB-WRONG", expected_action="approve", bot_id="bot-1")
    with pytest.raises(HitlError, match="locked"):
        gate.verify(ticket.ticket_id, code, expected_action="approve", bot_id="bot-1")

    fresh, _ = gate.prepare(
        action="decide",
        bot_id="bot-1",
        task_id="task-2",
        stage="spec",
        summary="Choose",
        options_count=2,
    )
    with pytest.raises(HitlError, match="between 1 and 2"):
        gate.verify(
            fresh.ticket_id,
            codes[fresh.ticket_id],
            expected_action="decide",
            bot_id="bot-1",
            option=3,
        )
    verified = gate.verify(
        fresh.ticket_id,
        codes[fresh.ticket_id],
        expected_action="decide",
        bot_id="bot-1",
        option=2,
    )
    assert verified.consumed is True
    with pytest.raises(HitlError, match="already used"):
        gate.verify(
            fresh.ticket_id,
            codes[fresh.ticket_id],
            expected_action="decide",
            bot_id="bot-1",
            option=2,
        )

    expiring, _ = gate.prepare(
        action="approve",
        bot_id="bot-1",
        task_id="task-3",
        stage="risk_gate",
        summary="Expire",
        merge=True,
    )
    now[0] = 131.0
    with pytest.raises(HitlError, match="expired"):
        gate.verify(
            expiring.ticket_id,
            codes[expiring.ticket_id],
            expected_action="approve",
            bot_id="bot-1",
        )


def test_merge_governance_accepts_only_mcp_operator_hitl() -> None:
    assert is_valid_human_actor("mcp:operator+hitl") is True
    assert is_valid_human_actor("MCP:Operator+Hitl") is True
    for rejected in ("mcp:operator", "mcp:bot", "mcp:muse", "mcp:", "mcp:operator+hitl+bot"):
        assert is_valid_human_actor(rejected) is False
    assert is_valid_human_actor("web:operator") is True
    assert is_valid_human_actor("cli:carlos") is True


# ---- T2/T3 · Integración directa sobre /mcp ---------------------------------------------------

OWNER = {"Authorization": f"Bearer {TEST_TOKEN}"}
SPEC63_TOOLS = {
    "list_projects",
    "list_tasks",
    "get_task",
    "list_backlog",
    "propose_item",
    "launch_item",
}
DIRECT_TOOLS = {
    "factory_status",
    "list_projects",
    "list_backlog",
    "create_backlog_item",
    "update_backlog_item",
    "list_proposals",
    "settle_proposal",
    "launch_item",
    "list_tasks",
    "get_task_detail",
    "get_task_diff",
    "cancel_task",
    "request_changes",
    "retry_task",
    "prepare_approval",
    "confirm_approval",
    "prepare_decision",
    "confirm_decision",
}


class _RecordingNotifier:
    def __init__(self) -> None:
        self.events: list[NotificationEvent] = []

    def notify(self, event: NotificationEvent) -> None:
        self.events.append(event)


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _unwrap(result: Any) -> Any:
    assert not result.is_error, f"Unexpected tool error: {result.content[0].text}"
    data = result.structured_content
    if isinstance(data, dict) and set(data) == {"result"}:
        return data["result"]
    return data


@pytest.fixture
def direct_env(tmp_path: Path) -> Iterator[dict[str, Any]]:
    ctx, store, orchestrator, artifact_store, repo_path = _build_test_context(tmp_path)
    beta = tmp_path / "repo-beta"
    _init_git_repo(beta)
    ctx.config = replace(
        ctx.config, web=replace(ctx.config.web, repos={**ctx.config.web.repos, "beta": beta})
    )
    notifier = _RecordingNotifier()
    ctx.notifier = notifier

    # Running task with XSS title for HTML resource escaping.
    store.create_task("task-run", str(repo_path), "<script>alert(1)</script> Build API", "spec")
    store.transition_task("task-run", TaskStatus.RUNNING, current_stage="check")

    # Awaiting PR approval task with evidence and long diff.
    store.create_task("task-pr", str(repo_path), "Add /healthz endpoint", "spec")
    store.transition_task(
        "task-pr",
        TaskStatus.RUNNING,
        current_stage="risk_gate",
        pr_url="https://example.invalid/alpha/pull/7",
    )
    store.transition_task(
        "task-pr",
        TaskStatus.AWAITING_APPROVAL,
        current_stage="risk_gate",
        pr_url="https://example.invalid/alpha/pull/7",
    )
    evidence = VerificationEvidence(
        stage_id="check",
        checks=(CheckEvidenceItem(command="pytest", passed=True, exit_code=0, duration_sec=0.5),),
        all_checks_passed=True,
        risk_level=RiskLevel.LOW_RISK,
        candidate_digest="rev-sha-1234",
        attempt=1,
    )
    store.save_verification_evidence("task-pr", serialize_verification_evidence(evidence))
    artifact_store.save_diff_snapshot("task-pr", "diff --git a/a.py b/a.py\n" + ("+line\n" * 160))

    store.create_task("task-fb", str(repo_path), "Adjust logger format", "spec")
    store.transition_task("task-fb", TaskStatus.RUNNING, current_stage="risk_gate")
    store.transition_task("task-fb", TaskStatus.AWAITING_APPROVAL, current_stage="risk_gate")

    store.create_task("task-adr", str(repo_path), "Pick queue driver", "spec")
    store.transition_task("task-adr", TaskStatus.RUNNING, current_stage="spec")
    adr = serialize_human_decision(
        HumanDecisionPrompt(
            summary="Which queue backend?",
            affected_adrs=("ADR-0002",),
            options=("SQLite WAL", "Redis"),
        )
    )
    store.transition_task(
        "task-adr",
        TaskStatus.AWAITING_APPROVAL,
        current_stage="spec",
        pending_decision_json=adr,
    )

    store.create_task("task-fail", str(repo_path), "Repair flaky test", "spec")
    store.transition_task("task-fail", TaskStatus.RUNNING, current_stage="check")
    store.record_step_run(
        "task-fail",
        StepRunInput(
            stage_id="check", runner="check", status="failed", exit_code=1, error="AssertionError"
        ),
    )
    store.transition_task(
        "task-fail", TaskStatus.FAILED, current_stage="check", error="check failed"
    )

    store.create_task("task-pr-merge", str(repo_path), "Merge candidate", "spec")
    store.transition_task(
        "task-pr-merge",
        TaskStatus.RUNNING,
        current_stage="risk_gate",
        pr_url="https://example.invalid/alpha/pull/9",
    )
    store.transition_task(
        "task-pr-merge",
        TaskStatus.AWAITING_APPROVAL,
        current_stage="risk_gate",
        pr_url="https://example.invalid/alpha/pull/9",
    )
    store.save_verification_evidence(
        "task-pr-merge",
        serialize_verification_evidence(
            replace(evidence, candidate_digest="rev-sha-5678")
        ),
    )

    # Hidden beta task for project isolation.
    store.create_task("task-beta-secret", str(beta), "Beta Secreto", "spec")

    bot_store = SqliteBotStore(ctx.config.db_path)
    bot_store.initialize()
    muse = bot_store.create_bot(
        "Muse",
        key_hash(new_key()),
        [Grant(repo_alias="alpha", level=BotLevel.PROPOSE, daily_proposals=5)],
    )
    proposal_id = secrets.token_hex(6)
    bot_store.add_proposal(
        Proposal(
            proposal_id=proposal_id,
            bot_id=muse.bot_id,
            bot_name="Muse",
            repo_alias="alpha",
            title="Proposal from Muse",
            reason="Adds metrics endpoint.",
            details="- CA-1",
            created_at="2026-12-29T10:00:00+00:00",
        ),
        limit=5,
        since="2026-12-29T00:00:00+00:00",
    )

    app = create_web_app(ctx)
    port = _free_port()
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 20.0
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.02)
    assert server.started, "kband web app failed to start"
    try:
        yield {
            "url": f"http://127.0.0.1:{port}",
            "store": store,
            "notifier": notifier,
            "proposal_id": proposal_id,
        }
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def _create_bot(url: str, name: str, grants: list[dict[str, Any]]) -> dict[str, Any]:
    response = httpx.post(f"{url}/api/bots", json={"name": name, "grants": grants}, headers=OWNER)
    assert response.status_code == 201, response.text
    return response.json()


def test_direct_catalog_isolation_resource_and_operator_flows(direct_env: dict[str, Any]) -> None:
    url = direct_env["url"]
    proposal_id = direct_env["proposal_id"]
    store = direct_env["store"]
    notifier = direct_env["notifier"]
    made = _create_bot(
        url, "Direct", [{"repo_alias": "alpha", "level": "direct", "daily_proposals": 5}]
    )
    assert made["bot"]["grants"][0]["level"] == "direct"
    direct_key = made["key"]

    async def exercise() -> None:
        async with (
            httpx.AsyncClient(headers={"Authorization": f"Bearer {direct_key}"}) as http,
            streamable_http_client(f"{url}/mcp", http_client=http) as streams,
            ClientSession(streams[0], streams[1]) as session,
        ):
            await session.initialize()

            listed = (await session.list_tools()).tools
            assert {tool.name for tool in listed} == DIRECT_TOOLS
            status_tool = next(t for t in listed if t.name == "factory_status")
            assert status_tool.meta == {"ui": {"resourceUri": STATUS_RESOURCE_URI}}

            status = _unwrap(await session.call_tool("factory_status", {}))
            assert status["projects"] == ["alpha"]
            assert status["pending_proposals_count"] == 1
            ids = {t["task_id"] for key in ("attention", "running", "queued", "recent_failed")
                   for t in status[key]}
            assert {"task-pr", "task-fb", "task-adr", "task-run", "task-fail"} <= ids
            assert "task-beta-secret" not in ids

            projects = _unwrap(await session.call_tool("list_projects", {}))
            assert [repo["alias"] for repo in projects["repos"]] == ["alpha"]

            tasks = _unwrap(await session.call_tool("list_tasks", {}))
            assert "task-pr" in {t["task_id"] for t in tasks}
            assert "task-beta-secret" not in {t["task_id"] for t in tasks}

            hidden = await session.call_tool("get_task_detail", {"task_id": "task-beta-secret"})
            assert hidden.is_error
            assert "task-beta-secret" not in (hidden.content[0].text or "")

            proposals = _unwrap(await session.call_tool("list_proposals", {}))
            assert [p["proposal_id"] for p in proposals] == [proposal_id]

            res = await session.read_resource(STATUS_RESOURCE_URI)
            assert res.contents[0].mime_type == "text/html;profile=mcp-app"
            html_body = res.contents[0].text
            assert "--muted-foreground" in html_body
            assert "<script>alert(1)</script>" not in html_body
            assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html_body
            assert "Beta Secreto" not in html_body

            diff = _unwrap(
                await session.call_tool(
                    "get_task_diff", {"task_id": "task-pr", "max_chars": 500}
                )
            )
            assert diff["truncated"] is True
            assert len(diff["diff"]) == 500

            settled = _unwrap(
                await session.call_tool(
                    "settle_proposal", {"proposal_id": proposal_id, "action": "accept"}
                )
            )
            settled_item_id = settled["item"]["item_id"]
            updated = _unwrap(
                await session.call_tool(
                    "update_backlog_item",
                    {"item_id": settled_item_id, "title": "Updated", "priority": "P1"},
                )
            )
            assert (updated["title"], updated["priority"]) == ("Updated", "P1")

            created = _unwrap(
                await session.call_tool(
                    "create_backlog_item",
                    {"project": "alpha", "title": "Operator item", "summary": "Smoke"},
                )
            )
            done = _unwrap(
                await session.call_tool(
                    "update_backlog_item",
                    {"item_id": created["item_id"], "status": "DONE"},
                )
            )
            assert done["status"] == "DONE"
            denied_create = await session.call_tool(
                "create_backlog_item", {"project": "beta", "title": "Hidden"}
            )
            assert denied_create.is_error

            launched = _unwrap(
                await session.call_tool("launch_item", {"item_id": settled_item_id})
            )
            assert launched["task"]["status"] == "QUEUED"
            launched_task_id = launched["task"]["task_id"]
            cancelled = _unwrap(
                await session.call_tool(
                    "cancel_task", {"task_id": launched_task_id, "reason": "Not needed"}
                )
            )
            assert cancelled["task"]["status"] == "CANCELLED"

            revised = _unwrap(
                await session.call_tool(
                    "request_changes",
                    {"task_id": "task-fb", "message": "Include timestamp in logs"},
                )
            )
            assert revised["task"]["status"] == "QUEUED"

            retry_missing = await session.call_tool(
                "retry_task", {"task_id": "task-fail", "note": "Retry"}
            )
            assert retry_missing.is_error
            assert "recreate" in retry_missing.content[0].text
            retried = _unwrap(
                await session.call_tool(
                    "retry_task",
                    {"task_id": "task-fail", "note": "Retry", "worktree_recovery": "recreate"},
                )
            )
            assert retried["task"]["status"] == "QUEUED"

            # HYBRID inline approval (merge=False, low risk).
            prep = _unwrap(
                await session.call_tool("prepare_approval", {"task_id": "task-pr", "merge": False})
            )
            assert prep["requires_out_of_band"] is False
            assert prep["hitl_mode"] == "hybrid"
            assert prep["confirm_code"].startswith("KB-")
            assert prep["expected_revision"] == "rev-sha-1234"
            bad = await session.call_tool(
                "confirm_approval",
                {"ticket_id": prep["ticket_id"], "confirm_code": "KB-XXXX"},
            )
            assert bad.is_error
            approved = _unwrap(
                await session.call_tool(
                    "confirm_approval",
                    {
                        "ticket_id": prep["ticket_id"],
                        "confirm_code": prep["confirm_code"],
                        "note": "Looks clean",
                    },
                )
            )
            assert approved["task"]["status"] == "COMPLETED"
            assert store.get_task("task-pr").status is TaskStatus.COMPLETED

            # HYBRID inline ADR decision.
            prep_adr = _unwrap(
                await session.call_tool("prepare_decision", {"task_id": "task-adr"})
            )
            assert prep_adr["confirm_code"].startswith("KB-")
            assert prep_adr["question"] == "Which queue backend?"
            assert prep_adr["affected_adrs"] == ["ADR-0002"]
            assert len(prep_adr["options"]) == 2
            bad_opt = await session.call_tool(
                "confirm_decision",
                {
                    "ticket_id": prep_adr["ticket_id"],
                    "option": 9,
                    "confirm_code": prep_adr["confirm_code"],
                },
            )
            assert bad_opt.is_error
            decided = _unwrap(
                await session.call_tool(
                    "confirm_decision",
                    {
                        "ticket_id": prep_adr["ticket_id"],
                        "option": 2,
                        "confirm_code": prep_adr["confirm_code"],
                    },
                )
            )
            assert decided["task"]["status"] == "QUEUED"
            assert store.get_task("task-adr").status is TaskStatus.QUEUED

            # HYBRID out-of-band approval for merge=True.
            prep_merge = _unwrap(
                await session.call_tool(
                    "prepare_approval", {"task_id": "task-pr-merge", "merge": True}
                )
            )
            assert "confirm_code" not in prep_merge
            assert prep_merge["requires_out_of_band"] is True
            events = [
                e
                for e in notifier.events
                if e.event_type == "mcp_hitl_code" and e.task_id == "task-pr-merge"
            ]
            assert len(events) == 1
            assert events[0].hitl_code and events[0].hitl_code.startswith("KB-")
            assert events[0].hitl_action == "approve"
            assert events[0].hitl_merge is True
            assert events[0].hitl_ttl_sec is not None and events[0].hitl_ttl_sec > 0
            wrong_merge = await session.call_tool(
                "confirm_approval",
                {
                    "ticket_id": prep_merge["ticket_id"],
                    "confirm_code": "KB-XXXX",
                },
            )
            assert wrong_merge.is_error

    asyncio.run(exercise())


def test_spec63_keys_keep_exactly_six_tools_and_cannot_use_operator_tools(
    direct_env: dict[str, Any],
) -> None:
    url = direct_env["url"]

    async def check_level(level: str) -> None:
        made = _create_bot(url, f"Bot-{level}", [{"repo_alias": "alpha", "level": level}])
        key = made["key"]
        async with (
            httpx.AsyncClient(headers={"Authorization": f"Bearer {key}"}) as http,
            streamable_http_client(f"{url}/mcp", http_client=http) as streams,
            ClientSession(streams[0], streams[1]) as session,
        ):
            await session.initialize()
            tools = {tool.name for tool in (await session.list_tools()).tools}
            assert tools == SPEC63_TOOLS
            denied = await session.call_tool("factory_status", {})
            assert denied.is_error
            if level == "propose":
                bot_id = made["bot"]["bot_id"]
                bots = httpx.get(f"{url}/api/bots", headers=OWNER).json()["bots"]
                recent = next(b for b in bots if b["bot_id"] == bot_id)["recent_calls"]
                assert recent[0]["tool"] == "unknown_tool"
                assert recent[0]["outcome"] == "refused"

    for level in ("read", "propose", "launch"):
        asyncio.run(check_level(level))


def test_confirm_merge_requires_out_of_band_ticket(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    codes: dict[str, str] = {}
    gate = HitlGate(
        mode=HitlMode.INLINE,
        on_code=lambda ticket, code: codes.__setitem__(ticket.ticket_id, code),
    )
    approved_calls: list[dict[str, Any]] = []

    def approve_task(**kwargs: Any) -> dict[str, Any]:
        approved_calls.append(kwargs)
        return {"task": {"task_id": "t-1", "status": "COMPLETED", "current_stage": "risk_gate"}}

    tasks = SimpleNamespace(
        get_task=lambda task_id: SimpleNamespace(repo_path=str(repo), task_id=task_id)
    )
    desk = BotDesk(
        store=SimpleNamespace(),  # type: ignore[arg-type]
        tasks=tasks,
        backlog=SimpleNamespace(),  # type: ignore[arg-type]
        repos=lambda: {"alpha": repo},
        config_for=lambda _path: None,  # type: ignore[arg-type]
        diagnose=lambda task: None,  # type: ignore[arg-type]
        operator=OperatorCallbacks(
            task_detail=lambda task_id: {
                "task": {
                    "task_id": task_id,
                    "title": "Merge me",
                    "status": "AWAITING_APPROVAL",
                    "current_stage": "risk_gate",
                    "pr_url": "https://example.invalid/pull/1",
                },
                "pending_decision": None,
                "approval_summary": None,
                "merge_governance": None,
                "verification_evidence": {"risk_level": "low_risk", "candidate_digest": "abc1234"},
            },
            approve_task=approve_task,
        ),
        hitl=gate,
    )
    bot = Bot(
        bot_id="0123456789ab",
        name="Direct",
        created_at="2026-12-29T10:00:00+00:00",
        grants=(Grant(repo_alias="alpha", level=BotLevel.DIRECT),),
    )
    prep = desk.operator_prepare_approval(bot, "t-1", merge=True)
    assert prep["requires_out_of_band"] is False
    assert prep["confirm_code"] in codes.values()
    with pytest.raises(HitlError, match="out-of-band"):
        desk.operator_confirm_approval(bot, prep["ticket_id"], prep["confirm_code"])
    assert approved_calls == []

    # With a genuine out-of-band ticket, merge approval uses the governed MCP actor.
    oob_codes: dict[str, str] = {}
    oob_gate = HitlGate(
        on_code=lambda ticket, code: oob_codes.__setitem__(ticket.ticket_id, code)
    )
    oob_desk = BotDesk(
        store=SimpleNamespace(),  # type: ignore[arg-type]
        tasks=tasks,
        backlog=SimpleNamespace(),  # type: ignore[arg-type]
        repos=lambda: {"alpha": repo},
        config_for=lambda _path: None,  # type: ignore[arg-type]
        diagnose=lambda task: None,  # type: ignore[arg-type]
        operator=OperatorCallbacks(
            task_detail=desk.operator.task_detail if desk.operator else None,
            approve_task=approve_task,
        ),
        hitl=oob_gate,
    )
    oob_prep = oob_desk.operator_prepare_approval(bot, "t-1", merge=True)
    assert oob_prep["requires_out_of_band"] is True
    assert "confirm_code" not in oob_prep
    result = oob_desk.operator_confirm_approval(
        bot, oob_prep["ticket_id"], oob_codes[oob_prep["ticket_id"]]
    )
    assert result["task"]["status"] == "COMPLETED"
    assert len(approved_calls) == 1
    assert approved_calls[0]["approved_by"] == "mcp:operator+hitl"
    assert approved_calls[0]["merge"] is True


def test_bot_level_direct_order_and_has_direct() -> None:
    assert BotLevel.DIRECT.allows(BotLevel.LAUNCH)
    assert BotLevel.DIRECT.allows(BotLevel.PROPOSE)
    assert BotLevel.DIRECT.allows(BotLevel.READ)
    assert not BotLevel.LAUNCH.allows(BotLevel.DIRECT)
    assert Bot(
        bot_id="b",
        name="B",
        created_at="now",
        grants=(Grant(repo_alias="alpha", level=BotLevel.DIRECT),),
    ).has_direct()
    assert not Bot(
        bot_id="b",
        name="B",
        created_at="now",
        grants=(Grant(repo_alias="alpha", level=BotLevel.LAUNCH),),
    ).has_direct()


def test_telegram_notifier_formats_mcp_hitl_code() -> None:
    sent: list[tuple[int, str]] = []

    class _FakeTelegram:
        def send_message(
            self, chat_id: int, text: str, inline_keyboard: Any = None
        ) -> None:
            sent.append((chat_id, text))

    notifier = TelegramNotifier(client=_FakeTelegram(), chat_ids=[42])
    notifier.notify(
        NotificationEvent(
            event_type="mcp_hitl_code",
            task_id="task-42",
            repo_path="/tmp/alpha",
            title="Approve merge",
            status=TaskStatus.AWAITING_APPROVAL,
            stage_id="risk_gate",
            total_cost_usd=0.0,
            message="Code KB-ABCD",
            created_at="2026-12-29T10:00:00+00:00",
            hitl_code="KB-ABCD",
            hitl_action="approve",
            hitl_merge=True,
            hitl_ttl_sec=300,
        )
    )
    assert len(sent) == 1
    text = sent[0][1]
    for expected in ("KB-ABCD", "approve", "task-42", "risk_gate", "sí", "300"):
        assert expected in text


# ---- Spec 91 audit fixes · OOB notifier filtering and fail-closed delivery -------------------


class _FailingNotifier:
    def __init__(self) -> None:
        self.events: list[NotificationEvent] = []

    def notify(self, event: NotificationEvent) -> None:
        self.events.append(event)
        raise RuntimeError("notifier down")


class _FakeTelegramClient:
    def send_message(self, chat_id: int, text: str, inline_keyboard: Any = None) -> None:
        _ = (chat_id, text, inline_keyboard)


def test_oob_notifier_resolution_filters_non_effective_channels(tmp_path: Path) -> None:
    events = tmp_path / "events.jsonl"
    jsonl = JsonlFileNotifier(events)
    assert resolve_oob_notifiers(None) == ()
    assert resolve_oob_notifiers(NullNotifier()) == ()
    assert resolve_oob_notifiers(jsonl) == ()
    assert resolve_oob_notifiers(CompositeNotifier([])) == ()
    assert resolve_oob_notifiers(CompositeNotifier([NullNotifier()])) == ()
    assert resolve_oob_notifiers(TelegramNotifier(_FakeTelegramClient(), [])) == ()
    good = _RecordingNotifier()
    tg = TelegramNotifier(_FakeTelegramClient(), [7])
    nested = CompositeNotifier(
        [
            jsonl,
            NullNotifier(),
            CompositeNotifier([good, CompositeNotifier([tg, CompositeNotifier([])])]),
        ]
    )
    assert resolve_oob_notifiers(nested) == (good, tg)
    assert not events.exists()


def test_jsonl_notifier_never_writes_hitl_code_events(tmp_path: Path) -> None:
    events = tmp_path / "events.jsonl"
    jsonl = JsonlFileNotifier(events)
    jsonl.notify(
        NotificationEvent(
            event_type="mcp_hitl_code",
            task_id="task-secret",
            repo_path="/tmp/alpha",
            title="Approve merge",
            status=TaskStatus.AWAITING_APPROVAL,
            stage_id="risk_gate",
            total_cost_usd=0.0,
            message="Confirmation code KB-LEAK",
            created_at="2026-12-29T10:00:00+00:00",
            hitl_code="KB-LEAK",
            hitl_action="approve",
            hitl_merge=True,
            hitl_ttl_sec=300,
        )
    )
    assert not events.exists()
    jsonl.notify(
        NotificationEvent(
            event_type="task_completed",
            task_id="task-ok",
            repo_path="/tmp/alpha",
            title="Done",
            status=TaskStatus.COMPLETED,
            stage_id="risk_gate",
            total_cost_usd=0.0,
            message="",
            created_at="2026-12-29T10:00:00+00:00",
        )
    )
    content = events.read_text(encoding="utf-8")
    assert "KB-LEAK" not in content
    assert "mcp_hitl_code" not in content
    assert "task_completed" in content


def test_build_hitl_gate_fails_closed_without_effective_oob(tmp_path: Path) -> None:
    events = tmp_path / "events.jsonl"
    store = SimpleNamespace(get_task=lambda _task_id: None)
    cases: list[Any] = [
        None,
        NullNotifier(),
        JsonlFileNotifier(events),
        CompositeNotifier([]),
        CompositeNotifier([NullNotifier()]),
        CompositeNotifier([JsonlFileNotifier(events)]),
    ]
    for notifier in cases:
        gate = _build_hitl_gate(SimpleNamespace(notifier=notifier, store=store))
        with pytest.raises(HitlError):
            gate.prepare(
                action="approve",
                bot_id="bot-1",
                task_id="task-merge",
                stage="risk_gate",
                summary="Merge",
                merge=True,
            )
    assert not events.exists()


def test_build_hitl_gate_delivers_directly_and_propagates_all_failures() -> None:
    store = SimpleNamespace(get_task=lambda _task_id: None)
    failing = _FailingNotifier()
    failing_gate = _build_hitl_gate(
        SimpleNamespace(notifier=CompositeNotifier([failing]), store=store)
    )
    with pytest.raises(HitlError):
        failing_gate.prepare(
            action="approve",
            bot_id="bot-1",
            task_id="task-merge",
            stage="risk_gate",
            summary="Merge",
            merge=True,
        )
    assert failing.events and failing.events[0].event_type == "mcp_hitl_code"
    with pytest.raises(HitlError):
        failing_gate.verify(
            "ht-does-not-exist", "KB-ZZZZ", expected_action="approve", bot_id="bot-1"
        )

    good = _RecordingNotifier()
    mixed_gate = _build_hitl_gate(
        SimpleNamespace(notifier=CompositeNotifier([_FailingNotifier(), good]), store=store)
    )
    ticket, inline = mixed_gate.prepare(
        action="approve",
        bot_id="bot-1",
        task_id="task-merge",
        stage="risk_gate",
        summary="Merge",
        merge=True,
    )
    assert inline is None
    assert ticket.out_of_band_required is True
    assert len(good.events) == 1
    assert good.events[0].hitl_code


# ---- Spec 91 audit fixes · ticket state drift and mixed permission matrix --------------------


def test_approval_and_decision_tickets_reject_state_drift(direct_env: dict[str, Any]) -> None:
    url = direct_env["url"]
    store = direct_env["store"]
    repo_path = store.get_task("task-pr").repo_path
    made = _create_bot(url, "Drift", [{"repo_alias": "alpha", "level": "direct"}])
    direct_key = made["key"]

    def save_evidence(task_id: str, *, digest: str, risk: RiskLevel) -> None:
        store.save_verification_evidence(
            task_id,
            serialize_verification_evidence(
                VerificationEvidence(
                    stage_id="check",
                    checks=(
                        CheckEvidenceItem(
                            command="pytest", passed=True, exit_code=0, duration_sec=0.5
                        ),
                    ),
                    all_checks_passed=True,
                    risk_level=risk,
                    candidate_digest=digest,
                    attempt=1,
                )
            ),
        )

    def make_approval_task(
        task_id: str,
        *,
        pr_url: str = "https://example.invalid/alpha/pull/11",
        digest: str = "rev-initial",
        risk: RiskLevel = RiskLevel.LOW_RISK,
    ) -> None:
        store.create_task(task_id, repo_path, f"Drift {task_id}", "spec")
        store.transition_task(
            task_id, TaskStatus.RUNNING, current_stage="risk_gate", pr_url=pr_url
        )
        store.transition_task(
            task_id, TaskStatus.AWAITING_APPROVAL, current_stage="risk_gate", pr_url=pr_url
        )
        save_evidence(task_id, digest=digest, risk=risk)

    def make_decision_task(
        task_id: str,
        *,
        summary: str = "Which DB?",
        options: tuple[str, ...] = ("SQLite", "Postgres"),
    ) -> None:
        store.create_task(task_id, repo_path, f"Decision {task_id}", "spec")
        store.transition_task(task_id, TaskStatus.RUNNING, current_stage="spec")
        store.transition_task(
            task_id,
            TaskStatus.AWAITING_APPROVAL,
            current_stage="spec",
            pending_decision_json=serialize_human_decision(
                HumanDecisionPrompt(
                    summary=summary,
                    affected_adrs=("ADR-0002",),
                    options=options,
                )
            ),
        )

    async def exercise() -> None:
        async with (
            httpx.AsyncClient(headers={"Authorization": f"Bearer {direct_key}"}) as http,
            streamable_http_client(f"{url}/mcp", http_client=http) as streams,
            ClientSession(streams[0], streams[1]) as session,
        ):
            await session.initialize()

            approval_mutations = [
                (
                    "task-drift-stage",
                    lambda: store.transition_task(
                        "task-drift-stage", TaskStatus.AWAITING_APPROVAL, current_stage="spec"
                    ),
                ),
                (
                    "task-drift-revision",
                    lambda: save_evidence(
                        "task-drift-revision", digest="rev-changed", risk=RiskLevel.LOW_RISK
                    ),
                ),
                (
                    "task-drift-pr",
                    lambda: store.transition_task(
                        "task-drift-pr",
                        TaskStatus.AWAITING_APPROVAL,
                        pr_url="https://example.invalid/alpha/pull/99",
                    ),
                ),
                (
                    "task-drift-risk",
                    lambda: save_evidence(
                        "task-drift-risk", digest="rev-initial", risk=RiskLevel.HIGH_RISK
                    ),
                ),
            ]
            for task_id, mutate in approval_mutations:
                make_approval_task(task_id)
                prep = _unwrap(
                    await session.call_tool(
                        "prepare_approval", {"task_id": task_id, "merge": False}
                    )
                )
                assert prep["confirm_code"].startswith("KB-")
                mutate()
                stale = await session.call_tool(
                    "confirm_approval",
                    {"ticket_id": prep["ticket_id"], "confirm_code": prep["confirm_code"]},
                )
                assert stale.is_error
                assert "Task state changed since prepare_approval" in stale.content[0].text
                assert store.get_task(task_id).status is TaskStatus.AWAITING_APPROVAL

            make_decision_task("task-ddrift-question", summary="Which DB?")
            prep_q = _unwrap(
                await session.call_tool(
                    "prepare_decision", {"task_id": "task-ddrift-question"}
                )
            )
            store.transition_task(
                "task-ddrift-question",
                TaskStatus.AWAITING_APPROVAL,
                pending_decision_json=serialize_human_decision(
                    HumanDecisionPrompt(
                        summary="Which queue?",
                        affected_adrs=("ADR-0002",),
                        options=("SQLite", "Postgres"),
                    )
                ),
            )
            stale_q = await session.call_tool(
                "confirm_decision",
                {
                    "ticket_id": prep_q["ticket_id"],
                    "option": 1,
                    "confirm_code": prep_q["confirm_code"],
                },
            )
            assert stale_q.is_error
            assert "Pending decision or task state changed since prepare_decision" in (
                stale_q.content[0].text
            )
            assert store.get_task("task-ddrift-question").status is TaskStatus.AWAITING_APPROVAL

            make_decision_task("task-ddrift-options")
            prep_o = _unwrap(
                await session.call_tool(
                    "prepare_decision", {"task_id": "task-ddrift-options"}
                )
            )
            store.transition_task(
                "task-ddrift-options",
                TaskStatus.AWAITING_APPROVAL,
                pending_decision_json=serialize_human_decision(
                    HumanDecisionPrompt(
                        summary="Which DB?",
                        affected_adrs=("ADR-0002",),
                        options=("SQLite", "MySQL"),
                    )
                ),
            )
            stale_o = await session.call_tool(
                "confirm_decision",
                {
                    "ticket_id": prep_o["ticket_id"],
                    "option": 1,
                    "confirm_code": prep_o["confirm_code"],
                },
            )
            assert stale_o.is_error
            assert "Pending decision or task state changed since prepare_decision" in (
                stale_o.content[0].text
            )
            assert store.get_task("task-ddrift-options").status is TaskStatus.AWAITING_APPROVAL

    asyncio.run(exercise())


def test_direct_in_one_project_does_not_grant_operator_access_elsewhere(
    direct_env: dict[str, Any],
) -> None:
    url = direct_env["url"]
    beta_item = httpx.post(
        f"{url}/api/backlog",
        json={"repo_alias": "beta", "title": "Beta item"},
        headers=OWNER,
    )
    assert beta_item.status_code == 201, beta_item.text
    beta_item_id = beta_item.json()["item"]["item_id"]

    for level in ("read", "propose", "launch"):
        made = _create_bot(
            url,
            f"Mixed-{level}",
            [
                {"repo_alias": "alpha", "level": "direct"},
                {"repo_alias": "beta", "level": level},
            ],
        )
        key = made["key"]

        async def exercise(bot_key: str, bot_level: str) -> None:
            async with (
                httpx.AsyncClient(headers={"Authorization": f"Bearer {bot_key}"}) as http,
                streamable_http_client(f"{url}/mcp", http_client=http) as streams,
                ClientSession(streams[0], streams[1]) as session,
            ):
                await session.initialize()
                projects = _unwrap(await session.call_tool("list_projects", {}))
                assert [repo["alias"] for repo in projects["repos"]] == ["alpha"]
                status = _unwrap(await session.call_tool("factory_status", {}))
                assert status["projects"] == ["alpha"]
                ids = {
                    row["task_id"]
                    for section in ("attention", "running", "queued", "recent_failed")
                    for row in status[section]
                }
                assert "task-beta-secret" not in ids
                denied_calls: list[tuple[str, dict[str, Any]]] = [
                    ("factory_status", {"project": "beta"}),
                    ("list_tasks", {"project": "beta"}),
                    ("list_backlog", {"project": "beta"}),
                    ("get_task_detail", {"task_id": "task-beta-secret"}),
                    ("get_task_diff", {"task_id": "task-beta-secret"}),
                    ("create_backlog_item", {"project": "beta", "title": "No"}),
                    ("update_backlog_item", {"item_id": beta_item_id, "title": "No"}),
                    ("launch_item", {"item_id": beta_item_id}),
                    ("cancel_task", {"task_id": "task-beta-secret"}),
                    ("request_changes", {"task_id": "task-beta-secret", "message": "No"}),
                    ("retry_task", {"task_id": "task-beta-secret"}),
                    ("prepare_approval", {"task_id": "task-beta-secret"}),
                    ("prepare_decision", {"task_id": "task-beta-secret"}),
                ]
                for tool, arguments in denied_calls:
                    denied = await session.call_tool(tool, arguments)
                    assert denied.is_error, (bot_level, tool, denied.content[0].text)
                allowed = _unwrap(
                    await session.call_tool("list_tasks", {"project": "alpha"})
                )
                assert any(task["task_id"] == "task-pr" for task in allowed)

        asyncio.run(exercise(key, level))


def test_resource_reads_are_scoped_and_audited(direct_env: dict[str, Any]) -> None:
    url = direct_env["url"]

    async def read_status(key: str) -> Any:
        async with (
            httpx.AsyncClient(headers={"Authorization": f"Bearer {key}"}) as http,
            streamable_http_client(f"{url}/mcp", http_client=http) as streams,
            ClientSession(streams[0], streams[1]) as session,
        ):
            await session.initialize()
            try:
                return await session.read_resource(STATUS_RESOURCE_URI)
            except MCPError as exc:
                return exc

    for level in ("read", "propose", "launch"):
        made = _create_bot(url, f"UI-{level}", [{"repo_alias": "alpha", "level": level}])
        result = asyncio.run(read_status(made["key"]))
        assert isinstance(result, MCPError)
        bots = httpx.get(f"{url}/api/bots", headers=OWNER).json()["bots"]
        listed = next(b for b in bots if b["bot_id"] == made["bot"]["bot_id"])
        assert any(
            call["tool"] == "read_resource" and call["outcome"] == "refused"
            for call in listed["recent_calls"]
        )

    direct = _create_bot(
        url, "UI-Direct", [{"repo_alias": "alpha", "level": "direct"}]
    )
    rendered = asyncio.run(read_status(direct["key"]))
    assert "--muted-foreground" in rendered.contents[0].text
    bots = httpx.get(f"{url}/api/bots", headers=OWNER).json()["bots"]
    listed = next(b for b in bots if b["bot_id"] == direct["bot"]["bot_id"])
    assert any(
        call["tool"] == STATUS_RESOURCE_URI and call["outcome"] == "ok"
        for call in listed["recent_calls"]
    )


def test_reassigned_alias_hides_and_blocks_old_repo_backlog_items(
    direct_env: dict[str, Any], tmp_path: Path
) -> None:
    url = direct_env["url"]
    store: SqliteTaskStore = direct_env["store"]
    old_repo = tmp_path / "old-alpha-repo"
    old_repo.mkdir()

    store.create_backlog_item(
        "item-legacy-alpha",
        "alpha",
        str(old_repo),
        "Legacy item from old repo",
        summary="Belongs to previous directory before alias reassignment.",
    )

    made = _create_bot(url, "T3-Reassigned", [{"repo_alias": "alpha", "level": "direct"}])
    key = made["key"]

    async def exercise() -> None:
        async with (
            httpx.AsyncClient(headers={"Authorization": f"Bearer {key}"}) as http,
            streamable_http_client(f"{url}/mcp", http_client=http) as streams,
            ClientSession(streams[0], streams[1]) as session,
        ):
            await session.initialize()
            items = _unwrap(await session.call_tool("list_backlog", {"project": "alpha"}))
            assert all(item["item_id"] != "item-legacy-alpha" for item in items)

            upd = await session.call_tool(
                "update_backlog_item",
                {"item_id": "item-legacy-alpha", "title": "Tampered"},
            )
            assert upd.is_error

            launched = await session.call_tool(
                "launch_item", {"item_id": "item-legacy-alpha"}
            )
            assert launched.is_error

    asyncio.run(exercise())

