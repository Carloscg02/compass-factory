"""Pure domain pre-spec conversational Discovery service."""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from pathlib import Path

from compass_factory.core.decision_gate import sanitize_mobile_links
from compass_factory.core.fsm import InvalidStateTransitionError
from compass_factory.core.models import (
    DiscoverySessionRecord,
    DiscoveryStatus,
    DiscoveryTurn,
    FactoryConfig,
    RunRequest,
    RunResult,
    RunStatus,
    TaskRecord,
    WorktreeSnapshot,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.core.registry import RunnerRegistry, UnknownRoleError
from compass_factory.ports.agent_runner import AgentRunnerPort
from compass_factory.ports.discovery_store import DiscoveryStorePort
from compass_factory.ports.worktree_manager import WorktreeManagerPort

_BRIEF_BLOCK_RE = re.compile(
    r"---DISCOVERY_BRIEF---\s*(.*?)\s*---END_DISCOVERY_BRIEF---",
    re.DOTALL,
)
_BRIEF_TITLE_RE = re.compile(
    r"^\s*(?:[-*]\s+)?(?:\*{1,2})?(?:Title|T[ií]tulo)(?:\*{1,2})?\s*:\s*(.+)$",
    re.IGNORECASE,
)
_MAX_TITLE_LEN = 120


def sanitize_mobile_text(text: str) -> str:
    """Strip IDE file:// links for clean Telegram mobile rendering."""
    return sanitize_mobile_links(text)


def build_discovery_prompt(
    repo_path: Path,
    initial_idea: str,
    turns: Sequence[DiscoveryTurn],
    user_message: str,
) -> str:
    """Build a read-only conversational discovery prompt tailored for mobile review."""
    lines = [
        f"Target Repository: {repo_path}",
        "Constraint: STRICT READ-ONLY discovery turn. Do NOT modify, create, or delete any files.",
        "",
        "Instructions:",
        (
            "1. Inspect relevant codebase files and read `docs/brain/decisions/index.md` and "
            "`docs/brain/architecture.md` (if present in the repository) in read-only mode."
        ),
        (
            "2. Proactively check if the idea conflicts with or touches any existing ADR, "
            "architectural boundary, or product direction. If so, explain the conflict clearly "
            "in plain human language and recommend choosing `⏸️ Lanzar + pausa Spec`."
        ),
        (
            "3. Plain text for Telegram mobile: NEVER emit file:// links or absolute host paths; "
            "reference files by short relative path (e.g. src/app/calculator.py)."
        ),
        (
            "4. Keep your reply concise for a mobile screen: ask 2-4 focused clarifying questions "
            "if key scope/edge cases are still open; when everything is clear, provide a short "
            "2-3 bullet recap of the agreed scope before confirming readiness to launch."
        ),
        (
            "5. End your response with an updated structured brief delimited exactly like this:\n"
            "---DISCOVERY_BRIEF---\n"
            "Title: <concise imperative task/PR title in repo language>\n"
            "<concise technical summary, likely files, and key acceptance criteria>\n"
            "---END_DISCOVERY_BRIEF---"
        ),
        "",
        f"Initial Idea:\n{initial_idea.strip()}",
    ]
    if turns:
        lines.extend(["", "Conversation History:"])
        for turn in turns:
            lines.append(f"[{turn.role}]: {turn.content.strip()}")
    lines.extend(["", f"Latest User Message:\n{user_message.strip()}"])
    return "\n".join(lines)


def parse_discovery_response(raw_output: str) -> tuple[str, str | None]:
    """Separate the visible conversational reply from the optional structured brief block."""
    matches = list(_BRIEF_BLOCK_RE.finditer(raw_output))
    if not matches:
        return sanitize_mobile_text(raw_output.strip()), None

    last_match = matches[-1]
    brief_text = sanitize_mobile_text(last_match.group(1).strip())
    latest_brief: str | None = brief_text if brief_text else None
    visible = sanitize_mobile_text(
        (raw_output[: last_match.start()] + raw_output[last_match.end() :]).strip()
    )
    if not visible:
        visible = brief_text or "Brief updated. Ready to launch."
    return visible, latest_brief


def _synthesize_title(initial_idea: str, latest_brief: str | None = None) -> str:
    """Derive a clean, bounded task/PR title from the brief's Title line or initial idea."""
    candidate = ""
    if latest_brief:
        for line in latest_brief.splitlines():
            match = _BRIEF_TITLE_RE.match(line)
            if match:
                cleaned = " ".join(match.group(1).strip().strip("`'\"").split())
                if cleaned:
                    candidate = cleaned
                    break
    if not candidate:
        for line in initial_idea.splitlines():
            cleaned = " ".join(line.split())
            if cleaned:
                candidate = cleaned
                break
    if not candidate:
        return "Discovery task"
    if len(candidate) <= _MAX_TITLE_LEN:
        return candidate
    return f"{candidate[: _MAX_TITLE_LEN - 3].rstrip()}..."


def _synthesize_context_brief(session: DiscoverySessionRecord) -> str:
    """Combine initial idea, latest structured brief, and Q&A history into a task brief."""
    sections = [f"Initial Idea:\n{session.initial_idea.strip()}"]
    if session.latest_brief and session.latest_brief.strip():
        sections.append(f"Latest Structured Brief:\n{session.latest_brief.strip()}")
    if session.turns:
        dialog_lines = [f"[{turn.role}]: {turn.content.strip()}" for turn in session.turns]
        sections.append("Discovery Conversation:\n" + "\n".join(dialog_lines))
    return "\n\n".join(sections)


class DiscoveryService:
    """Pure domain orchestrator for multi-turn read-only pre-spec Discovery sessions."""

    def __init__(
        self,
        store: DiscoveryStorePort,
        orchestrator: SddPipelineOrchestrator,
        runner_registry: RunnerRegistry,
        worktree_manager: WorktreeManagerPort | None = None,
        retention_days: int = 30,
    ) -> None:
        self._store = store
        self._orchestrator = orchestrator
        self._runner_registry = runner_registry
        self._worktree_manager = worktree_manager
        self._retention_days = retention_days

    def _resolve_discovery_runner(self, config: FactoryConfig) -> tuple[AgentRunnerPort, str]:
        """Resolve configured 'discovery' role or fall back automatically to 'spec_writer'."""
        try:
            return self._runner_registry.resolve_for_role("discovery", config.roles)
        except UnknownRoleError:
            return self._runner_registry.resolve_for_role("spec_writer", config.roles)

    def _run_read_only_turn(
        self,
        *,
        repo_path: Path,
        prompt: str,
        config: FactoryConfig,
    ) -> RunResult:
        runner, model = self._resolve_discovery_runner(config)
        snapshot: WorktreeSnapshot | None = (
            self._worktree_manager.capture_snapshot(repo_path)
            if self._worktree_manager is not None
            else None
        )
        violations: tuple[str, ...] = ()
        try:
            result = runner.run(
                RunRequest(
                    workspace_dir=repo_path,
                    prompt=prompt,
                    model=model,
                    timeout_sec=config.timeouts.agent_timeout_sec,
                    read_only=True,
                )
            )
        finally:
            if snapshot is not None and self._worktree_manager is not None:
                violations = self._worktree_manager.restore_snapshot(repo_path, snapshot)

        if violations:
            raise RuntimeError(
                f"Discovery read-only violation reverted: {', '.join(violations)}"
            )
        if result.status != RunStatus.SUCCESS:
            detail = result.error or result.output or f"status={result.status.value}"
            if result.status == RunStatus.COOLDOWN and result.retry_after_sec is not None:
                detail = f"{detail} (retry_after={result.retry_after_sec}s)"
            raise RuntimeError(f"Discovery agent failed ({result.status.value}): {detail}")
        return result

    def get_session(self, session_id: str) -> DiscoverySessionRecord | None:
        """Return a Discovery session by id, if any."""
        return self._store.get_discovery_session(session_id)

    def get_active_session(self, chat_id: int) -> DiscoverySessionRecord | None:
        """Return the currently active Discovery session for chat_id, if any."""
        return self._store.get_active_discovery_session(chat_id)

    def start_session(
        self,
        *,
        chat_id: int,
        repo_alias: str,
        repo_path: Path,
        initial_idea: str,
        config: FactoryConfig,
    ) -> tuple[DiscoverySessionRecord, str]:
        """Start a new read-only Discovery session for chat_id and execute turn 1."""
        cleaned_idea = initial_idea.strip()
        if not cleaned_idea:
            raise ValueError("Initial idea must not be empty.")

        existing = self._store.get_active_discovery_session(chat_id)
        if existing is not None:
            raise ValueError(
                f"Chat {chat_id} already has an active Discovery session "
                f"({existing.session_id}). Continue replying or run /discard first."
            )

        if self._retention_days > 0:
            try:
                self._store.prune_discovery_sessions(older_than_days=self._retention_days)
            except Exception:
                pass

        resolved_repo = repo_path.resolve()
        prompt = build_discovery_prompt(
            repo_path=resolved_repo,
            initial_idea=cleaned_idea,
            turns=(),
            user_message=cleaned_idea,
        )
        result = self._run_read_only_turn(
            repo_path=resolved_repo,
            prompt=prompt,
            config=config,
        )
        visible_reply, latest_brief = parse_discovery_response(result.output)

        session_id = f"disc-{uuid.uuid4().hex[:8]}"
        self._store.create_discovery_session(
            session_id=session_id,
            chat_id=chat_id,
            repo_alias=repo_alias,
            repo_path=str(resolved_repo),
            initial_idea=cleaned_idea,
        )
        self._store.append_discovery_turn(session_id, "user", cleaned_idea)
        updated = self._store.append_discovery_turn(
            session_id,
            "assistant",
            visible_reply,
            latest_brief=latest_brief,
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
            cached_tokens=result.cached_tokens,
            cost_usd=result.cost_usd,
        )
        return updated, visible_reply

    def reply_session(
        self,
        *,
        chat_id: int,
        message: str,
        config: FactoryConfig,
    ) -> tuple[DiscoverySessionRecord, str]:
        """Continue the active Discovery session for chat_id with a user reply."""
        cleaned_msg = message.strip()
        if not cleaned_msg:
            raise ValueError("Discovery reply message must not be empty.")

        session = self._store.get_active_discovery_session(chat_id)
        if session is None:
            raise LookupError(f"No active Discovery session for chat {chat_id}.")

        repo_path = Path(session.repo_path)
        prompt = build_discovery_prompt(
            repo_path=repo_path,
            initial_idea=session.initial_idea,
            turns=session.turns,
            user_message=cleaned_msg,
        )
        result = self._run_read_only_turn(
            repo_path=repo_path,
            prompt=prompt,
            config=config,
        )
        visible_reply, latest_brief = parse_discovery_response(result.output)

        self._store.append_discovery_turn(session.session_id, "user", cleaned_msg)
        updated = self._store.append_discovery_turn(
            session.session_id,
            "assistant",
            visible_reply,
            latest_brief=latest_brief,
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
            cached_tokens=result.cached_tokens,
            cost_usd=result.cost_usd,
        )
        return updated, visible_reply

    def confirm_session(
        self,
        *,
        session_id: str,
        config: FactoryConfig,
        pause_after_spec: bool = False,
    ) -> tuple[DiscoverySessionRecord, TaskRecord]:
        """Synthesize brief and enqueue a pipeline task from an ACTIVE Discovery session."""
        session = self._store.get_discovery_session(session_id)
        if session is None:
            raise LookupError(f"Discovery session '{session_id}' not found.")
        if session.status != DiscoveryStatus.ACTIVE:
            raise InvalidStateTransitionError(
                f"Discovery session '{session_id}' is {session.status.value}, not ACTIVE."
            )

        title = _synthesize_title(session.initial_idea, session.latest_brief)
        context_brief = _synthesize_context_brief(session)
        task = self._orchestrator.enqueue_task(
            repo_path=Path(session.repo_path),
            title=title,
            config=config,
            context_brief=context_brief,
            pause_after_spec=pause_after_spec,
        )
        completed = self._store.complete_discovery_session(
            session_id,
            DiscoveryStatus.CONFIRMED,
            created_task_id=task.task_id,
        )
        return completed, task

    def discard_session(self, session_id: str) -> DiscoverySessionRecord:
        """Discard an ACTIVE Discovery session without enqueuing a task."""
        return self._store.complete_discovery_session(session_id, DiscoveryStatus.DISCARDED)
