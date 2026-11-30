"""Pure domain bidirectional Telegram governance service."""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from compass_factory.core.fsm import InvalidStateTransitionError
from compass_factory.core.models import (
    FactoryConfig,
    TaskStatus,
    TelegramPollSummary,
    TelegramUpdate,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.ports.task_store import TaskStorePort
from compass_factory.ports.telegram import TelegramApiError, TelegramClientPort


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
        return "\n".join(
            [
                "Compass Factory Bot Commands:",
                "/status [limit] - List recent tasks",
                "/logs <task_id> - Show task details and step runs",
                "/run <alias> <title> - Enqueue a new task",
                "/approve <task_id> [note] - Approve awaiting task",
                "/feedback <task_id> <message> - Request changes on awaiting task",
                "/cancel <task_id> [reason] - Cancel a task",
                "/abort - Cancel pending interactive feedback",
                f"Repo aliases: {aliases}",
                f"Default repo: {default_line}",
            ]
        )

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
                f"cost=${task.total_cost_usd:.4f} | {task.title}"
            )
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

    def _cmd_run(self, arg: str) -> str:
        raw = arg.strip()
        if not raw:
            raise ValueError("Usage: /run <repo_alias> <title>")
        parts = raw.split(None, 1)
        first = parts[0]

        if first in self._repo_aliases:
            target_repo = self._repo_aliases[first]
            if len(parts) < 2 or not parts[1].strip():
                raise ValueError(f"Missing task title. Usage: /run {first} <title>")
            title = parts[1].strip()
        elif first == "default" and self._default_repo is not None:
            target_repo = self._default_repo
            if len(parts) < 2 or not parts[1].strip():
                raise ValueError("Missing task title. Usage: /run default <title>")
            title = parts[1].strip()
        elif first.startswith(("/", "./", "../", "~")):
            raise ValueError(
                "Arbitrary filesystem paths are not allowed. Use a configured repo alias."
            )
        elif self._default_repo is not None:
            target_repo = self._default_repo
            title = raw
        else:
            valid = ", ".join(sorted(self._repo_aliases)) or "(none)"
            raise ValueError(f"Unknown repo alias '{first}'. Valid aliases: {valid}")

        cfg = self._config_resolver(target_repo)
        created = self._orchestrator.enqueue_task(
            repo_path=target_repo,
            title=title,
            config=cfg,
        )
        return (
            f"Enqueued {created.task_id} [{created.status.value}] "
            f"on {target_repo.name}: {created.title}"
        )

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

    def _cmd_cancel(self, arg: str) -> str:
        parts = arg.strip().split(None, 1)
        if not parts:
            raise ValueError("Usage: /cancel <task_id> [reason]")
        task_id = parts[0]
        reason = parts[1] if len(parts) > 1 else None
        cancelled = self._orchestrator.cancel_task(task_id, reason=reason)
        return f"🛑 Task {cancelled.task_id} -> {cancelled.status.value} ({cancelled.error or ''})"

    def _dispatch_command(self, chat_id: int, text: str) -> str:
        parts = text.split(None, 1)
        cmd = parts[0].split("@", 1)[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""

        if cmd in {"/start", "/help"}:
            return self._format_help()
        if cmd == "/status":
            return self._cmd_status(arg)
        if cmd == "/logs":
            return self._cmd_logs(arg)
        if cmd == "/run":
            return self._cmd_run(arg)
        if cmd == "/approve":
            return self._cmd_approve(arg)
        if cmd == "/feedback":
            return self._cmd_feedback(arg)
        if cmd == "/cancel":
            return self._cmd_cancel(arg)
        if cmd == "/abort":
            removed = self._pending_feedback.pop(chat_id, None)
            return "Pending feedback aborted." if removed else "No pending feedback to abort."
        return f"Unknown command '{cmd}'. Send /help for usage."

    def _process_callback(self, update: TelegramUpdate) -> None:
        callback_id = update.callback_query_id or ""
        raw_data = (update.callback_data or "").strip()
        if ":" not in raw_data:
            raise ValueError(f"Invalid callback payload '{raw_data}'.")
        action, task_id = raw_data.split(":", 1)
        task_id = task_id.strip()
        if not task_id:
            raise ValueError(f"Missing task_id in callback payload '{raw_data}'.")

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
                        reply = self._dispatch_command(update.chat_id, text)
                        self._client.send_message(update.chat_id, reply)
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
