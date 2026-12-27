"""What the personal agents of a person (Muse, for example) may see and ask of kband.

Everything a bot does goes through ``BotDesk``. It never approves, merges, cancels, spends more
budget or changes what a bot may do: those methods do not exist here.
"""

from __future__ import annotations

import hashlib
import re
import secrets
import threading
import unicodedata
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any

from compass_factory.core.fsm import InvalidStateTransitionError
from compass_factory.core.models import (
    BacklogItemKind,
    BacklogItemRecord,
    BacklogItemStatus,
    FactoryConfig,
    TaskRecord,
    TaskRetryDiagnostics,
    TaskStatus,
)
from compass_factory.core.project_state import clip, hide_secrets
from compass_factory.core.verification import deserialize_verification_evidence

if TYPE_CHECKING:
    from compass_factory.core.backlog import BacklogService
    from compass_factory.ports.bot_store import BotStorePort

KEY_PREFIX = "kband_"
MAX_NAME = 40
MAX_TITLE = 200
MAX_REASON = 2_000
MAX_DETAILS = 8_000
MAX_LISTED = 50
CALLS_PER_MINUTE = 60
_BETWEEN_WORDS = re.compile(r"[^\w+#]+")  # C++ and C# are not the same.
_ACCENTS = re.compile("[\u0300-\u036f]")
# Not the address of a page nor a route of an API.
_SERVER_PATH = re.compile(
    r"(?:file://|(?<![\w/.]))/(?!api/)"
    r"(?:(?:[\w.@~+-]+/)+[\w.@~+-]*|(?:etc|home|mnt|opt|root|srv|tmp|usr|var)\b)"
)
# Letters and marks that Unicode calls printable but that nobody can see.
_UNSEEN = re.compile(
    "[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2800\u3164\ufe00-\ufe0f\uffa0"
    "\U000e0000-\U000e0fff]"
)
_CONTRACT_FENCE = re.compile(r"`{3,}[^\S\n]*contrato\b", re.IGNORECASE)
_NOT_LAUNCHABLE = (
    "This item cannot be launched now: it is a phase, it is finished, it already has a task or "
    "its owner is still talking about it. Check it with list_backlog."
)


class BotLevel(StrEnum):
    """From less to more. Each one includes the previous ones."""

    READ = "read"
    PROPOSE = "propose"
    LAUNCH = "launch"

    def allows(self, needed: BotLevel) -> bool:
        order = list(BotLevel)
        return order.index(self) >= order.index(needed)


