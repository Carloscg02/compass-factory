"""Pure domain bidirectional Telegram governance service."""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from compass_factory.core.discovery import DiscoveryService
from compass_factory.core.fsm import InvalidStateTransitionError
from compass_factory.core.models import (
    FactoryConfig,
    TaskRecord,
    TaskStatus,
    TelegramInlineButton,
    TelegramPollSummary,
    TelegramUpdate,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.ports.task_store import TaskStorePort
from compass_factory.ports.telegram import TelegramApiError, TelegramClientPort

_NO_KEYBOARD: tuple[tuple[TelegramInlineButton, ...], ...] = ()


def _discovery_keyboard(session_id: str) -> tuple[tuple[TelegramInlineButton, ...], ...]:
    """Build the 2-row inline keyboard for an active Discovery session."""
    return (
        (
            TelegramInlineButton(text="🚀 Lanzar", callback_data=f"disc_launch:{session_id}"),
            TelegramInlineButton(
                text="⏸️ Lanzar + pausa Spec",
                callback_data=f"disc_launch_pause:{session_id}",
            ),
        ),
        (TelegramInlineButton(text="🗑️ Descartar", callback_data=f"disc_discard:{session_id}"),),
    )


def _format_task_launched(task: TaskRecord) -> str:
    """Format a compact confirmation message when a Discovery session enqueues a task."""
    repo_name = Path(task.repo_path).name or task.repo_path
    pause_label = "Sí (pausa tras spec)" if task.pause_after_spec else "No"
    return "\n".join(
        [
            f"🚀 Encolada: {task.task_id} ({repo_name})",
            f"📌 {task.title}",
            f"⏸️ Pausa tras spec: {pause_label}",
        ]
    )


class TelegramBotService:
    """Fail-closed bidirectional command and callback handler over TelegramClientPort."""

    def __init__(
        self,
        *,
        client: TelegramClientPort,
        store: TaskStorePort,
        orchestrator: SddPipelineOrchestrator,
        config_resolver: Callable[[Path], FactoryConfig],
        allowed_chat_ids: Sequence[int],
        repo_aliases: Mapping[str, Path] | None = None,
        default_repo: Path | None = None,
        poll_timeout_sec: int = 20,
        discovery_service: DiscoveryService | None = None,
    ) -> None:
        cleaned_ids = frozenset(int(chat_id) for chat_id in allowed_chat_ids)
        if not cleaned_ids:
            raise ValueError("allowed_chat_ids must not be empty (fail-closed).")
        self._client = client
        self._store = store
        self._orchestrator = orchestrator
        self._config_resolver = config_resolver
        self._allowed_chat_ids = cleaned_ids
        self._repo_aliases: dict[str, Path] = {
            str(alias): Path(path) for alias, path in (repo_aliases or {}).items()
        }
        self._default_repo = Path(default_repo) if default_repo is not None else None
        self._poll_timeout_sec = poll_timeout_sec
        self._discovery_service = discovery_service
        self._pending_feedback: dict[int, str] = {}

    def _resolve_task_config(self, task_id: str) -> FactoryConfig | None:
        task = self._store.get_task(task_id)
        if task is None:
            return None
        return self._config_resolver(Path(task.repo_path))

    def _safe_answer_callback(self, callback_query_id: str, text: str | None = None) -> None:
        try:
            self._client.answer_callback_query(callback_query_id, text=text)
        except TelegramApiError:
            pass

    def _format_help(self) -> str:
        aliases = ", ".join(sorted(self._repo_aliases)) or "(none)"
        default_line = str(self._default_repo) if self._default_repo is not None else "(none)"
        lines = [
            "Compass Factory Bot Commands:",
            "/status [limit] - List recent tasks",
            "/logs <task_id> - Show task details and step runs",
            "/run <alias> [--depends-on <task_id>] <title> - Enqueue a new task",
        ]
        if self._discovery_service is not None:
            lines.extend(
                [
                    "/new <alias> <idea> - Start a read-only pre-spec discovery session",
                    "/discover <alias> <idea> - Alias for /new",
                    "/confirm [--pause-after-spec] - Launch active discovery session",
                    "/discard - Discard active discovery session",
                ]
            )
        lines.extend(
            [
                "/approve <task_id> [note] - Approve awaiting task",
                "/decide <task_id> <option_num> - Select pending decision option",
                "/feedback <task_id> <message> - Request changes on awaiting task",
                "/cancel <task_id> [reason] - Cancel a task",
                "/abort - Cancel pending interactive feedback",
                f"Repo aliases: {aliases}",
                f"Default repo: {default_line}",
            ]
        )
        return "\n".join(lines)

    def _cmd_status(self, arg: str) -> str:
        limit = 10
        if arg:
            try:
                limit = int(arg)
            except ValueError as exc:
                raise ValueError("Usage: /status [limit]") from exc
            limit = max(1, min(limit, 50))
        tasks = self._store.list_tasks(limit=limit)
        if not tasks:
            return "No tasks found."
        lines = ["Recent Tasks:"]
        for task in tasks:
            line = (
                f"- {task.task_id} [{task.status.value}] stage={task.current_stage} "
                f"cost=${task.total_cost_usd:.4f}"
            )
            if task.depends_on_task_id:
                line += f" depends_on={task.depends_on_task_id}"
            line += f" | {task.title}"
            if task.pr_url:
                line += f" (PR: {task.pr_url})"
            lines.append(line)
        return "\n".join(lines)

    def _cmd_logs(self, arg: str) -> str:
        task_id = arg.strip()
        if not task_id:
            raise ValueError("Usage: /logs <task_id>")
        task = self._store.get_task(task_id)
        if task is None:
            raise LookupError(f"Task '{task_id}' not found.")
        steps = self._store.list_step_runs(task_id)[-10:]
        lines = [
            f"Task {task.task_id}: {task.title}",
            f"Status: {task.status.value} | Stage: {task.current_stage} | "
            f"Cost: ${task.total_cost_usd:.4f}",
        ]
        if task.pr_url:
            lines.append(f"PR: {task.pr_url}")
        if task.depends_on_task_id:
            lines.append(f"Depends on: {task.depends_on_task_id}")
        if task.error:
            lines.append(f"Error: {task.error}")
        if not steps:
            lines.append("No step runs recorded.")
        else:
            lines.append("Recent Steps:")
            for step in steps:
                detail = step.summary or step.error or "-"
                lines.append(
                    f"  #{step.attempt} {step.stage_id} ({step.runner or '-'}) "
                    f"-> {step.status}: {detail}"
                )
        return "\n".join(lines)

    def _resolve_repo_target(
        self,
        arg: str,
        *,
        cmd_name: str,
        body_label: str,
    ) -> tuple[str, Path, str]:
        """Resolve repository alias and body text with fail-closed path-traversal guard."""
        raw = arg.strip()
        if not raw:
            raise ValueError(f"Usage: {cmd_name} <repo_alias> <{body_label}>")
        parts = raw.split(None, 1)
        first = parts[0]

        if first in self._repo_aliases:
            if len(parts) < 2 or not parts[1].strip():
                raise ValueError(
                    f"Missing {body_label}. Usage: {cmd_name} {first} <{body_label}>"
                )
            return first, self._repo_aliases[first], parts[1].strip()
        if first == "default" and self._default_repo is not None:
            if len(parts) < 2 or not parts[1].strip():
                raise ValueError(
                    f"Missing {body_label}. Usage: {cmd_name} default <{body_label}>"
                )
            return "default", self._default_repo, parts[1].strip()
        if first.startswith(("/", "./", "../", "~")) or ".." in first:
            raise ValueError(
                "Arbitrary filesystem paths are not allowed. Use a configured repo alias."
            )
        if self._default_repo is not None:
            return "default", self._default_repo, raw
        valid = ", ".join(sorted(self._repo_aliases)) or "(none)"
        raise ValueError(f"Unknown repo alias '{first}'. Valid aliases: {valid}")

    @staticmethod
    def _extract_depends_on_flag(raw_arg: str) -> tuple[str | None, str]:
        """Extract `--depends-on <task_id>` from anywhere before/after the repo alias."""
        tokens = raw_arg.split()
        depends_on: str | None = None
        remaining: list[str] = []
        idx = 0
        while idx < len(tokens):
            token = tokens[idx]
            if token == "--depends-on":
                if idx + 1 >= len(tokens) or not tokens[idx + 1].strip():
                    raise ValueError(
                        "Missing value for --depends-on. "
                        "Usage: /run <alias> [--depends-on <task_id>] <title>"
                    )
                depends_on = tokens[idx + 1].strip()
                idx += 2
                continue
            if token.startswith("--depends-on="):
                val = token.split("=", 1)[1].strip()
                if not val:
                    raise ValueError(
                        "Missing value for --depends-on. "
                        "Usage: /run <alias> [--depends-on <task_id>] <title>"
                    )
                depends_on = val
                idx += 1
                continue
            remaining.append(token)
            idx += 1
        return depends_on, " ".join(remaining)

    def _cmd_run(self, arg: str) -> str:
        depends_on_task_id, cleaned_arg = self._extract_depends_on_flag(arg)
        _alias, target_repo, title = self._resolve_repo_target(
            cleaned_arg,
            cmd_name="/run",
            body_label="title",
        )
        cfg = self._config_resolver(target_repo)
        created = self._orchestrator.enqueue_task(
            repo_path=target_repo,
            title=title,
            config=cfg,
            depends_on_task_id=depends_on_task_id,
        )
        dep_note = (
            f" (depends_on={created.depends_on_task_id})"
            if created.depends_on_task_id
            else ""
        )
        return (
            f"Enqueued {created.task_id} [{created.status.value}] "
            f"on {target_repo.name}{dep_note}: {created.title}"
        )

    def _require_discovery(self) -> DiscoveryService:
        if self._discovery_service is None:
            raise ValueError("Discovery service is not configured.")
        return self._discovery_service

    def _cmd_new(
        self,
        chat_id: int,
        arg: str,
        *,
        cmd_name: str = "/new",
    ) -> tuple[str, tuple[tuple[TelegramInlineButton, ...], ...]]:
        discovery = self._require_discovery()
        repo_alias, target_repo, idea = self._resolve_repo_target(
            arg,
            cmd_name=cmd_name,
            body_label="idea",
        )
        cfg = self._config_resolver(target_repo)
        session, reply = discovery.start_session(
            chat_id=chat_id,
            repo_alias=repo_alias,
            repo_path=target_repo,
            initial_idea=idea,
            config=cfg,
        )
        msg = f"🔎 Discovery ({session.session_id} | {session.repo_alias}):\n\n{reply}"
        return msg, _discovery_keyboard(session.session_id)

    def _cmd_confirm(self, chat_id: int, arg: str) -> str:
        discovery = self._require_discovery()
        cleaned = arg.strip()
        pause_after_spec = False
        if cleaned:
            if cleaned == "--pause-after-spec":
                pause_after_spec = True
            else:
                raise ValueError("Usage: /confirm [--pause-after-spec]")

        session = discovery.get_active_session(chat_id)
        if session is None:
            raise LookupError("No active Discovery session for this chat.")
        cfg = self._config_resolver(Path(session.repo_path))
        _confirmed, task = discovery.confirm_session(
            session_id=session.session_id,
            config=cfg,
            pause_after_spec=pause_after_spec,
        )
        return _format_task_launched(task)

    def _cmd_discard(self, chat_id: int) -> str:
        discovery = self._require_discovery()
        session = discovery.get_active_session(chat_id)
        if session is None:
            raise LookupError("No active Discovery session for this chat.")
        discarded = discovery.discard_session(session.session_id)
        return f"🗑️ Discovery session {discarded.session_id} discarded."

    def _cmd_approve(self, arg: str) -> str:
        parts = arg.strip().split(None, 1)
        if not parts:
            raise ValueError("Usage: /approve <task_id> [note]")
        task_id = parts[0]
        note = parts[1] if len(parts) > 1 else None
        cfg = self._resolve_task_config(task_id)
        updated = self._orchestrator.approve_task(task_id, note=note, config=cfg)
        msg = (
            f"✅ Task {updated.task_id} -> {updated.status.value} "
            f"(stage: {updated.current_stage})"
        )
        if updated.pr_url:
            msg += f"\nPR: {updated.pr_url}"
        return msg

    def _cmd_feedback(self, arg: str) -> str:
        parts = arg.strip().split(None, 1)
        if len(parts) < 2 or not parts[1].strip():
            raise ValueError("Usage: /feedback <task_id> <message>")
        task_id, message = parts[0], parts[1].strip()
        cfg = self._resolve_task_config(task_id)
        updated = self._orchestrator.feedback_task(task_id, message, config=cfg)
        return (
            f"💬 Feedback queued for {updated.task_id} -> "
            f"stage '{updated.current_stage}' ({updated.status.value})."
        )

    def _cmd_decide(self, arg: str) -> str:
        parts = arg.strip().split()
        if len(parts) != 2:
            raise ValueError("Usage: /decide <task_id> <option_num>")
        task_id, raw_option = parts[0], parts[1]
        try:
            option_num = int(raw_option)
        except ValueError as exc:
            raise ValueError("Usage: /decide <task_id> <option_num>") from exc
        cfg = self._resolve_task_config(task_id)
        updated = self._orchestrator.choose_decision_option(task_id, option_num, config=cfg)
        return (
            f"🎯 Decision option {option_num} queued for {updated.task_id} -> "
            f"stage '{updated.current_stage}' ({updated.status.value})."
        )

    def _cmd_cancel(self, arg: str) -> str:
        parts = arg.strip().split(None, 1)
        if not parts:
            raise ValueError("Usage: /cancel <task_id> [reason]")
        task_id = parts[0]
        reason = parts[1] if len(parts) > 1 else None
        cancelled = self._orchestrator.cancel_task(task_id, reason=reason)
        return f"🛑 Task {cancelled.task_id} -> {cancelled.status.value} ({cancelled.error or ''})"

    def _dispatch_command(
        self,
        chat_id: int,
        text: str,
    ) -> tuple[str, tuple[tuple[TelegramInlineButton, ...], ...]]:
        parts = text.split(None, 1)
        cmd = parts[0].split("@", 1)[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""

        if cmd in {"/start", "/help"}:
            return self._format_help(), _NO_KEYBOARD
        if cmd == "/status":
            return self._cmd_status(arg), _NO_KEYBOARD
        if cmd == "/logs":
            return self._cmd_logs(arg), _NO_KEYBOARD
        if cmd == "/run":
            return self._cmd_run(arg), _NO_KEYBOARD
        if cmd in {"/new", "/discover"}:
            return self._cmd_new(chat_id, arg, cmd_name=cmd)
        if cmd == "/confirm":
            return self._cmd_confirm(chat_id, arg), _NO_KEYBOARD
        if cmd == "/discard":
            return self._cmd_discard(chat_id), _NO_KEYBOARD
        if cmd == "/approve":
            return self._cmd_approve(arg), _NO_KEYBOARD
        if cmd == "/decide":
            return self._cmd_decide(arg), _NO_KEYBOARD
        if cmd == "/feedback":
            return self._cmd_feedback(arg), _NO_KEYBOARD
        if cmd == "/cancel":
            return self._cmd_cancel(arg), _NO_KEYBOARD
        if cmd == "/abort":
            removed = self._pending_feedback.pop(chat_id, None)
            msg = "Pending feedback aborted." if removed else "No pending feedback to abort."
            return msg, _NO_KEYBOARD
        return f"Unknown command '{cmd}'. Send /help for usage.", _NO_KEYBOARD

    def _process_callback(self, update: TelegramUpdate) -> None:
        callback_id = update.callback_query_id or ""
        raw_data = (update.callback_data or "").strip()
        if ":" not in raw_data:
            raise ValueError(f"Invalid callback payload '{raw_data}'.")
        action, item_id = raw_data.split(":", 1)
        item_id = item_id.strip()
        if not item_id:
            raise ValueError(f"Missing target id in callback payload '{raw_data}'.")

        if action in {"disc_launch", "disc_launch_pause", "disc_discard"}:
            discovery = self._require_discovery()
            session = discovery.get_session(item_id)
            if session is None:
                raise LookupError(f"Discovery session '{item_id}' not found.")
            if session.chat_id != update.chat_id:
                raise PermissionError("Discovery session belongs to another chat.")
            if action == "disc_discard":
                discarded = discovery.discard_session(session.session_id)
                self._safe_answer_callback(callback_id, f"Discarded {discarded.session_id}")
                self._client.send_message(
                    update.chat_id,
                    f"🗑️ Discovery session {discarded.session_id} discarded.",
                )
                return

            pause_after_spec = action == "disc_launch_pause"
            cfg = self._config_resolver(Path(session.repo_path))
            _confirmed, task = discovery.confirm_session(
                session_id=session.session_id,
                config=cfg,
                pause_after_spec=pause_after_spec,
            )
            self._safe_answer_callback(callback_id, f"Launched {task.task_id}")
            self._client.send_message(update.chat_id, _format_task_launched(task))
            return

        if action == "decide":
            subparts = item_id.split(":", 1)
            if len(subparts) != 2 or not subparts[1].strip():
                raise ValueError(f"Invalid decide callback payload '{raw_data}'.")
            try:
                option_num = int(subparts[0].strip())
            except ValueError as exc:
                raise ValueError(f"Invalid option index in callback '{raw_data}'.") from exc
            target_task_id = subparts[1].strip()
            cfg = self._resolve_task_config(target_task_id)
            updated = self._orchestrator.choose_decision_option(
                target_task_id, option_num, config=cfg
            )
            self._safe_answer_callback(
                callback_id, f"Selected option {option_num} for {target_task_id}"
            )
            self._client.send_message(
                update.chat_id,
                f"🎯 Decision option {option_num} queued for {updated.task_id} -> "
                f"stage '{updated.current_stage}' ({updated.status.value}).",
            )
            return

        task_id = item_id
        if action == "approve":
            cfg = self._resolve_task_config(task_id)
            updated = self._orchestrator.approve_task(task_id, config=cfg)
            self._safe_answer_callback(callback_id, f"Approved {task_id}")
            msg = (
                f"✅ Task {updated.task_id} -> {updated.status.value} "
                f"(stage: {updated.current_stage})"
            )
            if updated.pr_url:
                msg += f"\nPR: {updated.pr_url}"
            self._client.send_message(update.chat_id, msg)
            return

        if action == "cancel":
            cancelled = self._orchestrator.cancel_task(task_id)
            self._safe_answer_callback(callback_id, f"Cancelled {task_id}")
            self._client.send_message(
                update.chat_id, f"🛑 Task {cancelled.task_id} -> {cancelled.status.value}."
            )
            return

        if action == "feedback":
            task = self._store.get_task(task_id)
            if task is None:
                raise LookupError(f"Task '{task_id}' not found.")
            if task.status != TaskStatus.AWAITING_APPROVAL:
                raise InvalidStateTransitionError(
                    f"Task '{task_id}' cannot receive feedback from status {task.status.value}."
                )
            self._pending_feedback[update.chat_id] = task_id
            self._safe_answer_callback(callback_id, f"Send feedback for {task_id}")
            self._client.send_message(
                update.chat_id,
                f"💬 Reply with feedback for {task_id} (or send /abort to cancel):",
            )
            return

        raise ValueError(f"Unsupported callback action '{action}'.")

    def poll_once(self, *, offset: int | None = None) -> TelegramPollSummary:
        """Fetch and process a single batch of Telegram updates."""
        try:
            updates = self._client.get_updates(
                offset=offset,
                timeout_sec=self._poll_timeout_sec,
            )
        except Exception:
            return TelegramPollSummary(cycles=1, errors=1)

        updates_processed = 0
        commands_executed = 0
        callbacks_executed = 0
        unauthorized_ignored = 0
        errors = 0
        last_update_id: int | None = None

        for update in updates:
            updates_processed += 1
            if last_update_id is None or update.update_id > last_update_id:
                last_update_id = update.update_id

            if update.chat_id not in self._allowed_chat_ids:
                unauthorized_ignored += 1
                continue

            if update.callback_query_id is not None:
                try:
                    self._process_callback(update)
                    callbacks_executed += 1
                except Exception as exc:
                    errors += 1
                    self._safe_answer_callback(update.callback_query_id, "Action failed")
                    try:
                        self._client.send_message(update.chat_id, f"Error: {exc}")
                    except TelegramApiError:
                        pass
                continue

            if update.text is not None:
                text = update.text.strip()
                if not text:
                    continue
                if text.startswith("/"):
                    try:
                        reply, keyboard = self._dispatch_command(update.chat_id, text)
                        self._client.send_message(
                            update.chat_id,
                            reply,
                            inline_keyboard=keyboard,
                        )
                        commands_executed += 1
                    except Exception as exc:
                        errors += 1
                        try:
                            self._client.send_message(update.chat_id, f"Error: {exc}")
                        except TelegramApiError:
                            pass
                elif update.chat_id in self._pending_feedback:
                    task_id = self._pending_feedback.pop(update.chat_id)
                    try:
                        cfg = self._resolve_task_config(task_id)
                        updated = self._orchestrator.feedback_task(task_id, text, config=cfg)
                        self._client.send_message(
                            update.chat_id,
                            f"💬 Feedback queued for {updated.task_id} -> "
                            f"stage '{updated.current_stage}' ({updated.status.value}).",
                        )
                        commands_executed += 1
                    except Exception as exc:
                        errors += 1
                        try:
                            self._client.send_message(update.chat_id, f"Error: {exc}")
                        except TelegramApiError:
                            pass
                elif self._discovery_service is not None:
                    active_session = self._discovery_service.get_active_session(update.chat_id)
                    if active_session is not None:
                        try:
                            cfg = self._config_resolver(Path(active_session.repo_path))
                            session, reply = self._discovery_service.reply_session(
                                chat_id=update.chat_id,
                                message=text,
                                config=cfg,
                            )
                            self._client.send_message(
                                update.chat_id,
                                f"🔎 Discovery ({session.session_id}):\n\n{reply}",
                                inline_keyboard=_discovery_keyboard(session.session_id),
                            )
                            commands_executed += 1
                        except Exception as exc:
                            errors += 1
                            try:
                                self._client.send_message(update.chat_id, f"Error: {exc}")
                            except TelegramApiError:
                                pass

        return TelegramPollSummary(
            cycles=1,
            updates_processed=updates_processed,
            commands_executed=commands_executed,
            callbacks_executed=callbacks_executed,
            unauthorized_ignored=unauthorized_ignored,
            errors=errors,
            last_update_id=last_update_id,
        )

    def run_loop(
        self,
        *,
        max_cycles: int | None = None,
        error_backoff_sec: float = 2.0,
        stop_requested: Callable[[], bool] | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> TelegramPollSummary:
        """Continuously long-poll Telegram updates until stopped or max_cycles reached."""
        cycles = 0
        updates_processed = 0
        commands_executed = 0
        callbacks_executed = 0
        unauthorized_ignored = 0
        errors = 0
        stopped_by_signal = False
        last_update_id: int | None = None
        offset: int | None = None

        while True:
            if stop_requested is not None and stop_requested():
                stopped_by_signal = True
                break
            if max_cycles is not None and cycles >= max_cycles:
                break

            cycle = self.poll_once(offset=offset)
            cycles += cycle.cycles
            updates_processed += cycle.updates_processed
            commands_executed += cycle.commands_executed
            callbacks_executed += cycle.callbacks_executed
            unauthorized_ignored += cycle.unauthorized_ignored
            errors += cycle.errors
            if cycle.last_update_id is not None:
                last_update_id = cycle.last_update_id
                offset = cycle.last_update_id + 1

            if max_cycles is not None and cycles >= max_cycles:
                break
            if stop_requested is not None and stop_requested():
                stopped_by_signal = True
                break
            if cycle.errors > 0 and error_backoff_sec > 0:
                sleep_fn(error_backoff_sec)

        return TelegramPollSummary(
            cycles=cycles,
            updates_processed=updates_processed,
            commands_executed=commands_executed,
            callbacks_executed=callbacks_executed,
            unauthorized_ignored=unauthorized_ignored,
            errors=errors,
            stopped_by_signal=stopped_by_signal,
            last_update_id=last_update_id,
        )
