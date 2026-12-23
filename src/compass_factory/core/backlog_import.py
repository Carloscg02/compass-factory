"""Pure field-level three-way reconciliation for backlog.md imports."""

from __future__ import annotations

from dataclasses import dataclass

from compass_factory.core.backlog_markdown import _format_item_body
from compass_factory.core.models import (
    UNSET,
    BacklogItemRecord,
    BacklogPriority,
    _UnsetType,
)


@dataclass(frozen=True, slots=True)
class ImportFieldReconciliation:
    """Resolved visible and base-column updates plus any conflicting field names."""

    title_update: str | None = None
    details_md_update: str | None = None
    priority_update: BacklogPriority | None = None
    base_title_update: str | _UnsetType = UNSET
    base_details_md_update: str | _UnsetType = UNSET
    base_priority_update: BacklogPriority | _UnsetType = UNSET
    conflict_fields: tuple[str, ...] = ()


def reconcile_import_fields(
    current: BacklogItemRecord,
    *,
    title: str | _UnsetType = UNSET,
    details_md: str | _UnsetType = UNSET,
    priority: BacklogPriority | _UnsetType = UNSET,
) -> ImportFieldReconciliation:
    """Compare incoming Markdown values against local state and last imported base."""
    title_update: str | None = None
    details_md_update: str | None = None
    priority_update: BacklogPriority | None = None
    base_title_update: str | _UnsetType = UNSET
    base_details_md_update: str | _UnsetType = UNSET
    base_priority_update: BacklogPriority | _UnsetType = UNSET
    conflicts: list[str] = []

    if not isinstance(title, _UnsetType):
        md_title = title.strip()
        if not md_title:
            raise ValueError("Backlog item title must not be empty.")
        local_title = current.title
        base_title = current.import_base_title
        if md_title == local_title:
            if base_title != md_title:
                base_title_update = md_title
        elif base_title is None:
            conflicts.append("title")
        elif md_title == base_title:
            pass
        elif local_title == base_title:
            title_update = md_title
            base_title_update = md_title
        else:
            conflicts.append("title")

    if not isinstance(details_md, _UnsetType):
        existing_body = _format_item_body(current)

        def _details_eq_local(val: str) -> bool:
            return val == current.details_md or val == existing_body

        md_details = details_md
        base_details = current.import_base_details_md
        if _details_eq_local(md_details):
            if base_details != md_details:
                base_details_md_update = md_details
        elif base_details is None:
            conflicts.append("details_md")
        elif md_details == base_details:
            pass
        elif _details_eq_local(base_details):
            details_md_update = md_details
            base_details_md_update = md_details
        else:
            conflicts.append("details_md")

    if not isinstance(priority, _UnsetType):
        md_prio = BacklogPriority(priority)
        local_prio = current.priority
        base_prio = current.import_base_priority
        if md_prio == local_prio:
            if base_prio != md_prio:
                base_priority_update = md_prio
        elif base_prio is None:
            conflicts.append("priority")
        elif md_prio == base_prio:
            pass
        elif local_prio == base_prio:
            priority_update = md_prio
            base_priority_update = md_prio
        else:
            conflicts.append("priority")

    return ImportFieldReconciliation(
        title_update=title_update,
        details_md_update=details_md_update,
        priority_update=priority_update,
        base_title_update=base_title_update,
        base_details_md_update=base_details_md_update,
        base_priority_update=base_priority_update,
        conflict_fields=tuple(conflicts),
    )