class ProposalStatus(StrEnum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    DISCARDED = "discarded"


class BotRefusal(Exception):
    """Why a bot cannot do something, written for the bot to tell its person."""


class DailyLimitReached(Exception):
    """The store found the daily limit already used."""


@dataclass(frozen=True, slots=True)
class Grant:
    repo_alias: str
    level: BotLevel
    daily_proposals: int = 5
    daily_launches: int = 2


@dataclass(frozen=True, slots=True)
class Bot:
    bot_id: str
    name: str
    created_at: str
    last_used_at: str | None = None
    grants: tuple[Grant, ...] = ()

    def grant(self, repo_alias: str) -> Grant | None:
        return next((g for g in self.grants if g.repo_alias == repo_alias), None)


@dataclass(frozen=True, slots=True)
class Proposal:
    proposal_id: str
    bot_id: str
    bot_name: str
    repo_alias: str
    title: str
    reason: str
    details: str
    created_at: str
    status: ProposalStatus = ProposalStatus.PENDING
    item_id: str | None = None


@dataclass(frozen=True, slots=True)
class BotCall:
    at: str
    tool: str
    repo_alias: str | None
    outcome: str


def new_key() -> str:
    return KEY_PREFIX + secrets.token_urlsafe(32)


def key_hash(key: str) -> str:
    # The key is random and long: a slow hash would add nothing.
    return hashlib.sha256(key.encode()).hexdigest()


def title_key(title: str) -> str:
    """Two titles that differ only in accents, case or punctuation are the same."""
    plain = _ACCENTS.sub("", unicodedata.normalize("NFKD", title.casefold()))
    plain = unicodedata.normalize("NFC", plain)
    return _BETWEEN_WORDS.sub(" ", plain).strip() or plain.strip()


def as_seen(text: str) -> str:
    """What a bot wrote, without what its owner would not see when reading it.

    Nor may it carry the terms of an order: those are only for a person to write.
    """
    lines = (re.sub(r"\s", " ", line) for line in _UNSEEN.sub("", text).expandtabs(4).splitlines())
    seen = "\n".join("".join(c for c in line if c.isprintable()).rstrip() for line in lines)
    return _CONTRACT_FENCE.sub("```", re.sub(r"\n{3,}", "\n\n", seen)).strip()


def _outgoing(text: str, limit: int) -> str:
    return clip(_SERVER_PATH.sub("[path]", hide_secrets(text)), limit)


def day_start(now: datetime | None = None) -> str:
    now = (now or datetime.now(UTC)).astimezone(UTC)
    return now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()


@dataclass(slots=True)
class BotDesk:
    """The only way in for a bot, and where a person decides about bots."""

    store: BotStorePort
    tasks: Any  # The task store: only its reads are used.
    backlog: BacklogService
    repos: Callable[[], Mapping[str, Path]]
    config_for: Callable[[Path], FactoryConfig]
    diagnose: Callable[[TaskRecord], TaskRetryDiagnostics]
    _calls: dict[str, list[datetime]] = field(default_factory=dict)
    # Only this process settles proposals.
    _settling: threading.Lock = field(default_factory=threading.Lock)

    # ---- What a person does ------------------------------------------------------------------

    def create(self, name: str, grants: Sequence[Grant]) -> tuple[Bot, str]:
        """The bot and its key. The key cannot be read again."""
        key = new_key()
        return self.store.create_bot(self._name(name), key_hash(key), self._grants(grants)), key

    def update(self, bot_id: str, name: str | None, grants: Sequence[Grant] | None) -> Bot:
        bot = self.store.update_bot(
            bot_id,
            name=None if name is None else self._name(name),
            grants=None if grants is None else self._grants(grants),
        )
        if bot is None:
            raise LookupError("Ese bot ya no existe.")
        return bot

    def _name(self, name: str) -> str:
        cleaned = " ".join(name.split())
        if not 1 <= len(cleaned) <= MAX_NAME:
            raise ValueError(f"El nombre necesita entre 1 y {MAX_NAME} caracteres.")
        return cleaned

    def _grants(self, grants: Sequence[Grant]) -> list[Grant]:
        aliases = [g.repo_alias for g in grants]
        if len(set(aliases)) != len(aliases):
            raise ValueError("Hay un proyecto repetido.")
        if unknown := set(aliases) - set(self.repos()):
            raise ValueError(f"Proyecto desconocido: {', '.join(sorted(unknown))}.")
        return list(grants)

    def accept(self, proposal_id: str) -> BacklogItemRecord:
        """Turn a proposal into a backlog item. Repeating it returns the same one."""
        with self._settling:
            found = self._proposal(proposal_id)
            if found.status == ProposalStatus.DISCARDED:
                raise InvalidStateTransitionError("Esa propuesta ya se descartó.")
            item = self._item_of(found)
            if item is None:
                if found.status == ProposalStatus.ACCEPTED:
                    raise LookupError("La ficha de esa propuesta ya no existe.")
                item = self._create_item(found)
            # Last: if kband stops before this, accepting it again finds the item.
            self.store.settle_proposal(proposal_id, ProposalStatus.ACCEPTED, item.item_id)
            return item

    def discard(self, proposal_id: str) -> None:
        with self._settling:
            found = self._proposal(proposal_id)
            if found.status == ProposalStatus.DISCARDED:
                return
            if found.status == ProposalStatus.ACCEPTED or self._item_of(found) is not None:
                raise InvalidStateTransitionError("Esa propuesta ya se aceptó.")
            self.store.settle_proposal(proposal_id, ProposalStatus.DISCARDED)

    def _proposal(self, proposal_id: str) -> Proposal:
        found = self.store.get_proposal(proposal_id)
        if found is None:
            raise LookupError("Esa propuesta ya no existe.")
        return found

    def _item_of(self, proposal: Proposal) -> BacklogItemRecord | None:
        try:
            return self.backlog.get_item(f"bl-{proposal.proposal_id}")
        except LookupError:
            return None

    def _create_item(self, proposal: Proposal) -> BacklogItemRecord:
        path = self.repos().get(proposal.repo_alias)
        if path is None:
            raise LookupError(f"El proyecto {proposal.repo_alias} ya no está en kband.")
        origin = f"> Propuesta por el bot «{proposal.bot_name}» el {proposal.created_at[:10]}."
        return self.backlog.create_item(
            item_id=f"bl-{proposal.proposal_id}",
            repo_alias=proposal.repo_alias,
            repo_path=path.resolve(),
            title=proposal.title,
            summary=proposal.reason,
            details_md=f"{origin}\n\n{proposal.details}".strip(),
        )

    # ---- What a bot does ---------------------------------------------------------------------

    def call(
        self,
        bot_id: str,
        tool: str,
        repo_of: Callable[[Bot], str | None],
        action: Callable[[Bot], Any],
    ) -> Any:
        """Run one tool for a bot, with its permissions of right now, and write it down."""
        bot = self.store.get_bot(bot_id)
        if bot is None:
            raise BotRefusal("This key has been revoked.")
        named = None
        try:
            self._not_too_fast(bot_id)
            repo = repo_of(bot)
            named = repo if repo in self.repos() else None
            result = action(bot)
        except BotRefusal:
            self.store.note_call(bot_id, tool, named, "refused")
            raise
        except Exception:
            self.store.note_call(bot_id, tool, named, "error")
            raise
        self.store.note_call(bot_id, tool, named, "ok")
        return result

    def note_unusable(self, bot_id: str, tool: str) -> None:
        """A call that reached no tool: an unknown one, or with arguments that make no sense."""
        self.store.note_call(bot_id, tool, None, "refused")

    def _not_too_fast(self, bot_id: str) -> None:
        now = datetime.now(UTC)
        recent = [at for at in self._calls.get(bot_id, []) if now - at < timedelta(minutes=1)]
        if len(recent) >= CALLS_PER_MINUTE:
            raise BotRefusal("Too many calls. Wait a minute.")
        self._calls[bot_id] = [*recent, now]

    def _allowed(self, bot: Bot, repo: str, needed: BotLevel) -> Grant:
        grant = bot.grant(repo)
        if grant is None or repo not in self.repos():
            raise BotRefusal("Unknown project. Use list_projects to see yours.")
        if not grant.level.allows(needed):
            raise BotRefusal(
                f"Your level in '{repo}' is '{grant.level}' and this needs '{needed}'. "
                "Only the owner can change it, in kband."
            )
        return grant

    def projects(self, bot: Bot) -> list[dict[str, Any]]:
        since, known = day_start(), self.repos()
        listed = []
        for grant in bot.grants:
            if grant.repo_alias not in known:
                continue
            proposed, launched = self.store.used_since(bot.bot_id, grant.repo_alias, since)
            can_propose = grant.level.allows(BotLevel.PROPOSE)
            can_launch = grant.level.allows(BotLevel.LAUNCH)
            listed.append(
                {
                    "project": grant.repo_alias,
                    "level": grant.level.value,
                    "proposals_left_today": max(0, grant.daily_proposals - proposed)
                    if can_propose
                    else 0,
                    "launches_left_today": max(0, grant.daily_launches - launched)
                    if can_launch
                    else 0,
                }
            )
        return listed

    def _alias(self, repo_path: str, bot: Bot) -> str | None:
        """How the bot knows a project. The same folder may have several names."""
        path = Path(repo_path).resolve()
        names = [alias for alias, known in self.repos().items() if known.resolve() == path]
        return next((alias for alias in names if bot.grant(alias)), None)

    def list_tasks(self, bot: Bot, repo: str, limit: int) -> list[dict[str, Any]]:
        self._allowed(bot, repo, BotLevel.READ)
        path = self.repos()[repo].resolve()
        found = [t for t in self.tasks.list_tasks() if Path(t.repo_path).resolve() == path]
        found.sort(key=lambda t: t.updated_at, reverse=True)
        return [self._task_line(t, repo) for t in found[: _bounded(limit)]]

    def _task_line(self, task: TaskRecord, repo: str) -> dict[str, Any]:
        return {
            "task_id": task.task_id,
            "project": repo,
            "title": _outgoing(task.title, MAX_TITLE),
            "status": task.status.value,
            "stage": task.current_stage,
            "updated_at": task.updated_at,
        }

    def get_task(self, bot: Bot, task_id: str) -> dict[str, Any]:
        task = self.tasks.get_task(task_id)
        repo = self._alias(task.repo_path, bot) if task else None
        if task is None or repo is None:
            raise BotRefusal("There is no such task.")
        view = self._task_line(task, repo) | {"pull_request": task.pr_url}
        if task.status == TaskStatus.AWAITING_APPROVAL:
            # Neither the question nor the error goes out: an agent wrote them and may quote code.
            view["waiting_for"] = (
                "The owner must answer a question. It is in kband."
                if task.pending_decision_json
                else f"The owner must approve stage '{task.current_stage}', in kband."
            )
        if task.status == TaskStatus.FAILED:
            view["problem"] = self._problem(task)
        evidence = _evidence(task)
        if evidence is not None:
            view["checks"] = {
                "passed": sum(1 for check in evidence.checks if check.passed),
                "total": len(evidence.checks),
                "risk": evidence.risk_level.value if evidence.risk_level else None,
                "outdated": evidence.evidence_stale,
            }
        return view

    def _problem(self, task: TaskRecord) -> dict[str, Any]:
        try:
            found = self.diagnose(task)
        except Exception:
            return {"cause": "unknown", "can_retry": None}
        return {"cause": found.failure_cause.value, "can_retry": found.can_retry}

    def list_backlog(self, bot: Bot, repo: str, limit: int) -> list[dict[str, Any]]:
        self._allowed(bot, repo, BotLevel.READ)
        items = self.backlog.list_items(repo_alias=repo)
        wanted = (BacklogItemStatus.OPEN, BacklogItemStatus.IN_DISCOVERY, BacklogItemStatus.QUEUED)
        found = [i for i in items if i.status in wanted]
        return [_item_line(item) for item in found[: _bounded(limit)]]

    def propose(self, bot: Bot, repo: str, title: str, reason: str, details: str) -> dict[str, Any]:
        grant = self._allowed(bot, repo, BotLevel.PROPOSE)
        title, reason, details = " ".join(as_seen(title).split()), as_seen(reason), as_seen(details)
        for name, text, most in (
            ("title", title, MAX_TITLE),
            ("reason", reason, MAX_REASON),
            ("details", details, MAX_DETAILS),
        ):
            if not text and name != "details":
                raise BotRefusal(f"'{name}' must not be empty.")
            if len(text) > most:
                raise BotRefusal(f"'{name}' has more than {most} characters.")
        proposal = Proposal(
            proposal_id=uuid.uuid4().hex[:12],
            bot_id=bot.bot_id,
            bot_name=bot.name,
            repo_alias=repo,
            title=title,
            reason=reason,
            details=details,
            created_at=datetime.now(UTC).isoformat(),
        )
        try:
            taken = self.store.add_proposal(
                proposal, limit=grant.daily_proposals, since=day_start()
            )
        except DailyLimitReached:
            raise BotRefusal(
                f"You have used today's {grant.daily_proposals} proposals in '{repo}'. "
                "They renew at 00:00 UTC."
            ) from None
        if taken is not None:
            kind, found_id = taken
            if kind == "backlog":
                return {"created": False, "status": "already_in_backlog", "item_id": found_id}
            earlier = self.store.get_proposal(found_id)
            state = earlier.status.value if earlier else ProposalStatus.PENDING.value
            return {
                "created": False,
                "status": f"already_proposed_{state}",
                "item_id": earlier.item_id if earlier else None,
            }
        if grant.level.allows(BotLevel.LAUNCH):
            return self._added(proposal)
        self.backlog.announce_proposal(repo, self.repos()[repo].resolve(), proposal.proposal_id)
        return {"created": True, "status": "waiting_for_owner", "item_id": None}

    def _added(self, proposal: Proposal) -> dict[str, Any]:
        try:
            item = self.accept(proposal.proposal_id)
        except Exception:
            # So that the bot can repeat it. Its owner was never asked about this one.
            self.store.drop_proposal(proposal.proposal_id)
            raise
        return {"created": True, "status": "in_backlog", "item_id": item.item_id}

    def launch(self, bot: Bot, item_id: str) -> dict[str, Any]:
        try:
            item = self.backlog.get_item(item_id)
        except LookupError:
            item = None
        if item is None or bot.grant(item.repo_alias) is None:
            raise BotRefusal("There is no such backlog item.")
        grant = self._allowed(bot, item.repo_alias, BotLevel.LAUNCH)
        if not _launchable(item):
            raise BotRefusal(_NOT_LAUNCHABLE)
        try:
            reserved = self.store.reserve_launch(
                bot.bot_id,
                item.repo_alias,
                item.item_id,
                limit=grant.daily_launches,
                since=day_start(),
            )
        except DailyLimitReached:
            raise BotRefusal(
                f"You have used today's {grant.daily_launches} launches in "
                f"'{item.repo_alias}'. They renew at 00:00 UTC."
            ) from None
        try:
            # No agreement: nobody confirmed this order, so it can never merge by itself.
            _, task = self.backlog.launch_item(
                item.item_id, config=self.config_for(Path(item.repo_path))
            )
        except (InvalidStateTransitionError, ValueError):
            self.store.release_launch(reserved)
            raise BotRefusal(_NOT_LAUNCHABLE) from None
        except Exception:
            self.store.release_launch(reserved)
            raise
        return {
            "task_id": task.task_id,
            "status": task.status.value,
            "note": "The owner reviews and approves the result in kband.",
        }

    def repo_of_item(self, item_id: str) -> str | None:
        try:
            return self.backlog.get_item(item_id).repo_alias
        except LookupError:
            return None

    def repo_of_task(self, bot: Bot, task_id: str) -> str | None:
        task = self.tasks.get_task(task_id)
        return self._alias(task.repo_path, bot) if task else None


def _bounded(limit: int) -> int:
    return max(1, min(limit, MAX_LISTED))


def _evidence(task: TaskRecord) -> Any:
    try:
        return deserialize_verification_evidence(task.verification_evidence_json)
    except ValueError:
        return None


def _item_line(item: BacklogItemRecord) -> dict[str, Any]:
    return {
        "item_id": item.item_id,
        "project": item.repo_alias,
        "kind": item.kind.value,
        "title": _outgoing(item.title, MAX_TITLE),
        "summary": _outgoing(item.summary, 400),
        "priority": item.priority.value,
        "status": item.status.value,
        "launchable": _launchable(item),
    }


def _launchable(item: BacklogItemRecord) -> bool:
    """One in Discovery is still being talked about: only its owner knows when it is ready."""
    return item.kind == BacklogItemKind.FEATURE and item.status == BacklogItemStatus.OPEN
