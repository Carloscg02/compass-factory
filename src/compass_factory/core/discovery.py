"""Pure domain pre-spec conversational Discovery service."""

from __future__ import annotations

import logging
import re
import threading
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from compass_factory.core.backlog_link import compose_item_context_brief
from compass_factory.core.call_budget import run_budgeted
from compass_factory.core.contract import (
    CONTRACT_TEMPLATE,
    Agreement,
    ContractConflictError,
    TaskContract,
    contract_block,
    draft_contract,
    load_contract,
    read_block,
    repeats,
    same_terms,
    source_revision,
    without_block,
)
from compass_factory.core.criteria import (
    active_acceptance_scenarios,
    format_discovery_invariants_context,
)
from compass_factory.core.decision_gate import sanitize_mobile_links
from compass_factory.core.fsm import InvalidStateTransitionError
from compass_factory.core.models import (
    BacklogItemKind,
    BacklogItemRecord,
    BacklogItemStatus,
    BacklogPriority,
    BacklogSplitProposal,
    DiscoverySessionRecord,
    DiscoveryStatus,
    DiscoveryTurn,
    FactoryConfig,
    NotificationEvent,
    OperationalContextBundle,
    RoleRoutingConfig,
    RunRequest,
    RunResult,
    RunStatus,
    StepRunRecord,
    TaskQuestionAnswer,
    TaskRecord,
    TaskStatus,
    VerificationEvidence,
    WorktreeSnapshot,
)
from compass_factory.core.operational_context import (
    format_operational_context_for_stage,
    format_operational_trace_block,
    resolve_operational_context,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.core.registry import RunnerRegistry, UnknownRoleError
from compass_factory.core.verification import format_evidence_compact_summary
from compass_factory.ports.agent_runner import AgentRunnerPort
from compass_factory.ports.discovery_store import DiscoveryStorePort
from compass_factory.ports.notifier import NotifierPort
from compass_factory.ports.operational_context import OperationalProbePort
from compass_factory.ports.worktree_manager import (
    WorktreeError,
    WorktreeManagerPort,
    WorktreeSyncError,
)

_logger = logging.getLogger(__name__)

_BRIEF_BLOCK_RE = re.compile(
    r"---DISCOVERY_BRIEF---\s*(.*?)\s*---END_DISCOVERY_BRIEF---",
    re.DOTALL,
)
_SPLIT_BLOCK_RE = re.compile(
    r"---BACKLOG_SPLIT---\s*(.*?)\s*---END_BACKLOG_SPLIT---",
    re.DOTALL,
)
_BRIEF_TITLE_RE = re.compile(
    r"^\s*(?:[-*]\s+)?(?:\*{1,2})?(?:Title|T[ií]tulo)(?:\*{1,2})?\s*:\s*(.+)$",
    re.IGNORECASE,
)
_MAX_TITLE_LEN = 120

_PHASE_SPLIT_INSTRUCTIONS = (
    "Phase Split Mode: This item is a multi-spec Phase (or the user asked to split it). "
    "When proposing child specs, include a `---BACKLOG_SPLIT--- ... ---END_BACKLOG_SPLIT---` "
    "YAML list ordered for sequential execution."
)


def sanitize_mobile_text(text: str) -> str:
    """Strip IDE file:// links for clean Telegram mobile rendering."""
    return sanitize_mobile_links(text)


def _after_idea(turns: Sequence[DiscoveryTurn], idea: str) -> Sequence[DiscoveryTurn]:
    """History already includes the initial idea for most sessions. Keep later repetitions."""
    if turns and turns[0].role == "user" and turns[0].content.strip() == idea.strip():
        return turns[1:]
    return turns


def build_discovery_prompt(
    repo_path: Path,
    initial_idea: str,
    turns: Sequence[DiscoveryTurn],
    user_message: str,
    *,
    extra_prompt_instructions: str | None = None,
    operational_context: str | None = None,
    available_invariants: str | None = None,
    live_context: str | None = None,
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
            "4. Treat one plain sentence as sufficient input. Inspect the repository to draft "
            "the smallest observable result, concrete scope, and how to verify it. Ask a focused "
            "question only when a product choice changes what the user would receive. Do not "
            "ask the user to provide paths, a test plan, or YAML."
        ),
        (
            "5. End your response with an updated structured brief delimited exactly like this:\n"
            "---DISCOVERY_BRIEF---\n"
            "Title: <concise imperative task/PR title in repo language>\n"
            "<concise technical summary and likely files>\n"
            f"{CONTRACT_TEMPLATE}\n"
            "---END_DISCOVERY_BRIEF---\n"
            "The `contrato` YAML block is a draft that the user reviews and confirms. Use exactly "
            "those fields, quote texts that contain `:` or `#`, and write them in the language of "
            "the user, in plain words. Propose technical details as a draft for review. Every "
            "product choice still open is a `pregunta` with an empty `respuesta`. Never answer "
            "it yourself. Explain any missing terms in your visible reply. Do not say the order "
            "is ready if you did not return a readable contract with outcome, criteria, proof "
            "and scope, or if a decision is open. For tests, leave `objetivo` empty unless you "
            "can name the actual test. For `visual-check`, declare the canonical objective "
            "`capture:<slug>` or up to two comma-separated `capture:<slug-a>,capture:<slug-b>` "
            "with datos sintéticos via `captureMobileEvidence(page, 'slug')`; historical "
            "`[capture:<slug>]` tags stay compatible without creating contractual links. "
            "`permitir` and `prohibir` take concrete files or folders, without wildcards. Keep "
            "the ids and the wording of criteria already present in the idea."
        ),
        (
            "6. Propose a split when the work holds independent deliveries whose results can be "
            "checked on their own (for example a policy, its delivery and its channels). Never "
            "split by file, and keep changes that only work together in one spec. The brief keeps "
            "the contract of the whole order. Each part cites the ids of the criteria it keeps, "
            "every essential criterion belongs to some part, and the factory copies their text. "
            "`permitir` is optional and can only narrow the scope. Emit an ordered YAML list "
            "block:\n"
            "---BACKLOG_SPLIT---\n"
            "- title: <concise spec title>\n"
            "  priority: P1\n"
            "  summary: <observable result of this part>\n"
            "  criterios: [CA-1]\n"
            "  permitir: [<path>]\n"
            "  details_md: |\n"
            "    <initial requirements in Markdown, without a `contrato` block>\n"
            "---END_BACKLOG_SPLIT---"
        ),
    ]
    if extra_prompt_instructions and extra_prompt_instructions.strip():
        lines.extend(["", f"Additional Context Instructions:\n{extra_prompt_instructions.strip()}"])
    if available_invariants and available_invariants.strip():
        lines.extend(["", available_invariants.strip()])
    if operational_context and operational_context.strip():
        lines.extend(["", operational_context.strip()])
    if live_context and live_context.strip():
        lines.extend(["", live_context.strip()])
    lines.extend(["", f"Initial Idea:\n{initial_idea.strip()}"])
    history = _after_idea(turns, initial_idea)
    if history:
        lines.extend(["", "Conversation History:"])
        for turn in history:
            lines.append(f"[{turn.role}]: {turn.content.strip()}")
    if turns or user_message.strip() != initial_idea.strip():
        lines.extend(["", f"Latest User Message:\n{user_message.strip()}"])
    return "\n".join(lines)


