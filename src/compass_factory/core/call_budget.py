"""One durable admission per agent invocation, including ambiguous results."""

import re
from dataclasses import replace
from typing import Protocol

from compass_factory.core.models import BudgetConfig, RunRequest, RunResult, RunStatus
from compass_factory.ports.agent_runner import AgentRunnerPort

_LOST = re.compile(r'session not found|conversation "[^"]*" not found', re.I)


class BudgetStop(RuntimeError):
    """No runner was invoked. The operator can inspect the persistent balance."""


class CallLedger(Protocol):
    def has_call_limits(self, owner: str) -> bool: ...
    def reserve_call(self, owner: str, config: BudgetConfig) -> str: ...
    def finish_call(self, reservation_id: str, tokens: int | None) -> None: ...
    def call_balance(self, owner: str, config: BudgetConfig) -> dict: ...


def balance(store: CallLedger, owner: str, config: BudgetConfig) -> dict:
    if not config.max_order_calls or not config.max_month_calls:
        return {
            "order_remaining": 0,
            "month_remaining": 0,
            "uncertain": 0,
            "pool": "regular",
            "reason": "Worker sin límites configurados.",
            "resume": "Configura max_order_calls y max_month_calls globales y reintenta.",
        }
    return store.call_balance(owner, config)


def calls_left(store: CallLedger, owner: str, config: BudgetConfig) -> int | None:
    """Read-only estimate. None means unlimited. Only a reservation authorizes a call."""
    if not config.max_order_calls or not config.max_month_calls:
        limited = (
            config.require_call_limits
            or config.max_order_calls
            or config.max_month_calls
            or store.has_call_limits(owner)
        )
        return 0 if limited else None
    state = store.call_balance(owner, config)
    return min(state["order_remaining"], state["month_remaining"])


def _run(runner: AgentRunnerPort, request: RunRequest) -> RunResult:
    """A conversation that no longer exists did no work. The turn then starts a new one.

    Any other failure may have changed the project, even without an answer or known tokens.
    """
    result = runner.run(request)
    if (
        request.session_id
        and result.status == RunStatus.ERROR
        and not result.output.strip()
        and not result.input_tokens + result.output_tokens
        and _LOST.search(result.error or "")
    ):
        return runner.run(replace(request, session_id=None))
    return result


def run_budgeted(
    store: CallLedger,
    owner: str,
    config: BudgetConfig,
    runner: AgentRunnerPort,
    request: RunRequest,
) -> RunResult:
    if not config.max_order_calls or not config.max_month_calls:
        if (
            config.require_call_limits
            or config.max_order_calls
            or config.max_month_calls
            or store.has_call_limits(owner)
        ):
            raise BudgetStop("Sin saldo autónomo. " + balance(store, owner, config)["resume"])
        return _run(runner, request)
    reservation = store.reserve_call(owner, config)
    # A transport error or process crash leaves a charged, uncertain reservation.
    result = _run(runner, request)
    known = result.input_tokens + result.output_tokens
    store.finish_call(reservation, known if known > 0 else None)
    return result
