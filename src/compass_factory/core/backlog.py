"""Pure domain service for integrated backlog management."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from compass_factory.core.backlog_link import compose_item_context_brief
from compass_factory.core.backlog_markdown import (
    parse_backlog_markdown,
    render_backlog_markdown,
    slugify_source_key,
)
from compass_factory.core.contract import (
    Agreement,
    TaskContract,
    divide,
    draft_contract,
    repeats,
    source_revision,
)
from compass_factory.core.discovery import (
    _PHASE_SPLIT_INSTRUCTIONS,
    compose_discovery_task_brief,
    extract_title_from_brief,
)
from compass_factory.core.fsm import InvalidStateTransitionError
from compass_factory.core.models import (
    UNSET,
    BacklogImportConflict,
    BacklogImportReport,
    BacklogItemKind,
    BacklogItemRecord,
    BacklogItemStatus,
    BacklogPriority,
    BacklogSplitProposal,
    DiscoverySessionRecord,
    DiscoveryStatus,
    FactoryConfig,
    NotificationEvent,
    RoleRoutingConfig,
    TaskRecord,
    TaskRetryDiagnostics,
    TaskStatus,
    _UnsetType,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.ports.backlog_store import BacklogItemNotFoundError, BacklogStorePort
from compass_factory.ports.notifier import NotifierPort

if TYPE_CHECKING:
    from compass_factory.core.discovery import DiscoveryService


def _resolve_repo_path_str(repo_path: Path | str) -> str:
    raw = str(repo_path).strip()
    if not raw:
        raise ValueError("repo_path must not be empty.")
    return str(Path(raw).resolve())


class BacklogService:
    """Domain orchestrator for backlog CRUD, hierarchy invariants, and factory launch."""

    def __init__(
        self,
        store: BacklogStorePort,
        orchestrator: SddPipelineOrchestrator | None = None,
        discovery_service: DiscoveryService | None = None,
        notifier: NotifierPort | None = None,
    ) -> None:
        self._store = store
        self._orchestrator = orchestrator
        self._discovery = discovery_service
        self._notifier = notifier

    def _emit_backlog_event(
        self,
        *,
        item_id: str,
        repo_path: str,
        title: str,
        action: str,
        message: str,
        task_status: TaskStatus = TaskStatus.QUEUED,
    ) -> None:
        if self._notifier is None:
            return
        event = NotificationEvent(
            event_type="backlog_updated",
            task_id=item_id,
            repo_path=repo_path,
            title=title,
            status=task_status,
            stage_id=f"backlog:{action}",
            total_cost_usd=0.0,
            message=message,
            created_at=datetime.now(UTC).isoformat(),
        )
        try:
            self._notifier.notify(event)
        except Exception:
            pass

    def announce_proposal(self, repo_alias: str, repo_path: Path, proposal_id: str) -> None:
        """Something waits outside the backlog for a person to accept it."""
        self._emit_backlog_event(
            item_id=proposal_id,
            repo_path=str(repo_path),
            title=f"Propuesta en {repo_alias}",
            action="proposed",
            message="Un bot ha dejado una propuesta.",
        )

    def _get_linked_task(self, task_id: str) -> TaskRecord | None:
        get_task_fn = getattr(self._store, "get_task", None)
        if not callable(get_task_fn) and self._orchestrator is not None:
            orch_store = getattr(self._orchestrator, "_store", None)
            get_task_fn = getattr(orch_store, "get_task", None)
        if callable(get_task_fn):
            return get_task_fn(task_id)
        return None

    def get_linked_task(self, task_id: str | None) -> TaskRecord | None:
        """Return the TaskRecord linked to task_id, if present."""
        if not task_id:
            return None
        return self._get_linked_task(task_id)

    def get_linked_task_status(self, task_id: str | None) -> TaskStatus | None:
        """Return the current TaskStatus for a linked task_id, if present."""
        task = self.get_linked_task(task_id)
        return task.status if task is not None else None

    def get_linked_task_diagnostics(
        self,
        item_id: str,
        *,
        config: FactoryConfig | None = None,
    ) -> TaskRetryDiagnostics | None:
        """Return retry/recovery diagnostics when the backlog item links to a FAILED task."""
        if self._orchestrator is None:
            return None
        item = self.get_item(item_id)
        if not item.task_id:
            return None
        task = self._get_linked_task(item.task_id)
        if task is None or task.status not in {TaskStatus.FAILED, TaskStatus.CANCELLED}:
            return None
        try:
            return self._orchestrator.diagnose_retry(item.task_id, config=config)
        except Exception:
            return None

    def sync_task_status(self, task_id: str) -> BacklogItemRecord | None:
        """Synchronize the backlog item linked to task_id with the latest task state."""
        cleaned = task_id.strip()
        if not cleaned:
            return None
        for item in self._store.list_backlog_items(include_archived=True):
            if item.task_id == cleaned:
                return self._sync_item_with_task(item)
        return None

    def _sync_item_with_task(self, item: BacklogItemRecord) -> BacklogItemRecord:
        if not item.task_id:
            return item
        task = self._get_linked_task(item.task_id)
        if task is None:
            return item
        if task.status == TaskStatus.COMPLETED and item.status not in {
            BacklogItemStatus.DONE,
            BacklogItemStatus.ARCHIVED,
        }:
            return self._store.update_backlog_item(
                item.item_id,
                status=BacklogItemStatus.DONE,
            )
        if task.status == TaskStatus.CANCELLED and item.status == BacklogItemStatus.QUEUED:
            return self._store.update_backlog_item(
                item.item_id,
                status=BacklogItemStatus.OPEN,
            )
        if (
            task.status
            in {
                TaskStatus.QUEUED,
                TaskStatus.RUNNING,
                TaskStatus.PAUSED_COOLDOWN,
                TaskStatus.AWAITING_APPROVAL,
            }
            and item.status == BacklogItemStatus.OPEN
        ):
            return self._store.update_backlog_item(
                item.item_id,
                status=BacklogItemStatus.QUEUED,
            )
        return item

    def _validate_hierarchy(
        self,
        *,
        item_id: str | None,
        repo_alias: str,
        kind: BacklogItemKind,
        parent_id: str | None,
    ) -> None:
        if parent_id is None:
            return
        cleaned_parent = parent_id.strip()
        if not cleaned_parent:
            raise ValueError("parent_id must not be empty when provided.")
        if item_id is not None and cleaned_parent == item_id:
            raise ValueError("A backlog item cannot be its own parent.")
        if kind == BacklogItemKind.PHASE:
            raise ValueError("A phase backlog item cannot have a parent_id (max depth is 1).")
        try:
            parent = self._store.get_backlog_item(cleaned_parent)
        except BacklogItemNotFoundError as exc:
            raise ValueError(f"Parent backlog item '{cleaned_parent}' does not exist.") from exc
        if parent.repo_alias != repo_alias:
            raise ValueError(
                f"Parent backlog item '{cleaned_parent}' belongs to repo '{parent.repo_alias}', "
                f"not '{repo_alias}'."
            )
        if parent.kind != BacklogItemKind.PHASE:
            raise ValueError(
                f"Parent backlog item '{cleaned_parent}' must have kind 'phase', "
                f"got '{parent.kind.value}'."
            )
        if parent.parent_id is not None:
            raise ValueError(
                f"Parent backlog item '{cleaned_parent}' already has a parent; "
                "only 1-level phase -> feature hierarchy is allowed."
            )

    def create_item(
        self,
        *,
        repo_alias: str,
        repo_path: Path | str,
        title: str,
        kind: BacklogItemKind = BacklogItemKind.FEATURE,
        parent_id: str | None = None,
        summary: str = "",
        details_md: str = "",
        priority: BacklogPriority = BacklogPriority.P2,
        status: BacklogItemStatus = BacklogItemStatus.OPEN,
        position: int = 0,
        discovery_session_id: str | None = None,
        task_id: str | None = None,
        source_key: str | None = None,
        import_base_title: str | None = None,
        import_base_details_md: str | None = None,
        import_base_priority: BacklogPriority | None = None,
        item_id: str | None = None,
    ) -> BacklogItemRecord:
        """Create and persist a validated backlog phase or feature.

        Callers that may repeat a creation pass their own ``item_id``.
        """
        cleaned_alias = repo_alias.strip()
        if not cleaned_alias:
            raise ValueError("repo_alias must not be empty.")
        cleaned_title = title.strip()
        if not cleaned_title:
            raise ValueError("Backlog item title must not be empty.")
        resolved_path = _resolve_repo_path_str(repo_path)
        normalized_parent = parent_id.strip() if parent_id is not None else None
        if normalized_parent == "":
            normalized_parent = None
        self._validate_hierarchy(
            item_id=None,
            repo_alias=cleaned_alias,
            kind=kind,
            parent_id=normalized_parent,
        )

        item_id = item_id or f"bl-{uuid.uuid4().hex[:10]}"
        created = self._store.create_backlog_item(
            item_id=item_id,
            repo_alias=cleaned_alias,
            repo_path=resolved_path,
            title=cleaned_title,
            parent_id=normalized_parent,
            kind=kind,
            summary=summary.strip(),
            details_md=details_md,
            priority=priority,
            status=status,
            position=position,
            discovery_session_id=discovery_session_id,
            task_id=task_id,
            source_key=source_key,
            import_base_title=import_base_title,
            import_base_details_md=import_base_details_md,
            import_base_priority=import_base_priority,
        )
        self._emit_backlog_event(
            item_id=created.item_id,
            repo_path=created.repo_path,
            title=created.title,
            action="created",
            message=f"Created backlog {created.kind.value} '{created.title}'.",
        )
        return created

    def get_item(self, item_id: str) -> BacklogItemRecord:
        """Fetch a backlog item by id, synchronizing status with any linked task."""
        item = self._store.get_backlog_item(item_id)
        return self._sync_item_with_task(item)

    def list_items(
        self,
        *,
        repo_alias: str | None = None,
        status: BacklogItemStatus | None = None,
        kind: BacklogItemKind | None = None,
        parent_id: str | None = None,
        include_archived: bool = False,
    ) -> list[BacklogItemRecord]:
        """List backlog items, synchronizing linked task statuses."""
        items = self._store.list_backlog_items(
            repo_alias=repo_alias,
            status=status,
            kind=kind,
            parent_id=parent_id,
            include_archived=include_archived,
        )
        synced = [self._sync_item_with_task(item) for item in items]
        if status is not None:
            synced = [item for item in synced if item.status == status]
        elif not include_archived:
            synced = [item for item in synced if item.status != BacklogItemStatus.ARCHIVED]
        return synced

    def update_item(
        self,
        item_id: str,
        *,
        parent_id: str | None | _UnsetType = UNSET,
        kind: BacklogItemKind | _UnsetType = UNSET,
        title: str | _UnsetType = UNSET,
        summary: str | _UnsetType = UNSET,
        details_md: str | _UnsetType = UNSET,
        priority: BacklogPriority | _UnsetType = UNSET,
        status: BacklogItemStatus | _UnsetType = UNSET,
        position: int | _UnsetType = UNSET,
        discovery_session_id: str | None | _UnsetType = UNSET,
        task_id: str | None | _UnsetType = UNSET,
    ) -> BacklogItemRecord:
        """Update a backlog item while enforcing 1-level hierarchy invariants."""
        existing = self._store.get_backlog_item(item_id)
        next_kind = existing.kind if isinstance(kind, _UnsetType) else kind
        if isinstance(parent_id, _UnsetType):
            next_parent = existing.parent_id
        else:
            next_parent = parent_id.strip() if isinstance(parent_id, str) else None
            if next_parent == "":
                next_parent = None

        if not isinstance(title, _UnsetType):
            cleaned_title = title.strip()
            if not cleaned_title:
                raise ValueError("Backlog item title must not be empty.")
        else:
            cleaned_title = UNSET  # type: ignore[assignment]

        if existing.kind == BacklogItemKind.PHASE and next_kind == BacklogItemKind.FEATURE:
            children = self._store.list_backlog_items(
                parent_id=existing.item_id,
                include_archived=True,
            )
            if children:
                raise ValueError(
                    f"Cannot change phase '{existing.item_id}' to feature while it has "
                    f"{len(children)} child item(s)."
                )

        self._validate_hierarchy(
            item_id=existing.item_id,
            repo_alias=existing.repo_alias,
            kind=next_kind,
            parent_id=next_parent,
        )

        next_summary: str | _UnsetType = (
            summary.strip() if not isinstance(summary, _UnsetType) else UNSET
        )
        updated = self._store.update_backlog_item(
            item_id,
            parent_id=UNSET if isinstance(parent_id, _UnsetType) else next_parent,
            kind=kind,
            title=UNSET if isinstance(title, _UnsetType) else cleaned_title,
            summary=next_summary,
            details_md=details_md,
            priority=priority,
            status=status,
            position=position,
            discovery_session_id=discovery_session_id,
            task_id=task_id,
        )
        self._emit_backlog_event(
            item_id=updated.item_id,
            repo_path=updated.repo_path,
            title=updated.title,
            action="updated",
            message=f"Updated backlog item '{updated.title}'.",
            task_status=(
                TaskStatus.COMPLETED
                if updated.status == BacklogItemStatus.DONE
                else TaskStatus.QUEUED
            ),
        )
        return updated

    def revise_item(
        self,
        item_id: str,
        expected_rev: str,
        *,
        title: str,
        summary: str,
        details_md: str,
        priority: BacklogPriority,
    ) -> BacklogItemRecord:
        """Save reviewed text into an item. Its status, links and running task are untouched.

        Raises BacklogItemChangedError when its text is no longer the one with ``expected_rev``.
        """
        if not title.strip():
            raise ValueError("Backlog item title must not be empty.")
        before = self._store.get_backlog_item(item_id)
        revised = self._store.revise_backlog_item(
            item_id,
            expected_rev,
            title=title.strip(),
            summary=summary.strip(),
            details_md=details_md,
            priority=priority,
        )
        if revised != before:
            self._emit_backlog_event(
                item_id=revised.item_id,
                repo_path=revised.repo_path,
                title=revised.title,
                action="updated",
                message=f"Updated backlog item '{revised.title}'.",
                task_status=(
                    TaskStatus.COMPLETED
                    if revised.status == BacklogItemStatus.DONE
                    else TaskStatus.QUEUED
                ),
            )
        return revised

    def delete_item(self, item_id: str) -> int:
        """Delete a backlog item (cascading children if phase) and emit update event."""
        existing = self._store.get_backlog_item(item_id)
        deleted_count = self._store.delete_backlog_item(item_id)
        self._emit_backlog_event(
            item_id=existing.item_id,
            repo_path=existing.repo_path,
            title=existing.title,
            action="deleted",
            message=f"Deleted backlog item '{existing.title}' ({deleted_count} removed).",
        )
        return deleted_count

    def launch_item(
        self,
        item_id: str,
        *,
        config: FactoryConfig,
        workflow_name: str | None = None,
        model_preset: str | None = None,
        role_overrides: Mapping[str, RoleRoutingConfig] | str | None = None,
        pause_after_spec: bool = False,
        depends_on_task_id: str | None = None,
        agreement: Agreement | None = None,
        enable_refuter: bool = False,
    ) -> tuple[BacklogItemRecord, TaskRecord]:
        """Compose context and enqueue a pipeline task from a launchable feature item.

        Sending the same confirmation again returns the task that it already created.
        """
        launch = {
            "config": config,
            "workflow_name": workflow_name,
            "model_preset": model_preset,
            "role_overrides": role_overrides,
            "pause_after_spec": pause_after_spec,
            "depends_on_task_id": depends_on_task_id,
            "enable_refuter": enable_refuter,
        }
        if queued := self._already_launched(item_id, agreement):
            return queued
        try:
            return self._launch_item(item_id, agreement=agreement, **launch)
        except InvalidStateTransitionError:
            # The same confirmation may have arrived twice at once.
            if queued := self._already_launched(item_id, agreement):
                return queued
            raise

    def _already_launched(
        self, item_id: str, agreement: Agreement | None
    ) -> tuple[BacklogItemRecord, TaskRecord] | None:
        item = self.get_item(item_id)
        task = self._get_linked_task(item.task_id) if agreement and item.task_id else None
        if task is None or task.status == TaskStatus.CANCELLED:
            return None
        return (item, task) if repeats(task.contract_json, agreement) else None

    def _launch_item(
        self,
        item_id: str,
        *,
        config: FactoryConfig,
        workflow_name: str | None,
        model_preset: str | None,
        role_overrides: Mapping[str, RoleRoutingConfig] | str | None,
        pause_after_spec: bool,
        depends_on_task_id: str | None,
        agreement: Agreement | None,
        enable_refuter: bool = False,
    ) -> tuple[BacklogItemRecord, TaskRecord]:
        if self._orchestrator is None:
            raise RuntimeError("SddPipelineOrchestrator is not configured for BacklogService.")

        item = self.get_item(item_id)
        if item.kind == BacklogItemKind.PHASE:
            raise ValueError(
                f"Backlog item '{item.item_id}' is a phase and cannot be launched directly; "
                "split it into child specs or launch its child features."
            )
        if item.status not in {BacklogItemStatus.OPEN, BacklogItemStatus.IN_DISCOVERY}:
            raise InvalidStateTransitionError(
                f"Cannot launch backlog item '{item.item_id}' in status {item.status.value}; "
                "expected OPEN or IN_DISCOVERY."
            )
        if item.task_id:
            existing_task = self._get_linked_task(item.task_id)
            if existing_task is not None and existing_task.status != TaskStatus.CANCELLED:
                raise InvalidStateTransitionError(
                    f"Backlog item '{item.item_id}' is already linked to task "
                    f"'{existing_task.task_id}' ({existing_task.status.value}); "
                    "retry the existing task instead of creating a duplicate."
                )

        parent: BacklogItemRecord | None = None
        if item.parent_id:
            try:
                parent = self._store.get_backlog_item(item.parent_id)
            except BacklogItemNotFoundError:
                parent = None

        context_brief = compose_item_context_brief(item, parent=parent)
        session = None
        if item.discovery_session_id:
            get_session = getattr(self._store, "get_discovery_session", None)
            if (
                not callable(get_session)
                or (session := get_session(item.discovery_session_id)) is None
            ):
                raise InvalidStateTransitionError("Linked Discovery session is missing.")
            if session.status == DiscoveryStatus.DISCARDED and not session.created_task_id:
                session = None
            elif session.status == DiscoveryStatus.CONFIRMED or session.created_task_id:
                raise InvalidStateTransitionError(
                    "Linked Discovery session is already confirmed; "
                    "repair or retry the existing task instead of launching a duplicate."
                )
            elif session.status == DiscoveryStatus.ACTIVE:
                compose_fn = getattr(self._discovery, "compose_session_task_brief", None)
                if callable(compose_fn):
                    context_brief = compose_fn(
                        session,
                        config=config,
                        item=item,
                        parent=parent,
                    )
                else:
                    context_brief = compose_discovery_task_brief(
                        session,
                        item=item,
                        parent=parent,
                    )
        task = self._orchestrator.enqueue_task(
            repo_path=Path(item.repo_path),
            title=item.title,
            config=config,
            context_brief=context_brief,
            pause_after_spec=pause_after_spec,
            depends_on_task_id=depends_on_task_id,
            workflow_name=workflow_name,
            model_preset=model_preset,
            role_overrides=role_overrides,
            origin_item=item,
            origin_session=session,
            allow_confirmed_reuse=False,
            agreement=agreement,
            enable_refuter=enable_refuter,
        )
        updated = self._store.get_backlog_item(item.item_id)
        self._emit_backlog_event(
            item_id=updated.item_id,
            repo_path=updated.repo_path,
            title=updated.title,
            action="launched",
            message=f"Launched backlog item '{updated.title}' as task {task.task_id}.",
        )
        return updated, task

    def preview_contract(
        self, item: BacklogItemRecord, config: FactoryConfig
    ) -> tuple[TaskContract, str]:
        """Draft that launching this item now would freeze, and the revision of its texts."""
        session = None
        if item.discovery_session_id and self._discovery is not None:
            session = self._discovery.get_session(item.discovery_session_id)
        if session is not None and session.status != DiscoveryStatus.ACTIVE:
            session = None
        draft = draft_contract(item.title, None, config, item=item, session=session)
        return draft, source_revision(None, item, session)

    def get_linked_discovery_status(self, session_id: str | None) -> DiscoveryStatus | None:
        """Return the current DiscoveryStatus for a linked session_id, if present."""
        if not session_id:
            return None
        if self._discovery is not None:
            session = self._discovery.get_session(session_id)
            return session.status if session is not None else None
        get_session_fn = getattr(self._store, "get_discovery_session", None)
        if callable(get_session_fn):
            session = get_session_fn(session_id)
            return session.status if session is not None else None
        return None

    def start_discovery_from_item(
        self,
        item_id: str,
        *,
        config: FactoryConfig,
        chat_id: int = 0,
    ) -> tuple[BacklogItemRecord, DiscoverySessionRecord, str]:
        """Start or reuse an ACTIVE Discovery session linked to a backlog item."""
        if self._discovery is None:
            raise RuntimeError("DiscoveryService is not configured for BacklogService.")

        item = self.get_item(item_id)
        if item.discovery_session_id:
            existing = self._discovery.get_session(item.discovery_session_id)
            if existing is not None and (
                existing.status == DiscoveryStatus.CONFIRMED or existing.created_task_id
            ):
                raise InvalidStateTransitionError(
                    f"Backlog item '{item.item_id}' already has confirmed Discovery session "
                    f"'{existing.session_id}'; inspect, retry, or repair the linked task "
                    "instead of starting a new Discovery session."
                )
            if existing is not None and existing.status == DiscoveryStatus.ACTIVE:
                if existing.backlog_item_id != item.item_id:
                    existing = self._discovery.set_session_backlog_item(
                        existing.session_id,
                        item.item_id,
                    )
                if item.status == BacklogItemStatus.OPEN:
                    item = self._store.update_backlog_item(
                        item.item_id,
                        status=BacklogItemStatus.IN_DISCOVERY,
                    )
                last_reply = ""
                for turn in reversed(existing.turns):
                    if turn.role == "assistant":
                        last_reply = turn.content
                        break
                return item, existing, last_reply

        list_sessions_fn = getattr(self._discovery, "list_sessions", None)
        if callable(list_sessions_fn):
            confirmed_sessions = list_sessions_fn(status=DiscoveryStatus.CONFIRMED, limit=1000)
            for sess in confirmed_sessions:
                if sess.backlog_item_id == item.item_id:
                    raise InvalidStateTransitionError(
                        f"Backlog item '{item.item_id}' already has confirmed Discovery session "
                        f"'{sess.session_id}'; inspect, retry, or repair the linked task "
                        "instead of starting a new Discovery session."
                    )

        parent: BacklogItemRecord | None = None
        if item.parent_id:
            try:
                parent = self._store.get_backlog_item(item.parent_id)
            except BacklogItemNotFoundError:
                parent = None

        initial_idea = compose_item_context_brief(item, parent)

        extra_instructions = (
            _PHASE_SPLIT_INSTRUCTIONS if item.kind == BacklogItemKind.PHASE else None
        )
        session, reply = self._discovery.start_session(
            chat_id=chat_id,
            repo_alias=item.repo_alias,
            repo_path=Path(item.repo_path),
            initial_idea=initial_idea,
            config=config,
            allow_multiple_active=True,
            backlog_item_id=item.item_id,
            extra_prompt_instructions=extra_instructions,
        )
        next_status = (
            BacklogItemStatus.IN_DISCOVERY
            if item.status in {BacklogItemStatus.OPEN, BacklogItemStatus.IN_DISCOVERY}
            else item.status
        )
        updated = self._store.update_backlog_item(
            item.item_id,
            status=next_status,
            discovery_session_id=session.session_id,
        )
        self._emit_backlog_event(
            item_id=updated.item_id,
            repo_path=updated.repo_path,
            title=updated.title,
            action="discovery_started",
            message=f"Linked Discovery session {session.session_id} to '{updated.title}'.",
        )
        return updated, session, reply

    def save_discovery_to_backlog(
        self,
        session_id: str,
        *,
        title: str | None = None,
        summary: str | None = None,
        priority: BacklogPriority = BacklogPriority.P2,
        kind: BacklogItemKind = BacklogItemKind.FEATURE,
        parent_id: str | None = None,
    ) -> tuple[BacklogItemRecord, DiscoverySessionRecord]:
        """Save an ACTIVE Discovery session's brief back into a backlog item."""
        if self._discovery is None:
            raise RuntimeError("DiscoveryService is not configured for BacklogService.")

        session = self._discovery.get_session(session_id)
        if session is None:
            raise LookupError(f"Discovery session '{session_id}' not found.")
        if session.status != DiscoveryStatus.ACTIVE:
            raise InvalidStateTransitionError(
                f"Discovery session '{session_id}' is {session.status.value}, not ACTIVE."
            )

        if session.latest_brief and session.latest_brief.strip():
            details_md = session.latest_brief.strip()
        else:
            assistant_turns = [
                turn.content.strip()
                for turn in session.turns
                if turn.role == "assistant" and turn.content.strip()
            ]
            details_md = assistant_turns[-1] if assistant_turns else session.initial_idea.strip()

        existing = (
            self._store.get_backlog_item(session.backlog_item_id)
            if session.backlog_item_id
            else None
        )
        resolved_title = (
            title.strip()
            if title is not None and title.strip()
            else existing.title
            if existing is not None
            else extract_title_from_brief(session.initial_idea, session.latest_brief)
        )
        resolved_summary = summary.strip() if summary is not None else (
            existing.summary if existing is not None else ""
        )
        if existing is None:
            parent_id = parent_id.strip() if parent_id is not None else None
            parent_id = parent_id or None
            self._validate_hierarchy(
                item_id=None, repo_alias=session.repo_alias, kind=kind, parent_id=parent_id
            )
            if not session.repo_alias.strip() or not resolved_title.strip():
                raise ValueError("Repository alias and backlog title must not be empty.")
        item, linked_session = self._store.save_discovery_backlog(
            session,
            existing=existing,
            new_item_id=f"bl-{uuid.uuid4().hex[:10]}",
            title=resolved_title,
            summary=resolved_summary,
            details_md=details_md,
            kind=kind,
            parent_id=parent_id,
            priority=priority,
        )
        if existing is None:
            self._emit_backlog_event(
                item_id=item.item_id,
                repo_path=item.repo_path,
                title=item.title,
                action="created",
                message=f"Created backlog {item.kind.value} '{item.title}'.",
            )
        else:
            self._emit_backlog_event(
                item_id=item.item_id,
                repo_path=item.repo_path,
                title=item.title,
                action="saved_from_discovery",
                message=f"Saved Discovery brief into '{item.title}'.",
            )
        return item, linked_session

    def apply_discovery_split(
        self,
        session_id: str,
        *,
        proposals: Sequence[BacklogSplitProposal] | None = None,
        phase_item_id: str | None = None,
    ) -> tuple[BacklogItemRecord, tuple[BacklogItemRecord, ...]]:
        """Divide a phase into its specs, or a single item into siblings that replace it."""
        if self._discovery is None:
            raise RuntimeError("DiscoveryService is not configured for BacklogService.")

        session = self._discovery.get_session(session_id)
        if session is None:
            raise LookupError(f"Discovery session '{session_id}' not found.")

        resolved_proposals = tuple(proposals) if proposals is not None else session.latest_split
        if not resolved_proposals:
            raise ValueError("No split proposals available to apply.")

        target_phase_id = phase_item_id or session.backlog_item_id
        if not target_phase_id:
            raise ValueError(
                "A target phase_item_id (or phase-linked Discovery session) is required."
            )

        origin = self.get_item(target_phase_id)
        is_phase = origin.kind == BacklogItemKind.PHASE
        if not is_phase and origin.item_id != session.backlog_item_id:
            raise ValueError(
                f"Target item '{origin.item_id}' must have kind 'phase', "
                f"got '{origin.kind.value}'."
            )
        if origin.repo_alias != session.repo_alias:
            raise ValueError(
                f"Target phase repo '{origin.repo_alias}' does not match session repo "
                f"'{session.repo_alias}'."
            )
        titles = [" ".join(proposal.title.split()) for proposal in resolved_proposals]
        if not all(titles) or len({title.casefold() for title in titles}) != len(titles):
            raise ValueError("Cada parte de la división necesita un título propio.")

        # Repeating a split names the same parts, so the store does not create them again.
        seeds = (json.dumps([origin.item_id, session_id, title]).encode() for title in titles)
        ids = [f"bl-{hashlib.sha256(seed).hexdigest()[:10]}" for seed in seeds]
        if session.status == DiscoveryStatus.DISCARDED:
            raise InvalidStateTransitionError("Esta conversación está descartada.")
        texts = divide(origin, session, resolved_proposals)
        return self._store.split_backlog_item(
            origin,
            [
                BacklogItemRecord(
                    item_id=item_id,
                    repo_alias=origin.repo_alias,
                    repo_path=origin.repo_path,
                    # Parts of a single feature are its siblings. The hierarchy has one level.
                    parent_id=origin.item_id if is_phase else origin.parent_id,
                    kind=BacklogItemKind.FEATURE,
                    title=title,
                    summary=proposal.summary.strip(),
                    details_md=text,
                    priority=proposal.priority,
                    status=BacklogItemStatus.OPEN,
                    position=0,
                    discovery_session_id=None,
                    task_id=None,
                    source_key=None,
                    created_at="",
                    updated_at="",
                    origin_key=origin.origin_key or origin.source_key or origin.item_id,
                )
                for item_id, title, text, proposal in zip(
                    ids, titles, texts, resolved_proposals, strict=True
                )
            ],
            session=session,
        )

    def _resolve_repo_markdown_path(
        self,
        repo_path: Path | str,
        file_path: Path | str | None,
    ) -> Path:
        resolved_repo = Path(_resolve_repo_path_str(repo_path))
        if file_path is None:
            candidate = (resolved_repo / "docs" / "brain" / "backlog.md").resolve()
        else:
            raw_path = Path(file_path)
            if not str(raw_path).strip():
                raise ValueError("file_path must not be empty.")
            candidate = (
                raw_path if raw_path.is_absolute() else (resolved_repo / raw_path)
            ).resolve()
        if not candidate.is_relative_to(resolved_repo):
            raise ValueError(
                f"Path '{candidate}' is outside repository root '{resolved_repo}'."
            )
        return candidate

    def import_from_markdown(
        self,
        repo_alias: str,
        repo_path: Path | str,
        *,
        file_path: Path | str | None = None,
    ) -> BacklogImportReport:
        """Read-only, idempotent import from docs/brain/backlog.md (or repo-local file)."""
        cleaned_alias = repo_alias.strip()
        if not cleaned_alias:
            raise ValueError("repo_alias must not be empty.")
        resolved_repo = Path(_resolve_repo_path_str(repo_path))
        resolved_repo_str = str(resolved_repo)
        target_file = self._resolve_repo_markdown_path(resolved_repo, file_path)
        if not target_file.is_file():
            raise FileNotFoundError(f"Backlog markdown file not found: '{target_file}'.")

        for existing_item in self._store.list_backlog_items(
            repo_alias=cleaned_alias,
            include_archived=True,
        ):
            if _resolve_repo_path_str(existing_item.repo_path) != resolved_repo_str:
                raise ValueError(
                    f"Repository identity conflict for alias '{cleaned_alias}': "
                    f"existing backlog items belong to '{existing_item.repo_path}', "
                    f"not '{resolved_repo_str}'."
                )

        text = target_file.read_text(encoding="utf-8")
        entries = parse_backlog_markdown(text)

        # Index existing items for this physical repo_path across aliases so alias resolution
        # updates (e.g. directory basename -> configured alias) never duplicate historical items.
        by_repo_path_and_key: dict[str, BacklogItemRecord] = {}
        for candidate in sorted(
            self._store.list_backlog_items(include_archived=True),
            key=lambda it: (
                0 if it.repo_alias == cleaned_alias else 1,
                0 if (it.task_id or it.discovery_session_id) else 1,
                it.created_at,
                it.item_id,
            ),
        ):
            if (
                candidate.source_key
                and _resolve_repo_path_str(candidate.repo_path) == resolved_repo_str
            ):
                by_repo_path_and_key.setdefault(candidate.source_key, candidate)

        phase_map: dict[str, str] = {}
        changed_items: list[BacklogItemRecord] = []
        conflicts: list[BacklogImportConflict] = []
        created_count = 0
        updated_count = 0
        skipped_count = 0

        for entry in entries:
            existing = self._store.find_backlog_item_by_source_key(
                cleaned_alias,
                entry.source_key,
            )
            if existing is None:
                existing = by_repo_path_and_key.get(entry.source_key)
            if existing is not None:
                if _resolve_repo_path_str(existing.repo_path) != resolved_repo_str:
                    raise ValueError(
                        f"Repository identity conflict for alias '{cleaned_alias}': "
                        f"item '{existing.item_id}' belongs to '{existing.repo_path}', "
                        f"not '{resolved_repo_str}'."
                    )
                if existing.kind == BacklogItemKind.PHASE:
                    phase_map[entry.source_key] = existing.item_id

                target_parent_id: str | None = None
                if existing.kind == BacklogItemKind.FEATURE and entry.parent_source_key is not None:
                    target_parent_id = phase_map.get(entry.parent_source_key)
                    if target_parent_id is None:
                        parent_item = self._store.find_backlog_item_by_source_key(
                            cleaned_alias,
                            entry.parent_source_key,
                        )
                        if parent_item is None:
                            parent_item = by_repo_path_and_key.get(entry.parent_source_key)
                        if parent_item is not None and parent_item.kind == BacklogItemKind.PHASE:
                            target_parent_id = parent_item.item_id
                            phase_map[entry.parent_source_key] = parent_item.item_id

                next_parent_id: str | None | _UnsetType = (
                    target_parent_id
                    if existing.kind == BacklogItemKind.FEATURE
                    else UNSET
                )
                if (
                    not isinstance(next_parent_id, _UnsetType)
                    and next_parent_id != existing.parent_id
                ):
                    self._validate_hierarchy(
                        item_id=existing.item_id,
                        repo_alias=cleaned_alias,
                        kind=existing.kind,
                        parent_id=next_parent_id,
                    )

                result = self._store.update_backlog_item_from_import(
                    existing.item_id,
                    expected_repo_path=resolved_repo_str,
                    repo_alias=cleaned_alias,
                    title=entry.title,
                    details_md=entry.details_md,
                    priority=entry.priority,
                    parent_id=next_parent_id,
                    status=entry.status,
                )
                updated_item = result.item
                by_repo_path_and_key[entry.source_key] = updated_item
                if result.conflict_fields:
                    conflicts.append(
                        BacklogImportConflict(
                            item_id=updated_item.item_id,
                            source_key=updated_item.source_key or entry.source_key,
                            title=updated_item.title,
                            fields=result.conflict_fields,
                        )
                    )
                if not result.changed:
                    skipped_count += 1
                    continue

                self._emit_backlog_event(
                    item_id=updated_item.item_id,
                    repo_path=updated_item.repo_path,
                    title=updated_item.title,
                    action="updated",
                    message=f"Updated backlog item '{updated_item.title}'.",
                    task_status=(
                        TaskStatus.COMPLETED
                        if updated_item.status == BacklogItemStatus.DONE
                        else TaskStatus.QUEUED
                    ),
                )
                updated_count += 1
                changed_items.append(updated_item)
                continue

            parent_id: str | None = None
            if entry.parent_source_key is not None:
                parent_id = phase_map.get(entry.parent_source_key)

            created = self.create_item(
                repo_alias=cleaned_alias,
                repo_path=resolved_repo,
                title=entry.title,
                kind=entry.kind,
                parent_id=parent_id,
                summary=entry.summary,
                details_md=entry.details_md,
                priority=entry.priority,
                status=entry.status,
                position=entry.position,
                source_key=entry.source_key,
                import_base_title=entry.title,
                import_base_details_md=entry.details_md,
                import_base_priority=entry.priority,
            )
            created_count += 1
            changed_items.append(created)
            if created.kind == BacklogItemKind.PHASE:
                phase_map[entry.source_key] = created.item_id

        # Consolidate any remaining items for this physical repo_path still stored under a
        # historical alias so parent_id hierarchy and export_to_markdown never stay split.
        all_items_after = self._store.list_backlog_items(include_archived=True)
        existing_keys_under_alias = {
            item.source_key
            for item in all_items_after
            if item.repo_alias == cleaned_alias and item.source_key is not None
        }
        remaining_other_alias = [
            item
            for item in all_items_after
            if item.repo_alias != cleaned_alias
            and _resolve_repo_path_str(item.repo_path) == resolved_repo_str
        ]
        remaining_other_alias.sort(
            key=lambda it: (
                0 if it.kind == BacklogItemKind.PHASE else 1,
                it.created_at,
                it.item_id,
            )
        )
        for leftover in remaining_other_alias:
            if (
                leftover.source_key is not None
                and leftover.source_key in existing_keys_under_alias
            ):
                continue
            self._store.update_backlog_item_from_import(
                leftover.item_id,
                expected_repo_path=resolved_repo_str,
                repo_alias=cleaned_alias,
            )
            if leftover.source_key is not None:
                existing_keys_under_alias.add(leftover.source_key)

        return BacklogImportReport(
            repo_alias=cleaned_alias,
            file_path=str(target_file),
            scanned=len(entries),
            created=created_count,
            skipped_existing=skipped_count,
            items=tuple(changed_items),
            updated=updated_count,
            conflicts=tuple(conflicts),
            conflicted=len(conflicts),
        )

    def export_to_markdown(
        self,
        repo_alias: str,
        repo_path: Path | str,
        *,
        file_path: Path | str | None = None,
        include_archived: bool = False,
    ) -> Path:
        """Explicitly export repository backlog to docs/brain/backlog.md with stable keys."""
        cleaned_alias = repo_alias.strip()
        if not cleaned_alias:
            raise ValueError("repo_alias must not be empty.")
        resolved_repo = Path(_resolve_repo_path_str(repo_path))
        resolved_repo_str = str(resolved_repo)
        target_file = self._resolve_repo_markdown_path(resolved_repo, file_path)

        all_repo_items = self._store.list_backlog_items(
            repo_alias=cleaned_alias,
            include_archived=True,
        )
        for existing_item in all_repo_items:
            if _resolve_repo_path_str(existing_item.repo_path) != resolved_repo_str:
                raise ValueError(
                    f"Repository identity conflict for alias '{cleaned_alias}': "
                    f"existing backlog items belong to '{existing_item.repo_path}', "
                    f"not '{resolved_repo_str}'."
                )

        path_items = [
            item
            for item in self._store.list_backlog_items(include_archived=True)
            if _resolve_repo_path_str(item.repo_path) == resolved_repo_str
        ]
        path_aliases = sorted({item.repo_alias for item in path_items})
        if len(path_aliases) > 1:
            raise ValueError(
                f"Ambiguous backlog export for repository '{resolved_repo_str}': "
                f"items exist under multiple aliases ({', '.join(path_aliases)}). "
                "Run 'factory backlog import' first to consolidate aliases."
            )

        effective_alias = cleaned_alias
        if not all_repo_items and len(path_aliases) == 1:
            effective_alias = path_aliases[0]
            all_repo_items = path_items

        used_keys = {item.source_key for item in all_repo_items if item.source_key}

        items_to_render = self.list_items(
            repo_alias=effective_alias,
            include_archived=include_archived,
        )
        normalized_items: list[BacklogItemRecord] = []
        for item in items_to_render:
            if item.source_key:
                normalized_items.append(item)
                continue
            prefix = "phase" if item.kind == BacklogItemKind.PHASE else ""
            base_key = slugify_source_key(item.title, prefix=prefix)
            candidate = base_key
            suffix = 2
            while candidate in used_keys:
                candidate = f"{base_key}-{suffix}"
                suffix += 1
            used_keys.add(candidate)
            updated = self._store.update_backlog_item(item.item_id, source_key=candidate)
            normalized_items.append(updated)

        rendered = render_backlog_markdown(normalized_items, repo_alias=cleaned_alias)
        target_file.parent.mkdir(parents=True, exist_ok=True)
        target_file.write_text(rendered, encoding="utf-8")
        return target_file