def _strip_all_matches(text: str, pattern: re.Pattern[str]) -> str:
    return pattern.sub("", text)


def _names(value: object) -> tuple[str, ...]:
    """Ids or paths listed by the agent. The factory checks them when splitting."""
    items = value if isinstance(value, list) else [value] if value else []
    return tuple(text for item in items if (text := str(item).strip()))


def _parse_split_yaml(raw_yaml: str) -> tuple[BacklogSplitProposal, ...] | None:
    cleaned = raw_yaml.strip()
    if not cleaned:
        return None
    try:
        loaded = yaml.safe_load(cleaned)
    except yaml.YAMLError:
        return None
    if not isinstance(loaded, list):
        return None
    proposals: list[BacklogSplitProposal] = []
    for entry in loaded:
        if not isinstance(entry, dict):
            return None
        raw_title = entry.get("title")
        if not isinstance(raw_title, str) or not raw_title.strip():
            return None
        raw_priority = str(entry.get("priority", BacklogPriority.P2.value)).strip().upper()
        try:
            priority = BacklogPriority(raw_priority)
        except ValueError:
            priority = BacklogPriority.P2
        summary_val = entry.get("summary", "")
        details_val = entry.get("details_md", "")
        proposals.append(
            BacklogSplitProposal(
                title=sanitize_mobile_text(" ".join(raw_title.split())),
                summary=sanitize_mobile_text(str(summary_val).strip()) if summary_val else "",
                details_md=sanitize_mobile_text(str(details_val).strip()) if details_val else "",
                priority=priority,
                criteria=_names(entry.get("criterios")),
                allowed=_names(entry.get("permitir")),
            )
        )
    return tuple(proposals) if proposals else None


def parse_discovery_response_full(
    raw_output: str,
) -> tuple[str, str | None, tuple[BacklogSplitProposal, ...] | None]:
    """Separate visible reply, optional brief block, and optional ---BACKLOG_SPLIT--- block."""
    raw_output = raw_output.replace("\r\n", "\n")
    split_matches = list(_SPLIT_BLOCK_RE.finditer(raw_output))
    latest_split: tuple[BacklogSplitProposal, ...] | None = None
    if split_matches:
        latest_split = _parse_split_yaml(split_matches[-1].group(1))

    without_split = _strip_all_matches(raw_output, _SPLIT_BLOCK_RE)

    brief_matches = list(_BRIEF_BLOCK_RE.finditer(without_split))
    latest_brief: str | None = None
    brief_text = ""
    if brief_matches:
        last_match = brief_matches[-1]
        brief_text = sanitize_mobile_text(last_match.group(1).strip())
        latest_brief = brief_text if brief_text else None
        without_blocks = _strip_all_matches(without_split, _BRIEF_BLOCK_RE).strip()
    else:
        without_blocks = without_split.strip()

    if (block := contract_block(without_blocks)) and not contract_block(brief_text):
        # The agent answered in the right format but outside the brief.
        latest_brief = f"{brief_text}\n\n{block}".strip()
    visible = sanitize_mobile_text(without_block(without_blocks))
    terms, problem = read_block(latest_brief or "")
    if not visible:
        visible = without_block(brief_text)
        if not visible and latest_split:
            visible = "Propuesta de división actualizada."
        elif not visible and terms:
            visible = "Revisa la propuesta de contrato antes de lanzar."
        elif not terms and not latest_split and not problem:
            problem = "Discovery no devolvió un contrato. Puedes volver a pedirle que lo prepare."
    if not raw_output.strip():
        problem = (
            "El agente terminó sin responder, así que no hay contrato. "
            "Si se repite, revisa el agente de Discovery."
        )
    if problem:
        visible = f"{visible}\n\n{problem}".strip()
    return visible, latest_brief, latest_split


def parse_discovery_response(raw_output: str) -> tuple[str, str | None]:
    """Separate the visible conversational reply from the optional structured brief block."""
    visible, latest_brief, _ = parse_discovery_response_full(raw_output)
    return visible, latest_brief


