"""Notification adapters implementing NotifierPort."""

from __future__ import annotations

import json
import threading
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path

from compass_factory.core.models import NotificationEvent, TelegramInlineButton
from compass_factory.core.verification import format_evidence_compact_summary
from compass_factory.ports.notifier import NotifierPort
from compass_factory.ports.telegram import TelegramClientPort

_FINE_GRAINED_EVENTS = frozenset(
    {
        "stage_started",
        "stage_completed",
        "discovery_turn_started",
        "discovery_turn_completed",
        "backlog_updated",
    }
)

_EVENT_ICONS: dict[str, str] = {
    "task_awaiting_approval": "⏸️",
    "task_completed": "✅",
    "task_approved": "👍",
    "task_failed": "❌",
    "task_review_paused": "⏸️",
    "task_cancelled": "🛑",
    "task_paused_cooldown": "⏳",
    "task_feedback": "💬",
    "task_retried": "🔄",
    "task_parked": "⏸️",
}
_DECISION_OPTION_LABELS: tuple[str, ...] = ("1️⃣ Opción 1", "2️⃣ Opción 2", "3️⃣ Opción 3")


class NullNotifier:
    """Default no-op notifier when no external notification sink is configured."""

    def notify(self, event: NotificationEvent) -> None:
        """Ignore the notification event."""
        _ = event


class JsonlFileNotifier:
    """Append-only JSON Lines notifier writing NotificationEvent records to disk."""

    def __init__(self, file_path: Path) -> None:
        self._file_path = file_path
        self._lock = threading.Lock()

    def notify(self, event: NotificationEvent) -> None:
        """Serialize and append a NotificationEvent as a single JSON line."""
        if event.event_type == "mcp_hitl_code":
            # Confirmation codes are out-of-band only: never persist or relay them.
            return
        payload = asdict(event)
        payload["status"] = event.status.value
        if (
            event.evidence is not None
            and event.evidence.risk_level is not None
            and isinstance(payload.get("evidence"), dict)
        ):
            payload["evidence"]["risk_level"] = event.evidence.risk_level.value
        line = json.dumps(payload, ensure_ascii=False) + "\n"
        with self._lock:
            self._file_path.parent.mkdir(parents=True, exist_ok=True)
            with self._file_path.open("a", encoding="utf-8") as handle:
                handle.write(line)


class CompositeNotifier:
    """Fan-out notifier dispatching events to multiple notifiers with fault isolation."""

    def __init__(self, notifiers: Sequence[NotifierPort]) -> None:
        self._notifiers = tuple(notifiers)

    @property
    def notifiers(self) -> tuple[NotifierPort, ...]:
        return self._notifiers

    def notify(self, event: NotificationEvent) -> None:
        """Send event to every configured notifier without propagating individual errors."""
        for notifier in self._notifiers:
            try:
                notifier.notify(event)
            except Exception:
                pass


