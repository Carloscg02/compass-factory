"""Messages to an agent that costs money, charged to the monthly calls before it is asked.

Only when ``budget.chat_calls`` sets a limit: then the chat of each month is one more order of the
call budget. Without it nothing is counted, because each message is written by a person and their
subscription has a limit of its own. kband reserves because the chat service cannot see its
database: it only gets the number of the reservation, and without one it does not ask.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException

from compass_factory.core.call_budget import BudgetStop
from compass_factory.core.models import BudgetConfig

log = logging.getLogger(__name__)

Service = Callable[..., Any]


class ChatBudget:
    def __init__(self, store: Any, config: BudgetConfig) -> None:
        self._store = store
        self._limit = config.chat_calls
        self._config = replace(config, max_order_calls=config.chat_calls, experiment=False)

    def balance(self, service: Service) -> dict[str, Any]:
        """What is left this month, or None without a limit, and why nothing can be sent."""
        self._settle(service)
        return self._balance(datetime.now(UTC))

    def pay(self, service: Service, agent: str, ask: Callable[[dict[str, str]], Any]) -> Any:
        """Do ``ask`` with what has to go in the message, and keep a charge only if it was used."""
        agents = service("GET", "meta")["agents"]
        if not any(known["name"] == agent and known.get("billed") for known in agents):
            return ask({})
        if not self._limit:
            return ask({"charge": uuid.uuid4().hex})
        self._settle(service)
        now = datetime.now(UTC)
        reason = self._balance(now)["reason"]
        if reason:
            return _only_if_it_arrived(ask, reason)
        try:
            charge = self._store.reserve_call(_account(now), self._config, now=now)
        except BudgetStop as exc:  # Another one took the last call.
            return _only_if_it_arrived(ask, str(exc))
        try:
            answer = ask({"charge": charge})
        except HTTPException as exc:
            if exc.status_code < 500:
                self._store.cancel_call(charge)  # Refused: the agent was not asked.
            raise
        if answer.get("charge") != charge:
            self._store.cancel_call(charge)  # It had arrived before, with its own.
        return answer

    def _balance(self, now: datetime) -> dict[str, Any]:
        left: dict[str, Any] = {"remaining": None, "reason": None}
        if not self._limit:
            return left
        found = self._store.call_balance(_account(now), self._config, now=now)
        left["remaining"] = min(found["order_remaining"], found["month_remaining"])
        if not found["order_remaining"]:
            # As in the orders, the limit is fixed by the first call: raising it takes a decision.
            left["reason"] = (
                "El chat ya ha usado las llamadas de este mes para tus agentes."
                " Se amplían en el servidor con factory budget-grant."
            )
        elif found["reason"]:
            left["reason"] = "kband ya ha usado las llamadas de este mes, contando la fábrica."
        return left

    def _settle(self, service: Service) -> None:
        """Write down what each answer used. It changes nothing in what is left."""
        now = datetime.now(UTC)
        # The last answers of a month end, or are asked about, in the next one.
        before = now.replace(day=1) - timedelta(days=1)
        try:
            waiting = [
                charge for day in (now, before) for charge in self._store.open_calls(_account(day))
            ][:100]
            if waiting:
                for charge, tokens in service("POST", "spent", {"charges": waiting}).items():
                    self._store.finish_call(charge, tokens)
        except Exception:
            log.exception("the tokens of the chat could not be written down")


def _only_if_it_arrived(ask: Callable[[dict[str, str]], Any], reason: str) -> Any:
    """Without a charge the service only answers for a message it already had."""
    try:
        return ask({})
    except HTTPException as exc:
        if exc.status_code == 402:
            raise HTTPException(409, reason) from exc
        raise


def _account(now: datetime) -> str:
    return f"chat-{now:%Y-%m}"
