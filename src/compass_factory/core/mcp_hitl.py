"""Pure, reversible Human-in-the-Loop (HITL) ticket gate for operator MCP actions.

``HYBRID`` is the default mode: only ``merge=True`` or ``risk_level="high_risk"``
require an out-of-band confirmation code delivered through the operator sink.
Lower-risk approvals return the code inline. When an out-of-band code is
mandatory but no sink is configured (or the sink fails), ``prepare`` fails
closed and leaves no usable ticket behind.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

_CODE_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
_CODE_LEN = 4
_MAX_ATTEMPTS = 3
DEFAULT_TTL_SEC = 300


class HitlMode(StrEnum):
    OUT_OF_BAND = "out_of_band"
    INLINE = "inline"
    HYBRID = "hybrid"


class HitlError(ValueError):
    """Raised when a HITL confirmation ticket cannot be issued or verified."""


@dataclass(slots=True)
class HitlTicket:
    ticket_id: str
    bot_id: str
    action: str  # "approve" | "decide"
    task_id: str
    stage: str
    expected_revision: str | None
    expected_pr_url: str | None
    merge: bool
    risk_level: str | None
    options_count: int
    summary: str
    code_hash: str
    expires_at: float
    out_of_band_required: bool
    decision_fingerprint: str | None = None
    attempts: int = 0
    consumed: bool = False


def _hash_code(code: str) -> str:
    return hashlib.sha256(code.strip().upper().encode("utf-8")).hexdigest()


def _generate_code() -> str:
    suffix = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(_CODE_LEN))
    return f"KB-{suffix}"


def _format_expiry(expires_at: float, now: float) -> int:
    return max(0, int(round(expires_at - now)))


class HitlGate:
    """Thread-safe in-memory store for single-use HITL confirmation tickets."""

    def __init__(
        self,
        *,
        mode: HitlMode = HitlMode.HYBRID,
        ttl_sec: int = DEFAULT_TTL_SEC,
        on_code: Callable[[HitlTicket, str], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if ttl_sec < 1:
            raise ValueError("ttl_sec must be >= 1.")
        self._mode = mode
        self._ttl_sec = ttl_sec
        self._on_code = on_code
        self._clock = clock
        self._lock = threading.Lock()
        self._tickets: dict[str, HitlTicket] = {}

    @property
    def mode(self) -> HitlMode:
        return self._mode

    @property
    def ttl_sec(self) -> int:
        return self._ttl_sec

    def _prune_locked(self, now: float) -> None:
        expired = [tid for tid, ticket in self._tickets.items() if ticket.expires_at <= now]
        for tid in expired:
            del self._tickets[tid]

    def requires_out_of_band(self, *, merge: bool, risk_level: str | None) -> bool:
        """Return whether an action requires an out-of-band operator confirmation code."""
        if self._mode == HitlMode.OUT_OF_BAND:
            return True
        if self._mode == HitlMode.INLINE:
            return False
        return bool(merge or (risk_level or "").strip().lower() == "high_risk")

    def prepare(
        self,
        *,
        action: str,
        bot_id: str,
        task_id: str,
        stage: str,
        summary: str,
        expected_revision: str | None = None,
        expected_pr_url: str | None = None,
        merge: bool = False,
        risk_level: str | None = None,
        options_count: int = 0,
        decision_fingerprint: str | None = None,
    ) -> tuple[HitlTicket, str | None]:
        """Issue a fresh confirmation ticket and dispatch its code to the operator sink.

        Returns ``(ticket, inline_code)``, where ``inline_code`` is ``None`` when
        the current mode requires out-of-band confirmation so the LLM never sees it.
        """
        if action not in {"approve", "decide"}:
            raise ValueError(f"Unsupported HITL action: {action!r}.")
        if not isinstance(bot_id, str) or not bot_id.strip():
            raise HitlError("A HITL ticket must be bound to an authenticated bot.")

        now = self._clock()
        code = _generate_code()
        oob = self.requires_out_of_band(merge=merge, risk_level=risk_level)
        ticket = HitlTicket(
            ticket_id=f"ht-{secrets.token_hex(6)}",
            bot_id=bot_id.strip(),
            action=action,
            task_id=task_id,
            stage=stage,
            expected_revision=expected_revision,
            expected_pr_url=expected_pr_url,
            merge=merge,
            risk_level=risk_level,
            options_count=options_count,
            summary=summary,
            code_hash=_hash_code(code),
            expires_at=now + self._ttl_sec,
            out_of_band_required=oob,
            decision_fingerprint=decision_fingerprint,
        )

        if oob and self._on_code is None:
            raise HitlError(
                "Out-of-band confirmation is required but no operator channel is configured."
            )
        if self._on_code is not None:
            try:
                self._on_code(ticket, code)
            except Exception as exc:
                if oob:
                    # Fail closed: the ticket is never stored or usable.
                    raise HitlError(
                        "Could not deliver the out-of-band confirmation code."
                    ) from exc

        with self._lock:
            self._prune_locked(now)
            self._tickets[ticket.ticket_id] = ticket
        inline_code = None if oob else code
        return ticket, inline_code

    def expires_in_sec(self, ticket: HitlTicket) -> int:
        return _format_expiry(ticket.expires_at, self._clock())

    def verify(
        self,
        ticket_id: str,
        code: str,
        *,
        expected_action: str,
        bot_id: str,
        option: int | None = None,
    ) -> HitlTicket:
        """Validate and consume a ticket once. Burns the ticket after 3 bad codes."""
        cleaned_id = ticket_id.strip()
        cleaned_code = code.strip().upper()
        if not cleaned_id:
            raise HitlError("Missing ticket_id.")
        if not cleaned_code:
            raise HitlError("Missing confirmation code.")

        now = self._clock()
        with self._lock:
            self._prune_locked(now)
            ticket = self._tickets.get(cleaned_id)
            if ticket is None:
                raise HitlError("Ticket not found or expired. Run prepare_* again.")
            if ticket.consumed:
                raise HitlError("Ticket was already used. Run prepare_* again.")
            if ticket.attempts >= _MAX_ATTEMPTS:
                raise HitlError("Ticket locked after too many invalid attempts. Prepare a new one.")
            if ticket.action != expected_action:
                raise HitlError(
                    f"Ticket action mismatch: expected '{expected_action}', got '{ticket.action}'."
                )
            if ticket.bot_id != bot_id:
                raise HitlError("Ticket does not belong to this bot.")

            provided_hash = _hash_code(cleaned_code)
            if not hmac.compare_digest(provided_hash, ticket.code_hash):
                ticket.attempts += 1
                remaining = _MAX_ATTEMPTS - ticket.attempts
                if remaining <= 0:
                    raise HitlError(
                        "Invalid confirmation code. Ticket is now locked; run prepare_* again."
                    )
                raise HitlError(f"Invalid confirmation code ({remaining} attempts remaining).")

            if expected_action == "decide":
                if option is None or option < 1 or option > ticket.options_count:
                    raise HitlError(
                        f"Decision option must be between 1 and {ticket.options_count}."
                    )

            ticket.consumed = True
            return ticket