def extract_title_from_brief(initial_idea: str, latest_brief: str | None = None) -> str:
    """Derive a clean, bounded title from the brief's Title line or initial idea."""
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


def _synthesize_title(initial_idea: str, latest_brief: str | None = None) -> str:
    return extract_title_from_brief(initial_idea, latest_brief)


def compose_discovery_task_brief(
    session: DiscoverySessionRecord,
    *,
    item: BacklogItemRecord | None = None,
    parent: BacklogItemRecord | None = None,
    ops_bundle: OperationalContextBundle | None = None,
) -> str:
    """Compose the full task brief from backlog context and Discovery session state."""
    context_brief = _synthesize_context_brief(session, ops_bundle=ops_bundle)
    if item is not None:
        current_brief = compose_item_context_brief(item, parent)
        if current_brief != session.initial_idea.strip():
            return current_brief + "\n\n" + context_brief
    return context_brief


def _synthesize_context_brief(
    session: DiscoverySessionRecord,
    *,
    ops_bundle: OperationalContextBundle | None = None,
) -> str:
    """Combine initial idea, latest structured brief, and Q&A history into a task brief."""
    sections = [f"Initial Idea:\n{session.initial_idea.strip()}"]
    if session.latest_brief and session.latest_brief.strip():
        sections.append(f"Latest Structured Brief:\n{session.latest_brief.strip()}")
    turns = _after_idea(session.turns, session.initial_idea)
    if turns:
        dialog_lines = [f"[{turn.role}]: {turn.content.strip()}" for turn in turns]
        sections.append("Discovery Conversation:\n" + "\n".join(dialog_lines))
    if ops_bundle is not None:
        trace_block = format_operational_trace_block(ops_bundle)
        if trace_block:
            sections.append(trace_block)
    return "\n\n".join(sections)


class _PathLockRegistry:
    """Thread-safe registry providing one mutex per resolved filesystem path."""

    _MAX_ENTRIES = 512

    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._locks: dict[Path, list[Any]] = {}

    @contextmanager
    def hold(
        self,
        path: Path,
        *,
        blocking: bool = True,
        timeout: float = -1,
    ) -> Iterator[bool]:
        """Acquire the mutex for *path* while keeping its refcount positive."""
        resolved = path.resolve()
        with self._guard:
            entry = self._locks.get(resolved)
            if entry is None:
                if len(self._locks) >= self._MAX_ENTRIES:
                    stale = [k for k, v in self._locks.items() if v[1] == 0]
                    for k in stale[: len(self._locks) - self._MAX_ENTRIES + 1]:
                        self._locks.pop(k, None)
                entry = [threading.Lock(), 0]
                self._locks[resolved] = entry
            entry[1] += 1
            lock: threading.Lock = entry[0]

        acquired = False
        try:
            acquired = (
                lock.acquire(blocking=True, timeout=timeout)
                if blocking
                else lock.acquire(blocking=False)
            )
            yield acquired
        finally:
            if acquired:
                lock.release()
            with self._guard:
                entry[1] -= 1
                if entry[1] <= 0 and self._locks.get(resolved) is entry:
                    self._locks.pop(resolved, None)


def build_task_qa_prompt(
    *,
    task: TaskRecord,
    workspace_dir: Path,
    question: str,
    step_runs: Sequence[StepRunRecord] = (),
    diff_text: str | None = None,
    evidence: VerificationEvidence | None = None,
) -> str:
    """Build a strict read-only Q&A prompt grounded in task diff, steps, and verification."""
    lines = [
        f"Target Workspace: {workspace_dir}",
        (
            "Constraint: STRICT READ-ONLY Q&A turn. "
            "Do NOT modify, create, or delete any files. Do NOT run mutating commands."
        ),
        "",
        f"Task ID: {task.task_id}",
        f"Title: {task.title}",
        f"Status: {task.status.value}",
        f"Current Stage: {task.current_stage}",
    ]
    if task.error:
        lines.append(f"Error: {task.error}")

    if step_runs:
        lines.extend(["", "Recent Stage Executions:"])
        for step in step_runs[-12:]:
            summary = (step.handoff_text or step.summary or step.error or "").strip()
            detail = f" — {summary}" if summary else ""
            lines.append(
                f"- {step.stage_id} (#{step.attempt}, {step.status}, exit={step.exit_code}){detail}"
            )

    if evidence is not None:
        lines.extend(
            [
                "",
                f"Verification Evidence: {format_evidence_compact_summary(evidence)}",
            ]
        )
        if evidence.exception_summary:
            lines.append(f"Verification Exception: {evidence.exception_summary.strip()}")

    if diff_text is not None and diff_text.strip():
        bounded_diff = diff_text.strip()
        if len(bounded_diff) > 32_000:
            bounded_diff = f"{bounded_diff[:32_000]}\n... [diff truncated]"
        lines.extend(["", "Unified Diff Context:", bounded_diff])

    lines.extend(["", f"Human Question:\n{question.strip()}"])
    return "\n".join(lines)


