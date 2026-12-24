"""Conservative repair of historical backlog links from persisted Discovery identities."""

import hashlib
import json
from dataclasses import dataclass

from compass_factory.core.models import (
    BacklogItemKind,
    BacklogItemRecord,
    BacklogItemStatus,
    DiscoverySessionRecord,
    DiscoveryStatus,
    TaskRecord,
    TaskStatus,
)


def content_rev(item: BacklogItemRecord) -> str:
    """Fingerprint of what a person writes in an item. Its state and links are not part of it."""
    text = json.dumps([item.title, item.summary, item.details_md, item.priority.value])
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def compose_item_context_brief(
    item: BacklogItemRecord,
    parent: BacklogItemRecord | None = None,
) -> str:
    """Compose a Task context_brief from an optional parent phase and the feature item."""
    sections: list[str] = []
    if parent is not None:
        parent_lines = [f"Parent Phase: {parent.title}"]
        if parent.summary.strip():
            parent_lines.append(parent.summary.strip())
        if parent.details_md.strip():
            parent_lines.append(parent.details_md.strip())
        sections.append("\n\n".join(parent_lines))

    label = "[PHASE]" if item.kind == BacklogItemKind.PHASE else "Feature:"
    item_lines = [f"{label} {item.title}", f"Backlog Item ID: {item.item_id}"]
    if item.source_key:
        item_lines.append(f"Source Key: {item.source_key}")
    if item.summary.strip():
        item_lines.append(item.summary.strip())
    if item.details_md.strip():
        item_lines.append(item.details_md.strip())
    sections.append("\n\n".join(item_lines))
    return "\n\n---\n\n".join(sections)


@dataclass(frozen=True, slots=True)
class BacklogLinkRepair:
    item_id: str
    session_id: str
    task_id: str
    task_status: TaskStatus
    item_status: BacklogItemStatus
    action: str


def plan_backlog_link(
    item: BacklogItemRecord,
    session: DiscoverySessionRecord,
    task: TaskRecord,
) -> BacklogLinkRepair:
    """Require reciprocal identifiers. Never guess from a title, brief or timestamps."""
    if item.kind != BacklogItemKind.FEATURE:
        raise ValueError("Solo se pueden reparar fichas individuales.")
    if (
        item.discovery_session_id != session.session_id
        or session.backlog_item_id != item.item_id
        or session.status != DiscoveryStatus.CONFIRMED
        or session.created_task_id != task.task_id
        or item.repo_alias != session.repo_alias
    ):
        raise ValueError("La sesión confirmada y la ficha no tienen un origen común verificable.")
    if item.task_id is not None and item.task_id != task.task_id:
        raise ValueError("La ficha ya referencia otra tarea.")

    status = item.status
    if not item.task_id and status not in {BacklogItemStatus.DONE, BacklogItemStatus.ARCHIVED}:
        status = {
            TaskStatus.COMPLETED: BacklogItemStatus.DONE,
            TaskStatus.CANCELLED: BacklogItemStatus.OPEN,
        }.get(task.status, BacklogItemStatus.QUEUED)
    return BacklogLinkRepair(
        item.item_id,
        session.session_id,
        task.task_id,
        task.status,
        status,
        "unchanged" if item.task_id else "would_link",
    )