class TelegramNotifier:
    """Push task lifecycle notifications and inline approval buttons to Telegram chats."""

    def __init__(self, client: TelegramClientPort, chat_ids: Sequence[int]) -> None:
        self._client = client
        self._chat_ids = tuple(chat_ids)

    @property
    def chat_ids(self) -> tuple[int, ...]:
        return self._chat_ids

    def _format_header(self, event: NotificationEvent) -> str:
        repo_name = Path(event.repo_path).name or event.repo_path
        if event.event_type == "task_awaiting_approval":
            if event.decision_options or event.needs_answer:
                return f"⏸️ Decisión requerida · {repo_name}"
            if event.stage_id == "risk_gate":
                return f"⏸️ Revisión requerida (PR en borrador) · {repo_name}"
            return f"⏸️ Checkpoint tras {event.stage_id} · {repo_name}"

        labels: dict[str, str] = {
            "task_completed": "✅ Completada",
            "task_approved": "👍 Aprobada",
            "task_failed": "❌ Fallida",
            "task_review_paused": "⏸️ Revisión en pausa",
            "task_cancelled": "🛑 Cancelada",
            "task_paused_cooldown": "⏳ Pausada (cooldown)",
            "task_feedback": "💬 Feedback enviado",
            "task_retried": "🔄 Reintentada",
            "task_parked": "⏸️ Aparcada",
        }
        prefix = labels.get(event.event_type)
        if prefix is not None:
            return f"{prefix} · {repo_name}"
        icon = _EVENT_ICONS.get(event.event_type, "ℹ️")
        return f"{icon} {event.event_type} · {repo_name}"

    def _format_hitl_code(self, event: NotificationEvent) -> str:
        repo_name = Path(event.repo_path).name or event.repo_path or "kband"
        action = event.hitl_action or "approve"
        lines = [
            f"🔐 Código de confirmación · {repo_name}",
            f"Código efímero: {event.hitl_code or '(ver mensaje)'}",
            f"Acción: {action} · tarea {event.task_id} · etapa {event.stage_id}",
            f"Fusionar: {'sí' if event.hitl_merge else 'no'}",
        ]
        if event.hitl_ttl_sec is not None:
            lines.append(f"Validez: {event.hitl_ttl_sec} s")
        if event.title:
            lines.extend(["", event.title])
        msg = event.message.strip() if event.message else ""
        if msg and (event.hitl_code is None or event.hitl_code not in msg):
            lines.extend(["", msg])
        return "\n".join(lines)

    def _format_event(self, event: NotificationEvent) -> str:
        if event.event_type == "mcp_hitl_code":
            return self._format_hitl_code(event)
        lines = [self._format_header(event), event.title]
        msg = event.message.strip() if event.message else ""
        redundant_done = f"Task '{event.task_id}' completed."
        if msg and not (event.event_type == "task_completed" and msg == redundant_done):
            lines.extend(["", msg])
        if event.evidence is not None:
            summary_line = format_evidence_compact_summary(event.evidence)
            if summary_line not in msg:
                lines.append(f"🧪 {summary_line}")
        effective_sha = event.candidate_head_sha or (
            event.evidence.merge_governance.candidate_head_sha
            if event.evidence is not None and event.evidence.merge_governance is not None
            else None
        )
        effective_gov = event.merge_governance_required or (
            event.evidence is not None
            and event.evidence.merge_governance is not None
            and event.evidence.merge_governance.requires_human_merge_approval
        )
        if effective_gov or effective_sha:
            rev_label = effective_sha[:12] if effective_sha else "sin revisión"
            prefix = "🔒 Gobernanza protegida · rev" if effective_gov else "🔀 rev"
            lines.append(f"{prefix}: {rev_label}")
        if event.pr_url:
            lines.append(f"🔗 {event.pr_url}")
        lines.append(f"🆔 {event.task_id} · 💰 ${event.total_cost_usd:.4f}")
        return "\n".join(lines)

    def notify(self, event: NotificationEvent) -> None:
        """Format and send NotificationEvent to all authorized Telegram chat IDs."""
        if event.event_type in _FINE_GRAINED_EVENTS:
            return
        text = self._format_event(event)
        keyboard: tuple[tuple[TelegramInlineButton, ...], ...] = ()
        if event.event_type == "task_awaiting_approval":
            if event.decision_options:
                option_row = tuple(
                    TelegramInlineButton(
                        text=_DECISION_OPTION_LABELS[idx],
                        callback_data=f"decide:{idx + 1}:{event.task_id}",
                    )
                    for idx in range(min(len(_DECISION_OPTION_LABELS), len(event.decision_options)))
                )
                action_row = (
                    TelegramInlineButton(
                        text="✅ Aprobar recomendada",
                        callback_data=f"approve:{event.task_id}",
                    ),
                    TelegramInlineButton(
                        text="💬 Responder",
                        callback_data=f"feedback:{event.task_id}",
                    ),
                    TelegramInlineButton(
                        text="❌ Cancelar",
                        callback_data=f"cancel:{event.task_id}",
                    ),
                )
                keyboard = (option_row, action_row)
            else:
                # The button approves what this message shows, not a later candidate.
                effective_sha = event.candidate_head_sha or (
                    event.evidence.merge_governance.candidate_head_sha
                    if event.evidence is not None and event.evidence.merge_governance is not None
                    else None
                )
                target = (
                    f"{event.task_id}:{effective_sha[:12]}" if effective_sha else event.task_id
                )
                row0 = (
                    TelegramInlineButton(text="✅ Aprobar", callback_data=f"approve:{target}"),
                    TelegramInlineButton(
                        text="💬 Feedback", callback_data=f"feedback:{event.task_id}"
                    ),
                    TelegramInlineButton(
                        text="❌ Cancelar", callback_data=f"cancel:{event.task_id}"
                    ),
                )
                if event.needs_answer:
                    keyboard = (row0[1:],)  # Approving in silence would not answer.
                elif event.pr_url:
                    row1 = (
                        TelegramInlineButton(
                            text="🚀 Aprobar y mergear",
                            callback_data=f"approve_merge:{target}",
                        ),
                        TelegramInlineButton(
                            text="⏸️ Solo PR",
                            callback_data=f"approve_only:{target}",
                        ),
                    )
                    keyboard = (row0, row1)
                else:
                    keyboard = (row0,)
        elif event.event_type == "task_review_paused":
            # Resuming needs the pause number, so the choice starts from fresh options.
            keyboard = (
                (
                    TelegramInlineButton(
                        text="🔎 Opciones", callback_data=f"retry_options:{event.task_id}"
                    ),
                    TelegramInlineButton(
                        text="⏸️ Aparcar", callback_data=f"park:{event.task_id}"
                    ),
                ),
            )
        elif event.event_type == "task_failed":
            keyboard = (
                (
                    TelegramInlineButton(
                        text="🔄 Reintentar", callback_data=f"retry:{event.task_id}"
                    ),
                    TelegramInlineButton(
                        text="🔎 Opciones", callback_data=f"retry_options:{event.task_id}"
                    ),
                    TelegramInlineButton(
                        text="⏸️ Aparcar", callback_data=f"park:{event.task_id}"
                    ),
                ),
            )
        for chat_id in self._chat_ids:
            self._client.send_message(chat_id, text, inline_keyboard=keyboard)


def resolve_oob_notifiers(notifier: NotifierPort | None) -> tuple[NotifierPort, ...]:
    """Return only the effective out-of-band notifiers, unwrapping composites.

    ``NullNotifier``, ``JsonlFileNotifier`` and channel-less Telegram notifiers
    are not effective out-of-band delivery channels for HITL confirmation codes.
    """
    if notifier is None or isinstance(notifier, (NullNotifier, JsonlFileNotifier)):
        return ()
    if isinstance(notifier, CompositeNotifier):
        resolved: list[NotifierPort] = []
        for child in notifier.notifiers:
            resolved.extend(resolve_oob_notifiers(child))
        return tuple(resolved)
    if isinstance(notifier, TelegramNotifier) and not notifier.chat_ids:
        return ()
    return (notifier,)