class DiscoveryService:
    """Pure domain orchestrator for multi-turn read-only pre-spec Discovery sessions."""

    def __init__(
        self,
        store: DiscoveryStorePort,
        orchestrator: SddPipelineOrchestrator,
        runner_registry: RunnerRegistry,
        worktree_manager: WorktreeManagerPort | None = None,
        retention_days: int = 30,
        notifier: NotifierPort | None = None,
        operational_probe: OperationalProbePort | None = None,
    ) -> None:
        self._store = store
        self._orchestrator = orchestrator
        self._runner_registry = runner_registry
        self._worktree_manager = worktree_manager
        self._retention_days = retention_days
        self._notifier = notifier
        self._operational_probe = operational_probe
        self._path_locks = _PathLockRegistry()
        self._session_ops_bundles: dict[str, OperationalContextBundle] = {}

    def _resolve_discovery_operational_context(
        self,
        *,
        repo_path: Path,
        repo_alias: str,
        task_text: str,
        config: FactoryConfig,
        allow_probes: bool,
    ) -> tuple[OperationalContextBundle | None, str | None]:
        if not config.operational_context.enabled:
            return None, None
        bundle = resolve_operational_context(
            workspace_dir=repo_path,
            repo_path=repo_path,
            task_text=task_text,
            config=config.operational_context,
            stage_role="discovery",
            repo_alias=repo_alias,
            probe_runner=self._operational_probe if allow_probes else None,
            max_probe_timeout_sec=config.operational_context.discovery_probe_timeout_sec,
        )
        if not bundle.has_content:
            return bundle, None
        formatted = format_operational_context_for_stage(
            bundle, "discovery", config.operational_context.max_chars
        )
        return bundle, formatted

    def _cache_session_ops_bundle(
        self, session_id: str, bundle: OperationalContextBundle | None
    ) -> None:
        if bundle is None or not bundle.has_content:
            self._session_ops_bundles.pop(session_id, None)
            return
        if len(self._session_ops_bundles) >= 256:
            oldest = next(iter(self._session_ops_bundles))
            self._session_ops_bundles.pop(oldest, None)
        self._session_ops_bundles[session_id] = bundle

    def _emit_discovery_event(
        self,
        *,
        event_type: str,
        session_id: str,
        repo_path: str,
        title: str,
        message: str,
        status: TaskStatus = TaskStatus.RUNNING,
        cost_usd: float = 0.0,
    ) -> None:
        """Best-effort emission of discovery lifecycle NotificationEvent."""
        if self._notifier is None:
            return
        event = NotificationEvent(
            event_type=event_type,
            task_id=session_id,
            repo_path=repo_path,
            title=title,
            status=status,
            stage_id="discovery",
            total_cost_usd=cost_usd,
            message=message,
            created_at=datetime.now(UTC).isoformat(),
        )
        try:
            self._notifier.notify(event)
        except Exception:
            pass

    def _resolve_discovery_runner(self, config: FactoryConfig) -> tuple[AgentRunnerPort, str]:
        """Resolve configured 'discovery' role or fall back automatically to 'spec_writer'."""
        try:
            return self._runner_registry.resolve_for_role("discovery", config.roles)
        except UnknownRoleError:
            return self._runner_registry.resolve_for_role("spec_writer", config.roles)

    def _sync_repo_before_turn(self, repo_path: Path, config: FactoryConfig) -> None:
        """Best-effort safe `git fetch` + `ff-only` sync before a Discovery turn."""
        if self._worktree_manager is None:
            return
        sync_fn = getattr(self._worktree_manager, "sync_repo_fast_forward", None)
        if not callable(sync_fn):
            return
        effective_default_branch = config.git_sync.default_branch or config.delivery.base_branch
        try:
            sync_fn(
                repo_path=repo_path,
                remote=config.git_sync.remote,
                default_branch=effective_default_branch,
                fetch=config.git_sync.fetch_before_worktree,
                timeout_sec=config.timeouts.command_timeout_sec,
            )
        except WorktreeSyncError as exc:
            _logger.warning("Discovery git sync skipped for '%s': %s", repo_path, exc)

    def live_context(self, item: BacklogItemRecord, config: FactoryConfig) -> str:
        """The recent commits, tasks and items around a backlog item, as Discovery sees them."""
        return self._build_live_context_block(
            repo_path=Path(item.repo_path), repo_alias=item.repo_alias, config=config
        )

    def _build_live_context_block(
        self,
        *,
        repo_path: Path,
        repo_alias: str,
        config: FactoryConfig,
    ) -> str:
        """Build a bounded read-only live ground-truth block from git log and factory.db."""
        resolved_repo = repo_path.resolve()

        def _same_repo(candidate: str) -> bool:
            if not candidate.strip():
                return False
            try:
                return Path(candidate).resolve() == resolved_repo
            except OSError:
                return candidate.strip().rstrip("/") == str(repo_path).rstrip("/")

        def _clip(text: str, limit: int = 80) -> str:
            cleaned = " ".join(text.split())
            if len(cleaned) <= limit:
                return cleaned
            return f"{cleaned[: limit - 3].rstrip()}..."

        def _render_bounded_section(
            title: str,
            entries: list[str],
            *,
            budget_chars: int,
            total_count: int,
        ) -> str:
            section_lines = [title]
            if not entries:
                section_lines.append("- (none)")
                return "\n".join(section_lines)
            used = len(title)
            shown = 0
            for idx, entry in enumerate(entries):
                line = f"- {entry}"
                has_more = idx < len(entries) - 1 or total_count > len(entries)
                reserve = 26 if has_more else 0
                if used + 1 + len(line) + reserve > budget_chars:
                    if shown == 0:
                        allowed = max(24, budget_chars - used - reserve - 1)
                        line = _clip(line, allowed)
                        section_lines.append(line)
                        used += 1 + len(line)
                        shown += 1
                    else:
                        break
                else:
                    section_lines.append(line)
                    used += 1 + len(line)
                    shown += 1
            remaining = total_count - shown
            if remaining > 0 and used + 22 <= budget_chars:
                section_lines.append(f"- ... (+{remaining} more)")
            return "\n".join(section_lines)

        sections = [
            "\n".join(
                [
                    "Live Repository & Factory Ground Truth (Read-Only):",
                    (
                        "Priority Rule: Treat these live git commits and factory.db records "
                        "(tasks, backlog_items) as ground truth over potentially stale prose in "
                        "docs/brain/handoff.md (if a task is COMPLETED in factory.db, do not claim "
                        "it is still running/pending execution; treat a PR or change as merged "
                        "only when its commit appears in git log)."
                    ),
                ]
            )
        ]

        # 1. Recent commits (git log)
        list_commits_fn = (
            getattr(self._worktree_manager, "list_recent_commits", None)
            if self._worktree_manager is not None
            else None
        )
        if callable(list_commits_fn):
            try:
                commit_log = list_commits_fn(
                    resolved_repo,
                    remote=config.git_sync.remote,
                    default_branch=config.git_sync.default_branch,
                    limit=8,
                )
                clipped_commits = [_clip(c, 92) for c in commit_log.commits[:8]]
                sections.append(
                    _render_bounded_section(
                        f"Recent Commits ({commit_log.target_ref}):",
                        clipped_commits,
                        budget_chars=720,
                        total_count=len(commit_log.commits),
                    )
                )
            except (WorktreeError, OSError):
                sections.append("Recent Commits: unavailable")

        # 2. Recent tasks from factory.db for this repository (filtered & sorted before limit)
        list_tasks_fn = getattr(self._store, "list_tasks", None)
        if callable(list_tasks_fn):
            try:
                try:
                    raw_tasks = list_tasks_fn(
                        limit=100,
                        repo_path=str(repo_path),
                        order_by_updated=True,
                    )
                except TypeError:
                    raw_tasks = list_tasks_fn(limit=100)
                repo_tasks = sorted(
                    (t for t in raw_tasks if _same_repo(t.repo_path)),
                    key=lambda t: (t.updated_at, t.created_at),
                    reverse=True,
                )
                task_entries: list[str] = []
                for task in repo_tasks[:8]:
                    pr_part = f" pr={_clip(task.pr_url, 48)}" if task.pr_url else ""
                    task_entries.append(
                        f"{task.task_id} [{task.status.value}] stage={task.current_stage}"
                        f'{pr_part} "{_clip(task.title, 60)}"'
                    )
                sections.append(
                    _render_bounded_section(
                        "Recent Factory Tasks (factory.db):",
                        task_entries,
                        budget_chars=850,
                        total_count=len(repo_tasks),
                    )
                )
            except Exception:
                pass

        # 3. Backlog items from factory.db for this repository (ordered by updated_at DESC)
        list_backlog_fn = getattr(self._store, "list_backlog_items", None)
        if callable(list_backlog_fn):
            try:
                try:
                    all_items = list_backlog_fn(include_archived=False, order_by_updated=True)
                except TypeError:
                    all_items = list_backlog_fn(include_archived=False)
                repo_items = [
                    item
                    for item in all_items
                    if (
                        _same_repo(item.repo_path)
                        if item.repo_path.strip()
                        else item.repo_alias == repo_alias
                    )
                ]
                active_items = sorted(
                    (item for item in repo_items if item.status != BacklogItemStatus.DONE),
                    key=lambda item: (item.updated_at, item.created_at),
                    reverse=True,
                )
                done_items = sorted(
                    (item for item in repo_items if item.status == BacklogItemStatus.DONE),
                    key=lambda item: (item.updated_at, item.created_at),
                    reverse=True,
                )
                selected_pool: list[BacklogItemRecord] = []
                selected_pool.extend(active_items[:8])
                selected_pool.extend(done_items[:4])
                if len(selected_pool) < 12:
                    extra_needed = 12 - len(selected_pool)
                    seen_ids = {item.item_id for item in selected_pool}
                    remaining_ordered = sorted(
                        (item for item in repo_items if item.item_id not in seen_ids),
                        key=lambda item: (item.updated_at, item.created_at),
                        reverse=True,
                    )
                    selected_pool.extend(remaining_ordered[:extra_needed])
                selected = sorted(
                    selected_pool,
                    key=lambda item: (item.updated_at, item.created_at),
                    reverse=True,
                )[:12]
                backlog_entries: list[str] = []
                for item in selected:
                    key_part = f" key={item.source_key}" if item.source_key else ""
                    task_part = f" task={item.task_id}" if item.task_id else ""
                    backlog_entries.append(
                        f"[{item.status.value}] [{item.priority.value}] "
                        f"({item.kind.value}){key_part}{task_part} {_clip(item.title, 60)}"
                    )
                sections.append(
                    _render_bounded_section(
                        "Backlog Items (factory.db):",
                        backlog_entries,
                        budget_chars=850,
                        total_count=len(repo_items),
                    )
                )
            except Exception:
                pass

        return "\n".join(sections)

    def _run_read_only_turn(
        self,
        *,
        owner: str,
        repo_path: Path,
        prompt: str | Callable[[], str],
        config: FactoryConfig,
        guard_fn: Callable[[], None] | None = None,
        sync_with_remote: bool = False,
    ) -> RunResult:
        runner, model = self._resolve_discovery_runner(config)
        with self._path_locks.hold(repo_path) as acquired:
            if not acquired:
                raise RuntimeError(f"Could not acquire path lock for '{repo_path}'.")
            if guard_fn is not None:
                guard_fn()
            if sync_with_remote:
                self._sync_repo_before_turn(repo_path, config)
            resolved_prompt = prompt() if callable(prompt) else prompt
            snapshot: WorktreeSnapshot | None = (
                self._worktree_manager.capture_snapshot(repo_path)
                if self._worktree_manager is not None
                else None
            )
            violations: tuple[str, ...] = ()
            try:
                result = run_budgeted(
                    self._store,
                    owner,
                    config.budget,
                    runner,
                    RunRequest(
                        workspace_dir=repo_path,
                        prompt=resolved_prompt,
                        model=model,
                        timeout_sec=config.timeouts.agent_timeout_sec,
                        read_only=True,
                    )
                )
            finally:
                if snapshot is not None and self._worktree_manager is not None:
                    if guard_fn is not None:
                        guard_fn()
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

    def list_sessions(
        self,
        status: DiscoveryStatus | None = None,
        limit: int = 50,
    ) -> list[DiscoverySessionRecord]:
        """List Discovery sessions ordered by most recently updated."""
        return self._store.list_discovery_sessions(status=status, limit=limit)

    def set_session_backlog_item(
        self,
        session_id: str,
        backlog_item_id: str | None,
    ) -> DiscoverySessionRecord:
        """Link or unlink a Discovery session with a backlog item id."""
        return self._store.set_discovery_backlog_item(session_id, backlog_item_id)

    def start_session(
        self,
        *,
        chat_id: int,
        repo_alias: str,
        repo_path: Path,
        initial_idea: str,
        config: FactoryConfig,
        allow_multiple_active: bool = False,
        backlog_item_id: str | None = None,
        extra_prompt_instructions: str | None = None,
    ) -> tuple[DiscoverySessionRecord, str]:
        """Start a new read-only Discovery session and execute turn 1."""
        cleaned_idea = initial_idea.strip()
        if not cleaned_idea:
            raise ValueError("Initial idea must not be empty.")

        if not allow_multiple_active:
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
        session_id = f"disc-{uuid.uuid4().hex[:8]}"
        title = _synthesize_title(cleaned_idea)
        self._emit_discovery_event(
            event_type="discovery_turn_started",
            session_id=session_id,
            repo_path=str(resolved_repo),
            title=title,
            message="Starting discovery turn 1.",
            status=TaskStatus.RUNNING,
        )
        ops_bundle, ops_prompt = self._resolve_discovery_operational_context(
            repo_path=resolved_repo,
            repo_alias=repo_alias,
            task_text=cleaned_idea,
            config=config,
            allow_probes=True,
        )
        invariants_prompt = format_discovery_invariants_context(
            active_acceptance_scenarios(config.acceptance)
        )
        try:
            result = self._run_read_only_turn(
                owner=backlog_item_id or session_id,
                repo_path=resolved_repo,
                prompt=lambda: build_discovery_prompt(
                    repo_path=resolved_repo,
                    initial_idea=cleaned_idea,
                    turns=(),
                    user_message=cleaned_idea,
                    extra_prompt_instructions=extra_prompt_instructions,
                    operational_context=ops_prompt,
                    available_invariants=invariants_prompt,
                    live_context=self._build_live_context_block(
                        repo_path=resolved_repo,
                        repo_alias=repo_alias,
                        config=config,
                    ),
                ),
                config=config,
                sync_with_remote=True,
            )
        except Exception as exc:
            self._emit_discovery_event(
                event_type="discovery_turn_completed",
                session_id=session_id,
                repo_path=str(resolved_repo),
                title=title,
                message=f"Discovery turn failed: {exc}",
                status=TaskStatus.FAILED,
            )
            raise
        visible_reply, latest_brief, latest_split = parse_discovery_response_full(result.output)

        self._store.create_discovery_session(
            session_id=session_id,
            chat_id=chat_id,
            repo_alias=repo_alias,
            repo_path=str(resolved_repo),
            initial_idea=cleaned_idea,
            backlog_item_id=backlog_item_id,
        )
        self._store.append_discovery_turn(session_id, "user", cleaned_idea)
        updated = self._store.append_discovery_turn(
            session_id,
            "assistant",
            visible_reply,
            latest_brief=latest_brief,
            latest_split=latest_split,
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
            cached_tokens=result.cached_tokens,
            cost_usd=result.cost_usd,
        )
        self._cache_session_ops_bundle(session_id, ops_bundle)
        self._emit_discovery_event(
            event_type="discovery_turn_completed",
            session_id=session_id,
            repo_path=str(resolved_repo),
            title=_synthesize_title(cleaned_idea, latest_brief),
            message="Discovery turn 1 completed.",
            status=TaskStatus.COMPLETED,
            cost_usd=updated.total_cost_usd,
        )
        return updated, visible_reply

    def _resolve_session_extra_instructions(self, session: DiscoverySessionRecord) -> str | None:
        if not session.backlog_item_id:
            return None
        get_item_fn = getattr(self._store, "get_backlog_item", None)
        if not callable(get_item_fn):
            return None
        try:
            item = get_item_fn(session.backlog_item_id)
        except Exception:
            return None
        if getattr(item, "kind", None) == BacklogItemKind.PHASE:
            return _PHASE_SPLIT_INSTRUCTIONS
        return None

    def _execute_reply(
        self,
        *,
        session: DiscoverySessionRecord,
        cleaned_msg: str,
        config: FactoryConfig,
    ) -> tuple[DiscoverySessionRecord, str]:
        if session.status != DiscoveryStatus.ACTIVE:
            raise InvalidStateTransitionError(
                f"Discovery session '{session.session_id}' is {session.status.value}, not ACTIVE."
            )
        repo_path = Path(session.repo_path)
        title = _synthesize_title(session.initial_idea, session.latest_brief)
        self._emit_discovery_event(
            event_type="discovery_turn_started",
            session_id=session.session_id,
            repo_path=session.repo_path,
            title=title,
            message="Running discovery reply turn.",
            status=TaskStatus.RUNNING,
            cost_usd=session.total_cost_usd,
        )
        task_text = "\n".join(
            [
                session.initial_idea,
                *(turn.content for turn in session.turns if turn.role == "user"),
                cleaned_msg,
            ]
        )
        ops_bundle, ops_prompt = self._resolve_discovery_operational_context(
            repo_path=repo_path,
            repo_alias=session.repo_alias,
            task_text=task_text,
            config=config,
            allow_probes=True,
        )
        invariants_prompt = format_discovery_invariants_context(
            active_acceptance_scenarios(config.acceptance)
        )
        try:
            result = self._run_read_only_turn(
                owner=session.session_id,
                repo_path=repo_path,
                prompt=lambda: build_discovery_prompt(
                    repo_path=repo_path,
                    initial_idea=session.initial_idea,
                    turns=session.turns,
                    user_message=cleaned_msg,
                    extra_prompt_instructions=self._resolve_session_extra_instructions(session),
                    operational_context=ops_prompt,
                    available_invariants=invariants_prompt,
                    live_context=self._build_live_context_block(
                        repo_path=repo_path,
                        repo_alias=session.repo_alias,
                        config=config,
                    ),
                ),
                config=config,
                sync_with_remote=True,
            )
        except Exception as exc:
            self._emit_discovery_event(
                event_type="discovery_turn_completed",
                session_id=session.session_id,
                repo_path=session.repo_path,
                title=title,
                message=f"Discovery turn failed: {exc}",
                status=TaskStatus.FAILED,
                cost_usd=session.total_cost_usd,
            )
            raise
        visible_reply, latest_brief, latest_split = parse_discovery_response_full(result.output)

        self._store.append_discovery_turn(session.session_id, "user", cleaned_msg)
        updated = self._store.append_discovery_turn(
            session.session_id,
            "assistant",
            visible_reply,
            latest_brief=latest_brief,
            latest_split=latest_split,
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
            cached_tokens=result.cached_tokens,
            cost_usd=result.cost_usd,
        )
        self._cache_session_ops_bundle(session.session_id, ops_bundle)
        self._emit_discovery_event(
            event_type="discovery_turn_completed",
            session_id=session.session_id,
            repo_path=session.repo_path,
            title=_synthesize_title(session.initial_idea, updated.latest_brief),
            message="Discovery reply turn completed.",
            status=TaskStatus.COMPLETED,
            cost_usd=updated.total_cost_usd,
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

        return self._execute_reply(session=session, cleaned_msg=cleaned_msg, config=config)

    def reply_session_by_id(
        self,
        session_id: str,
        message: str,
        config: FactoryConfig,
    ) -> tuple[DiscoverySessionRecord, str]:
        """Continue an explicit Discovery session by session_id."""
        cleaned_msg = message.strip()
        if not cleaned_msg:
            raise ValueError("Discovery reply message must not be empty.")

        session = self._store.get_discovery_session(session_id)
        if session is None:
            raise LookupError(f"Discovery session '{session_id}' not found.")

        return self._execute_reply(session=session, cleaned_msg=cleaned_msg, config=config)

    def compose_session_task_brief(
        self,
        session: DiscoverySessionRecord,
        *,
        config: FactoryConfig,
        item: BacklogItemRecord | None = None,
        parent: BacklogItemRecord | None = None,
    ) -> str:
        """Resolve cached/non-probing operational context and compose the full task brief."""
        ops_bundle = self._session_ops_bundles.get(session.session_id)
        if ops_bundle is None:
            task_text = "\n".join(
                [
                    session.initial_idea,
                    *(turn.content for turn in session.turns if turn.role == "user"),
                ]
            )
            ops_bundle, _ = self._resolve_discovery_operational_context(
                repo_path=Path(session.repo_path),
                repo_alias=session.repo_alias,
                task_text=task_text,
                config=config,
                allow_probes=False,
            )
        return compose_discovery_task_brief(
            session,
            item=item,
            parent=parent,
            ops_bundle=ops_bundle,
        )

    def confirm_session(
        self,
        *,
        session_id: str,
        config: FactoryConfig,
        pause_after_spec: bool = False,
        workflow_name: str | None = None,
        model_preset: str | None = None,
        role_overrides: Mapping[str, RoleRoutingConfig] | str | None = None,
        agreement: Agreement | None = None,
        enable_refuter: bool = False,
    ) -> tuple[DiscoverySessionRecord, TaskRecord]:
        """Synthesize brief and enqueue a pipeline task from an ACTIVE Discovery session.

        Without `agreement` the task is assisted: launching is not confirming its contract.
        """
        session = self._store.get_discovery_session(session_id)
        if session is None:
            raise LookupError(f"Discovery session '{session_id}' not found.")
        if session.status == DiscoveryStatus.CONFIRMED and session.created_task_id:
            get_task = getattr(self._store, "get_task", None)
            task = get_task(session.created_task_id) if callable(get_task) else None
            if task is None or Path(task.repo_path).resolve() != Path(session.repo_path).resolve():
                raise InvalidStateTransitionError(
                    "Confirmed Discovery task is missing or inconsistent."
                )
            find_item = getattr(self._store, "find_backlog_item_for_task", None)
            if session.backlog_item_id:
                get_item = getattr(self._store, "get_backlog_item", None)
                item = None
                if callable(get_item):
                    try:
                        item = get_item(session.backlog_item_id)
                    except LookupError:
                        item = None
                if (
                    item is None
                    or item.kind != BacklogItemKind.FEATURE
                    or item.repo_alias != session.repo_alias
                    or Path(item.repo_path).resolve() != Path(session.repo_path).resolve()
                    or item.task_id != task.task_id
                    or item.discovery_session_id != session_id
                ):
                    raise InvalidStateTransitionError(
                        "Confirmed Discovery backlink is inconsistent."
                    )
                if callable(find_item):
                    owner_id = find_item(task)
                    if owner_id is not None and owner_id != item.item_id:
                        raise InvalidStateTransitionError(
                            "Confirmed task belongs to another backlog item."
                        )
            elif callable(find_item) and find_item(task) is not None:
                raise InvalidStateTransitionError(
                    "Confirmed task belongs to another backlog item."
                )
            self._require_same_agreement(task, agreement)
            return session, task
        if session.status != DiscoveryStatus.ACTIVE:
            raise InvalidStateTransitionError(
                f"Discovery session '{session_id}' is {session.status.value}, not ACTIVE."
            )

        title = _synthesize_title(session.initial_idea, session.latest_brief)
        item = None
        parent = None
        if session.backlog_item_id:
            get_item = getattr(self._store, "get_backlog_item", None)
            if not callable(get_item):
                raise InvalidStateTransitionError("Backlog store is unavailable.")
            try:
                item = get_item(session.backlog_item_id)
            except LookupError as exc:
                raise InvalidStateTransitionError("Linked backlog item is missing.") from exc
            if item.kind == BacklogItemKind.PHASE:
                raise ValueError(
                    f"Backlog item '{item.item_id}' is a phase and cannot be launched directly; "
                    "split it into child specs or launch its child features."
                )
            if item.parent_id:
                try:
                    parent = get_item(item.parent_id)
                except LookupError:
                    parent = None
            title = item.title
        context_brief = self.compose_session_task_brief(
            session,
            config=config,
            item=item,
            parent=parent,
        )
        task = self._orchestrator.enqueue_task(
            repo_path=Path(session.repo_path),
            title=title,
            config=config,
            context_brief=context_brief,
            pause_after_spec=pause_after_spec,
            workflow_name=workflow_name,
            model_preset=model_preset,
            role_overrides=role_overrides,
            origin_item=item,
            origin_session=session,
            agreement=agreement,
            enable_refuter=enable_refuter,
        )
        self._require_same_agreement(task, agreement)
        self._session_ops_bundles.pop(session_id, None)
        completed = self._store.get_discovery_session(session_id)
        if completed is None:
            raise LookupError(f"Discovery session '{session_id}' disappeared.")
        return completed, task

    @staticmethod
    def _require_same_agreement(task: TaskRecord, agreement: Agreement | None) -> None:
        """An earlier launch must not pass for the confirmation of something else."""
        if agreement is None or repeats(task.contract_json, agreement):
            return
        frozen = load_contract(task.contract_json)
        if agreement.confirm or frozen is None or not same_terms(frozen, agreement):
            raise ContractConflictError(
                f"Esta conversación ya lanzó la tarea {task.task_id} con otro contrato."
            )

    def preview_contract(
        self, session: DiscoverySessionRecord, config: FactoryConfig
    ) -> tuple[TaskContract, str]:
        """Draft that launching this session now would freeze, and the revision of its texts."""
        get_item = getattr(self._store, "get_backlog_item", None)
        linked = session.backlog_item_id and callable(get_item)
        item = get_item(session.backlog_item_id) if linked else None
        title = (
            item.title if item else _synthesize_title(session.initial_idea, session.latest_brief)
        )
        draft = draft_contract(title, None, config, item=item, session=session)
        return draft, source_revision(None, item, session)

    def discard_session(self, session_id: str) -> DiscoverySessionRecord:
        """Discard an ACTIVE Discovery session without enqueuing a task."""
        session = self._store.get_discovery_session(session_id)
        if session is None:
            raise LookupError(f"Discovery session '{session_id}' not found.")
        self._session_ops_bundles.pop(session_id, None)
        return self._store.complete_discovery_session(session_id, DiscoveryStatus.DISCARDED)

    def _ensure_task_safe_for_qa(self, task_id: str) -> None:
        get_task_fn = getattr(self._store, "get_task", None)
        if not callable(get_task_fn):
            orch_store = getattr(self._orchestrator, "_store", None)
            get_task_fn = getattr(orch_store, "get_task", None)
        if callable(get_task_fn):
            fresh = get_task_fn(task_id)
            if fresh is not None and fresh.status in {TaskStatus.RUNNING, TaskStatus.QUEUED}:
                raise InvalidStateTransitionError(
                    f"Cannot run read-only Q&A while task '{task_id}' is {fresh.status.value}."
                )

    def ask_task_question(
        self,
        task: TaskRecord,
        question: str,
        *,
        config: FactoryConfig,
        step_runs: Sequence[StepRunRecord] = (),
        diff_text: str | None = None,
        evidence: VerificationEvidence | None = None,
    ) -> TaskQuestionAnswer:
        """Answer a natural-language question about a task in strict read-only mode."""
        cleaned_q = question.strip()
        if not cleaned_q:
            raise ValueError("Question must not be empty.")
        if task.status in {TaskStatus.RUNNING, TaskStatus.QUEUED}:
            raise InvalidStateTransitionError(
                f"Cannot run read-only Q&A while task '{task.task_id}' is {task.status.value}."
            )

        workspace_dir = Path(task.repo_path)
        if task.worktree_path:
            wt_candidate = Path(task.worktree_path)
            if wt_candidate.is_dir():
                workspace_dir = wt_candidate

        prompt = build_task_qa_prompt(
            task=task,
            workspace_dir=workspace_dir,
            question=cleaned_q,
            step_runs=step_runs,
            diff_text=diff_text,
            evidence=evidence,
        )
        result = self._run_read_only_turn(
            owner=task.task_id,
            repo_path=workspace_dir,
            prompt=prompt,
            config=config,
            guard_fn=lambda: self._ensure_task_safe_for_qa(task.task_id),
        )
        return TaskQuestionAnswer(
            task_id=task.task_id,
            answer=sanitize_mobile_text(result.output.strip()),
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
            cached_tokens=result.cached_tokens,
            cost_usd=result.cost_usd,
            runner=result.runner,
            model=result.model,
        )
