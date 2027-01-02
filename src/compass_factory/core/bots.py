"""What the personal agents of a person (Muse, for example) may see and ask of kband.

Everything a bot does goes through ``BotDesk``. It never approves, merges, cancels, spends more
budget or changes what a bot may do: those methods do not exist here.
"""

from __future__ import annotations

import hashlib
import json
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
from compass_factory.core.mcp_hitl import HitlError, HitlGate
from compass_factory.core.models import (
    BacklogItemKind,
    BacklogItemRecord,
    BacklogItemStatus,
    BacklogPriority,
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
    DIRECT = "direct"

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

    def has_direct(self) -> bool:
        return any(g.level == BotLevel.DIRECT for g in self.grants)


@dataclass(frozen=True, slots=True)
class OperatorCallbacks:
    """Concrete operations injected from the adapter layer into ``BotDesk``.

    Arguments and return values stay plain data so ``core`` never imports adapters.
    Task operations return the full serialized task-detail payload.
    """

    meta: Callable[[], dict[str, Any]] | None = None
    task_detail: Callable[[str], dict[str, Any]] | None = None
    task_diff: Callable[[str], dict[str, Any]] | None = None
    approve_task: Callable[..., dict[str, Any]] | None = None
    decide_task: Callable[..., dict[str, Any]] | None = None
    feedback_task: Callable[..., dict[str, Any]] | None = None
    cancel_task: Callable[..., dict[str, Any]] | None = None
    retry_task: Callable[..., dict[str, Any]] | None = None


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
    operator: OperatorCallbacks | None = None
    hitl: HitlGate = field(default_factory=HitlGate)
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

    # ---- What an operator key ("direct") does ------------------------------------------------

    def _direct_projects(self, bot: Bot) -> list[str]:
        known = self.repos()
        return [
            g.repo_alias
            for g in bot.grants
            if g.level == BotLevel.DIRECT and g.repo_alias in known
        ]

    def _direct_grant(self, bot: Bot, repo: str) -> Grant:
        grant = bot.grant(repo)
        if grant is None or repo not in self.repos():
            raise BotRefusal("Unknown project. Use list_projects to see yours.")
        if grant.level != BotLevel.DIRECT:
            raise BotRefusal(
                f"Your level in '{repo}' is '{grant.level}' and this operation needs 'direct'. "
                "Only the owner can change it, in kband."
            )
        return grant

    def _direct_alias_for_path(self, repo_path: str, bot: Bot) -> str | None:
        try:
            path = Path(repo_path).resolve()
        except OSError:
            return None
        known = self.repos()
        for alias, known_path in known.items():
            grant = bot.grant(alias)
            if grant is None or grant.level != BotLevel.DIRECT:
                continue
            if known_path.resolve() == path:
                return alias
        return None

    def _require_direct_task(self, bot: Bot, task_id: str) -> tuple[TaskRecord, str]:
        task = self.tasks.get_task(task_id)
        if task is None:
            raise BotRefusal("There is no such task.")
        alias = self._direct_alias_for_path(task.repo_path, bot)
        if alias is None:
            raise BotRefusal("There is no such task.")
        return task, alias

    def _require_direct_item(self, bot: Bot, item_id: str) -> BacklogItemRecord:
        try:
            item = self.backlog.get_item(item_id)
        except LookupError:
            raise BotRefusal("There is no such backlog item.") from None
        grant = bot.grant(item.repo_alias)
        known_path = self.repos().get(item.repo_alias)
        if grant is None or grant.level != BotLevel.DIRECT or known_path is None:
            raise BotRefusal("There is no such backlog item.")
        try:
            if Path(item.repo_path).resolve() != known_path.resolve():
                raise BotRefusal("There is no such backlog item.")
        except OSError:
            raise BotRefusal("There is no such backlog item.") from None
        return item

    def _require_direct_proposal(self, bot: Bot, proposal_id: str) -> Proposal:
        found = self.store.get_proposal(proposal_id)
        if found is None:
            raise BotRefusal("There is no such proposal.")
        grant = bot.grant(found.repo_alias)
        if grant is None or grant.level != BotLevel.DIRECT or found.repo_alias not in self.repos():
            raise BotRefusal("There is no such proposal.")
        return found

    def _task_detail(self, task_id: str) -> dict[str, Any]:
        if self.operator is not None and self.operator.task_detail is not None:
            try:
                return self.operator.task_detail(task_id)
            except LookupError:
                raise BotRefusal("There is no such task.") from None
        task = self.tasks.get_task(task_id)
        if task is None:
            raise BotRefusal("There is no such task.")
        return {
            "task": {
                "task_id": task.task_id,
                "title": task.title,
                "status": task.status.value,
                "current_stage": task.current_stage,
                "repo_path": task.repo_path,
                "pr_url": task.pr_url,
                "updated_at": task.updated_at,
                "total_cost_usd": task.total_cost_usd,
                "error": task.error,
                "pending_decision": _parse_pending_decision(task.pending_decision_json),
            },
            "pending_decision": _parse_pending_decision(task.pending_decision_json),
            "approval_summary": None,
            "merge_governance": None,
            "verification_evidence": None,
        }

    def _compact_task(self, task: TaskRecord) -> dict[str, Any]:
        return {
            "task_id": task.task_id,
            "title": _outgoing(task.title, MAX_TITLE),
            "status": task.status.value,
            "stage": task.current_stage,
            "repo_path": task.repo_path,
            "pr_url": task.pr_url,
            "updated_at": task.updated_at,
            "cost_usd": task.total_cost_usd,
            "has_pending_decision": bool(task.pending_decision_json),
            "error": task.error or None,
        }

    def _operator_item(self, item: BacklogItemRecord) -> dict[str, Any]:
        linked = self.backlog.get_linked_task_status(item.task_id)
        return {
            "item_id": item.item_id,
            "project": item.repo_alias,
            "kind": item.kind.value,
            "priority": item.priority.value,
            "status": item.status.value,
            "title": item.title,
            "summary": item.summary,
            "task_id": item.task_id,
            "task_status": linked.value if linked is not None else None,
        }

    def factory_status(self, bot: Bot, project: str | None = None) -> dict[str, Any]:
        selected = [project] if project is not None else self._direct_projects(bot)
        if project is not None:
            self._direct_grant(bot, project)
        selected_set = set(selected)
        tasks: list[tuple[dict[str, Any], str]] = []
        for task in self.tasks.list_tasks():
            alias = self._direct_alias_for_path(task.repo_path, bot)
            if alias is None or alias not in selected_set:
                continue
            tasks.append((self._compact_task(task), alias))
        tasks.sort(key=lambda row: row[0].get("updated_at") or "", reverse=True)
        compact = [row[0] for row in tasks]
        proposals = [
            p
            for p in self.store.list_proposals(ProposalStatus.PENDING)
            if p.repo_alias in selected_set
        ]
        return {
            "projects": selected,
            "pending_proposals_count": len(proposals),
            "attention": [t for t in compact if t["status"] == TaskStatus.AWAITING_APPROVAL.value],
            "running": [t for t in compact if t["status"] == TaskStatus.RUNNING.value],
            "queued": [t for t in compact if t["status"] == TaskStatus.QUEUED.value],
            "recent_failed": [t for t in compact if t["status"] == TaskStatus.FAILED.value][:5],
        }

    def operator_factory_status(self, bot: Bot, project: str | None = None) -> dict[str, Any]:
        return self.factory_status(bot, project)

    def status_for_bot(self, bot_id: str, project: str | None = None) -> dict[str, Any]:
        bot = self.store.get_bot(bot_id)
        if bot is None or not bot.has_direct():
            raise BotRefusal("This key has been revoked.")
        return self.factory_status(bot, project)

    def operator_projects(self, bot: Bot) -> dict[str, Any]:
        direct = self._direct_projects(bot)
        direct_set = set(direct)
        meta: dict[str, Any] = {}
        if self.operator is not None and self.operator.meta is not None:
            meta = self.operator.meta()
        raw_repos = meta.get("repos")
        repos: list[dict[str, Any]] = []
        seen: set[str] = set()
        if isinstance(raw_repos, list):
            for entry in raw_repos:
                if not isinstance(entry, dict):
                    continue
                alias = entry.get("alias")
                if isinstance(alias, str) and alias in direct_set:
                    repos.append(entry)
                    seen.add(alias)
        known = self.repos()
        for alias in direct:
            if alias not in seen:
                repos.append({"alias": alias, "path": str(known[alias])})
        return {
            "repos": repos,
            "presets": meta.get("presets", {}),
            "effective_settings": meta.get("effective_settings", {}),
        }

    def operator_list_backlog(
        self,
        bot: Bot,
        project: str | None = None,
        status: str | None = None,
        limit: int = 30,
    ) -> list[dict[str, Any]]:
        selected = [project] if project is not None else self._direct_projects(bot)
        if project is not None:
            self._direct_grant(bot, project)
        parsed_status: BacklogItemStatus | None = None
        if status is not None and str(status).strip():
            try:
                parsed_status = BacklogItemStatus(str(status).strip().upper())
            except ValueError:
                raise BotRefusal(f"Unknown backlog status: {status}") from None
        bound = max(1, min(int(limit), 100))
        known = self.repos()
        found: list[BacklogItemRecord] = []
        for alias in selected:
            expected_path = known.get(alias)
            if expected_path is None:
                continue
            resolved_expected = expected_path.resolve()
            for item in self.backlog.list_items(
                repo_alias=alias,
                status=parsed_status,
                include_archived=parsed_status == BacklogItemStatus.ARCHIVED,
            ):
                try:
                    if Path(item.repo_path).resolve() == resolved_expected:
                        found.append(item)
                except OSError:
                    continue
        return [self._operator_item(item) for item in found[:bound]]

    def operator_list_proposals(self, bot: Bot) -> list[dict[str, Any]]:
        direct = set(self._direct_projects(bot))
        return [
            {
                "proposal_id": p.proposal_id,
                "bot_id": p.bot_id,
                "bot_name": p.bot_name,
                "repo_alias": p.repo_alias,
                "title": p.title,
                "reason": p.reason,
                "details": p.details,
                "created_at": p.created_at,
                "status": p.status.value,
                "item_id": p.item_id,
            }
            for p in self.store.list_proposals(ProposalStatus.PENDING)
            if p.repo_alias in direct
        ]

    def operator_list_tasks(
        self,
        bot: Bot,
        project: str | None = None,
        status: str | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        selected = [project] if project is not None else self._direct_projects(bot)
        if project is not None:
            self._direct_grant(bot, project)
        selected_set = set(selected)
        parsed_status: TaskStatus | None = None
        if status is not None and str(status).strip():
            try:
                parsed_status = TaskStatus(str(status).strip().upper())
            except ValueError:
                raise BotRefusal(f"Unknown task status: {status}") from None
        found: list[TaskRecord] = []
        for task in self.tasks.list_tasks():
            alias = self._direct_alias_for_path(task.repo_path, bot)
            if alias is None or alias not in selected_set:
                continue
            if parsed_status is not None and task.status != parsed_status:
                continue
            found.append(task)
        found.sort(key=lambda t: t.updated_at, reverse=True)
        bound = max(1, min(int(limit), 100))
        return [self._compact_task(task) for task in found[:bound]]

    def operator_task_detail(self, bot: Bot, task_id: str) -> dict[str, Any]:
        self._require_direct_task(bot, task_id)
        detail = self._task_detail(task_id)
        return _digest_task_detail(detail)

    def operator_task_diff(
        self, bot: Bot, task_id: str, max_chars: int = 12000
    ) -> dict[str, Any]:
        self._require_direct_task(bot, task_id)
        bound = max(500, min(int(max_chars), 60000))
        if self.operator is None or self.operator.task_diff is None:
            raise BotRefusal(f"No diff available for task '{task_id}'.")
        try:
            payload = self.operator.task_diff(task_id)
        except (LookupError, FileNotFoundError):
            raise BotRefusal(f"No diff available for task '{task_id}'.") from None
        diff_text = str(payload.get("diff") or "")
        truncated = len(diff_text) > bound
        return {
            "task_id": task_id,
            "source": payload.get("source"),
            "diff": diff_text[:bound] if truncated else diff_text,
            "truncated": truncated,
            "total_chars": len(diff_text),
        }

    def operator_create_backlog_item(
        self,
        bot: Bot,
        project: str,
        title: str,
        summary: str = "",
        details_md: str = "",
        priority: str = "P2",
    ) -> dict[str, Any]:
        self._direct_grant(bot, project)
        parsed_priority = _parse_priority(priority)
        try:
            item = self.backlog.create_item(
                repo_alias=project,
                repo_path=self.repos()[project].resolve(),
                title=title,
                summary=summary,
                details_md=details_md,
                priority=parsed_priority,
            )
        except ValueError as exc:
            raise BotRefusal(str(exc)) from None
        return self._operator_item(item)

    def operator_update_backlog_item(
        self,
        bot: Bot,
        item_id: str,
        *,
        title: str | None = None,
        summary: str | None = None,
        details_md: str | None = None,
        priority: str | None = None,
        status: str | None = None,
    ) -> dict[str, Any]:
        item = self._require_direct_item(bot, item_id)
        changes: dict[str, Any] = {}
        if title is not None:
            changes["title"] = title
        if summary is not None:
            changes["summary"] = summary
        if details_md is not None:
            changes["details_md"] = details_md
        if priority is not None:
            changes["priority"] = _parse_priority(priority)
        if status is not None:
            try:
                changes["status"] = BacklogItemStatus(str(status).strip().upper())
            except ValueError:
                raise BotRefusal(f"Unknown backlog status: {status}") from None
        try:
            updated = self.backlog.update_item(item.item_id, **changes)
        except ValueError as exc:
            raise BotRefusal(str(exc)) from None
        return self._operator_item(updated)

    def operator_settle_proposal(self, bot: Bot, proposal_id: str, action: str) -> dict[str, Any]:
        self._require_direct_proposal(bot, proposal_id)
        cleaned = str(action).strip().lower()
        if cleaned == "accept":
            try:
                item = self.accept(proposal_id)
            except (LookupError, InvalidStateTransitionError) as exc:
                raise BotRefusal(str(exc)) from None
            return {"action": "accept", "item": self._operator_item(item)}
        if cleaned == "discard":
            try:
                self.discard(proposal_id)
            except (LookupError, InvalidStateTransitionError) as exc:
                raise BotRefusal(str(exc)) from None
            return {"action": "discard", "discarded": True, "proposal_id": proposal_id}
        raise BotRefusal("Action must be 'accept' or 'discard'.")

    def operator_launch_item(
        self,
        bot: Bot,
        item_id: str,
        workflow_name: str | None = None,
        model_preset: str | None = None,
        pause_after_spec: bool = False,
    ) -> dict[str, Any]:
        item = self._require_direct_item(bot, item_id)
        if not _launchable(item):
            raise BotRefusal(_NOT_LAUNCHABLE)
        try:
            updated_item, task = self.backlog.launch_item(
                item.item_id,
                config=self.config_for(Path(item.repo_path)),
                workflow_name=workflow_name,
                model_preset=model_preset,
                pause_after_spec=pause_after_spec,
            )
        except (InvalidStateTransitionError, ValueError):
            raise BotRefusal(_NOT_LAUNCHABLE) from None
        return {"item": self._operator_item(updated_item), "task": self._compact_task(task)}

    def operator_cancel_task(
        self, bot: Bot, task_id: str, reason: str = ""
    ) -> dict[str, Any]:
        self._require_direct_task(bot, task_id)
        if self.operator is None or self.operator.cancel_task is None:
            raise BotRefusal("Operator action unavailable.")
        detail = self.operator.cancel_task(task_id, reason or None)
        return _digest_task_detail(detail)

    def operator_request_changes(
        self,
        bot: Bot,
        task_id: str,
        message: str,
        target_stage: str | None = None,
    ) -> dict[str, Any]:
        self._require_direct_task(bot, task_id)
        if self.operator is None or self.operator.feedback_task is None:
            raise BotRefusal("Operator action unavailable.")
        detail = self.operator.feedback_task(task_id, message, target_stage)
        return _digest_task_detail(detail)

    def operator_retry_task(
        self,
        bot: Bot,
        task_id: str,
        target_stage: str | None = None,
        note: str | None = None,
        worktree_recovery: str | None = None,
    ) -> dict[str, Any]:
        self._require_direct_task(bot, task_id)
        if self.operator is None or self.operator.retry_task is None:
            raise BotRefusal("Operator action unavailable.")
        detail = self.operator.retry_task(task_id, target_stage, note, worktree_recovery)
        return _digest_task_detail(detail)

    def operator_prepare_approval(
        self, bot: Bot, task_id: str, merge: bool = False
    ) -> dict[str, Any]:
        self._require_direct_task(bot, task_id)
        detail = self._task_detail(task_id)
        task = detail.get("task") or {}
        status = task.get("status")
        if status != TaskStatus.AWAITING_APPROVAL.value:
            raise ValueError(f"Task '{task_id}' cannot be approved from status '{status}'.")
        pending = detail.get("pending_decision")
        if isinstance(pending, dict) and pending.get("options"):
            raise ValueError(
                f"Task '{task_id}' has a pending ADR decision. "
                "Use prepare_decision / confirm_decision instead."
            )
        stage = str(task.get("current_stage") or task.get("stage") or "")
        expected_rev = _extract_expected_revision(detail)
        expected_pr = task.get("pr_url") if isinstance(task.get("pr_url"), str) else None
        risk = _extract_risk_level(detail)
        title = str(task.get("title") or task_id)
        summary = f"Approve '{title}' at stage '{stage}' (merge={merge}, risk={risk or 'n/a'})"
        ticket, inline_code = self.hitl.prepare(
            action="approve",
            bot_id=bot.bot_id,
            task_id=task_id,
            stage=stage,
            summary=summary,
            expected_revision=expected_rev,
            expected_pr_url=expected_pr,
            merge=merge,
            risk_level=risk,
        )
        payload: dict[str, Any] = {
            "ticket_id": ticket.ticket_id,
            "action": "approve",
            "task_id": task_id,
            "stage": stage,
            "merge": merge,
            "risk_level": risk,
            "expected_revision": expected_rev,
            "expected_pr_url": expected_pr,
            "summary": summary,
            "approval_summary": detail.get("approval_summary"),
            "hitl_mode": self.hitl.mode.value,
            "requires_out_of_band": ticket.out_of_band_required,
            "expires_in_sec": self.hitl.expires_in_sec(ticket),
        }
        if inline_code is not None:
            payload["confirm_code"] = inline_code
            payload["next_step"] = (
                "Ask the human to confirm in T3, then call confirm_approval "
                "with ticket_id and confirm_code."
            )
        else:
            payload["next_step"] = (
                "A confirmation code was sent to the operator sink. "
                "Ask the human for that code and call confirm_approval."
            )
        return payload

    def operator_confirm_approval(
        self,
        bot: Bot,
        ticket_id: str,
        confirm_code: str,
        note: str = "",
    ) -> dict[str, Any]:
        ticket = self.hitl.verify(
            ticket_id,
            confirm_code,
            expected_action="approve",
            bot_id=bot.bot_id,
        )
        self._require_direct_task(bot, ticket.task_id)
        if ticket.merge and ticket.out_of_band_required is not True:
            raise HitlError("Merge approval requires an out-of-band confirmation code.")
        if self.operator is None or self.operator.approve_task is None:
            raise BotRefusal("Operator action unavailable.")
        detail = self.operator.approve_task(
            task_id=ticket.task_id,
            note=note or None,
            merge=ticket.merge,
            approved_by="mcp:operator+hitl",
            expected_revision=ticket.expected_revision,
            expected_pr_url=ticket.expected_pr_url,
            expected_stage=ticket.stage,
            expected_risk_level=ticket.risk_level,
        )
        return _digest_task_detail(detail)

    def operator_prepare_decision(self, bot: Bot, task_id: str) -> dict[str, Any]:
        self._require_direct_task(bot, task_id)
        detail = self._task_detail(task_id)
        task = detail.get("task") or {}
        status = task.get("status")
        if status != TaskStatus.AWAITING_APPROVAL.value:
            raise ValueError(
                f"Task '{task_id}' cannot receive a decision from status '{status}'."
            )
        pending = detail.get("pending_decision")
        options = pending.get("options") if isinstance(pending, dict) else None
        if not isinstance(pending, dict) or not isinstance(options, list) or not options:
            raise ValueError(f"Task '{task_id}' has no numbered pending decision.")
        question = str(pending.get("summary") or pending.get("question") or "")
        affected_adrs = pending.get("affected_adrs") or []
        stage = str(task.get("current_stage") or task.get("stage") or "")
        risk = _extract_risk_level(detail)
        expected_rev = _extract_expected_revision(detail)
        expected_pr = task.get("pr_url") if isinstance(task.get("pr_url"), str) else None
        fingerprint = _decision_fingerprint(pending)
        summary = f"Decide ADR for '{task.get('title') or task_id}' ({len(options)} options)"
        ticket, inline_code = self.hitl.prepare(
            action="decide",
            bot_id=bot.bot_id,
            task_id=task_id,
            stage=stage,
            summary=summary,
            expected_revision=expected_rev,
            expected_pr_url=expected_pr,
            options_count=len(options),
            risk_level=risk,
            decision_fingerprint=fingerprint,
        )
        numbered = [{"option": idx + 1, "label": str(opt)} for idx, opt in enumerate(options)]
        payload: dict[str, Any] = {
            "ticket_id": ticket.ticket_id,
            "action": "decide",
            "task_id": task_id,
            "stage": stage,
            "question": question,
            "affected_adrs": affected_adrs,
            "options": numbered,
            "hitl_mode": self.hitl.mode.value,
            "requires_out_of_band": ticket.out_of_band_required,
            "expires_in_sec": self.hitl.expires_in_sec(ticket),
        }
        if inline_code is not None:
            payload["confirm_code"] = inline_code
            payload["next_step"] = (
                "Ask the human which option to pick, then call confirm_decision "
                "with ticket_id, option, and confirm_code."
            )
        else:
            payload["next_step"] = (
                "A confirmation code was sent to the operator sink. "
                "Ask the human for the chosen option and code, then call confirm_decision."
            )
        return payload

    def operator_confirm_decision(
        self,
        bot: Bot,
        ticket_id: str,
        option: int,
        confirm_code: str,
    ) -> dict[str, Any]:
        option_index = int(option)
        ticket = self.hitl.verify(
            ticket_id,
            confirm_code,
            expected_action="decide",
            bot_id=bot.bot_id,
            option=option_index,
        )
        self._require_direct_task(bot, ticket.task_id)
        if self.operator is None or self.operator.decide_task is None:
            raise BotRefusal("Operator action unavailable.")
        detail = self.operator.decide_task(
            ticket.task_id,
            option_index,
            expected_stage=ticket.stage,
            expected_revision=ticket.expected_revision,
            expected_pr_url=ticket.expected_pr_url,
            expected_risk_level=ticket.risk_level,
            expected_decision_fingerprint=ticket.decision_fingerprint,
        )
        return _digest_task_detail(detail)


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


def _parse_priority(raw: str) -> BacklogPriority:
    try:
        return BacklogPriority(str(raw).strip().upper())
    except ValueError:
        raise BotRefusal(f"Unknown priority: {raw}") from None


def _parse_pending_decision(raw: str | None) -> Any:
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(parsed, dict):
        return None
    return {
        "summary": parsed.get("summary"),
        "affected_adrs": parsed.get("affected_adrs") or [],
        "options": parsed.get("options") or [],
        "raw_block": parsed.get("raw_block", ""),
    }


def _decision_fingerprint(pending: dict[str, Any]) -> str:
    question = str(pending.get("summary") or pending.get("question") or "")
    raw_options = pending.get("options")
    options = [str(option) for option in raw_options] if isinstance(raw_options, list) else []
    canonical = json.dumps(
        {"question": question, "options": options},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _extract_expected_revision(detail: dict[str, Any]) -> str | None:
    gov = detail.get("merge_governance")
    if isinstance(gov, dict):
        sha = gov.get("candidate_head_sha")
        if isinstance(sha, str) and sha.strip():
            return sha.strip()
    evidence = detail.get("verification_evidence")
    if isinstance(evidence, dict):
        digest = evidence.get("candidate_digest")
        if isinstance(digest, str) and digest.strip():
            return digest.strip()
    return None


def _extract_risk_level(detail: dict[str, Any]) -> str | None:
    evidence = detail.get("verification_evidence")
    if isinstance(evidence, dict):
        risk = evidence.get("risk_level")
        if isinstance(risk, str) and risk.strip():
            return risk.strip()
    summary = detail.get("approval_summary")
    if isinstance(summary, dict):
        risk = summary.get("risk_level")
        if isinstance(risk, str) and risk.strip():
            return risk.strip()
    return None


def _compact_operator_step_runs(step_runs: Any) -> list[dict[str, Any]]:
    if not isinstance(step_runs, list):
        return []
    return [
        {
            "step_id": step.get("step_id"),
            "stage": step.get("stage_id"),
            "runner": step.get("runner"),
            "model": step.get("model"),
            "status": step.get("status"),
            "duration_sec": step.get("duration_sec"),
            "failure_cause": step.get("failure_cause"),
            "summary": step.get("summary"),
            "error": step.get("error"),
        }
        for step in step_runs
        if isinstance(step, dict)
    ]


def _digest_task_detail(detail: dict[str, Any]) -> dict[str, Any]:
    raw = detail.get("task") or {}
    status = raw.get("status")
    task = {
        "task_id": raw.get("task_id"),
        "title": raw.get("title"),
        "status": status.value if isinstance(status, StrEnum) else status,
        "stage": raw.get("stage") or raw.get("current_stage"),
        "repo_path": raw.get("repo_path"),
        "pr_url": raw.get("pr_url"),
        "updated_at": raw.get("updated_at"),
        "cost_usd": raw.get("total_cost_usd", raw.get("cost_usd")),
        "has_pending_decision": bool(raw.get("pending_decision")),
        "error": raw.get("error") or None,
    }
    return {
        "task": task,
        "backlog_item_id": detail.get("backlog_item_id"),
        "call_budget": detail.get("call_budget"),
        "step_runs": _compact_operator_step_runs(detail.get("step_runs")),
        "criteria": detail.get("criterion_evidence"),
        "pending_decision": detail.get("pending_decision"),
        "approval_summary": detail.get("approval_summary"),
        "merge_governance": detail.get("merge_governance"),
        "evidence_stale": detail.get("evidence_stale"),
        "retry_diagnostics": detail.get("retry_diagnostics"),
    }
