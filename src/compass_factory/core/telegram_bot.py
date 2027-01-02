"""Pure domain bidirectional Telegram governance service."""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from compass_factory.core.backlog import BacklogService
from compass_factory.core.discovery import DiscoveryService
from compass_factory.core.fsm import InvalidStateTransitionError
from compass_factory.core.models import (
    FactoryConfig,
    RoleRoutingConfig,
    TaskRecord,
    TaskStatus,
    TelegramInlineButton,
    TelegramPollSummary,
    TelegramUpdate,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.core.verification import (
    deserialize_verification_evidence,
    format_evidence_compact_summary,
)
from compass_factory.core.workflows import (
    RUNTIME_KEY_ACTIVE_PRESET,
    RUNTIME_KEY_ROLE_OVERRIDES,
    RUNTIME_SCOPE_GLOBAL,
    describe_effective_roles,
    deserialize_role_overrides,
    parse_role_override_spec,
    serialize_role_overrides,
)
from compass_factory.ports.task_store import TaskStorePort
from compass_factory.ports.telegram import TelegramApiError, TelegramClientPort
from compass_factory.ports.workflow_loader import WorkflowLoaderPort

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
        workflow_loader: WorkflowLoaderPort | None = None,
        global_workflows_dir: Path | None = None,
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
        self._workflow_loader = workflow_loader
        self._global_workflows_dir = global_workflows_dir
        self._pending_feedback: dict[int, str] = {}

    def _resolve_default_or_first_config(self) -> tuple[Path | None, FactoryConfig | None]:
        """Resolve config for default_repo or first configured repo alias, if available."""
        target: Path | None = self._default_repo
        if target is None and self._repo_aliases:
            first_alias = sorted(self._repo_aliases)[0]
            target = self._repo_aliases[first_alias]
        if target is None:
            return None, None
        return target, self._config_resolver(target)

    def _resolve_task_config(self, task_id: str) -> FactoryConfig | None:
        task = self._store.get_task(task_id)
        if task is None:
            return None
        return self._config_resolver(Path(task.repo_path))

    def _resolve_task_config_for_cancel(self, task_id: str) -> FactoryConfig | None:
        try:
            return self._resolve_task_config(task_id)
        except Exception:
            return None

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
            "/status [limit | task_id] - List recent tasks or inspect a task",
            "/logs <task_id> - Show task details and step runs",
            (
                "/run <alias> [--workflow <name>] [--preset <name>] "
                "[--model <role=runner:model>] [--depends-on <task_id>] [--refuter] <title>"
                " - Enqueue a task"
            ),
            "/workflows [alias] - List available workflow profiles",
            "/metrics [workflow] - Compare workflow execution metrics",
            "/models [set <role> <runner> <model> | reset [role]] - Inspect/override models",
            "/preset [name | reset] - Inspect or switch active model preset",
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
                "/approve <task_id> [--merge|--no-merge] [note] - Approve awaiting task",
                "/approve_merge <task_id> [note] - Approve awaiting task and merge PR",
                "/decide <task_id> <option_num> - Select pending decision option",
                "/feedback <task_id> <message> - Request changes on awaiting task",
                (
                    "/retry <task_id> [--stage <stage>] [--model <role=runner:model>] [note] "
                    "- Retry FAILED task"
                ),
                "/park <task_id> [reason] - Postpone FAILED task without losing work",
                "/cancel <task_id> [reason] - Cancel a task",
                "/abort - Cancel pending interactive feedback",
                f"Repo aliases: {aliases}",
                f"Default repo: {default_line}",
            ]
        )
        return "\n".join(lines)

    def _cmd_status(self, arg: str) -> str:
        cleaned = arg.strip()
        if cleaned:
            try:
                limit = int(cleaned)
            except ValueError:
                task = self._store.get_task(cleaned)
                if task is None:
                    raise LookupError(f"Task '{cleaned}' not found.") from None
                evidence = deserialize_verification_evidence(task.verification_evidence_json)
                lines = [
                    f"Task {task.task_id}: {task.title}",
                    f"Workflow: {task.workflow_name} | Status: {task.status.value} | "
                    f"Stage: {task.current_stage} | Cost: ${task.total_cost_usd:.4f}",
                ]
                if task.pr_url:
                    lines.append(f"PR: {task.pr_url}")
                if task.error:
                    lines.append(f"Error: {task.error}")
                lines.append(f"Evidence: {format_evidence_compact_summary(evidence)}")
                return "\n".join(lines)
            limit = max(1, min(limit, 50))
        else:
            limit = 10
        tasks = self._store.list_tasks(limit=limit)
        if not tasks:
            return "No tasks found."
        lines = ["Recent Tasks:"]
        for task in tasks:
            line = (
                f"- {task.task_id} [{task.status.value}] wf={task.workflow_name} "
                f"stage={task.current_stage} cost=${task.total_cost_usd:.4f}"
            )
            if task.model_preset:
                line += f" preset={task.model_preset}"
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
            f"Workflow: {task.workflow_name} | Status: {task.status.value} | "
            f"Stage: {task.current_stage} | Cost: ${task.total_cost_usd:.4f}",
        ]
        if task.model_preset:
            lines.append(f"Preset: {task.model_preset}")
        if task.role_overrides_json:
            lines.append(f"Role Overrides: {task.role_overrides_json}")
        if task.pr_url:
            lines.append(f"PR: {task.pr_url}")
        if task.depends_on_task_id:
            lines.append(f"Depends on: {task.depends_on_task_id}")
        if task.error:
            lines.append(f"Error: {task.error}")
        evidence = deserialize_verification_evidence(task.verification_evidence_json)
        if evidence is not None:
            lines.append(f"Evidence: {format_evidence_compact_summary(evidence)}")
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
    def _extract_run_flags(
        raw_arg: str,
    ) -> tuple[str | None, str | None, str | None, dict[str, RoleRoutingConfig], bool, str]:
        """Extract --workflow, --preset, --model, --depends-on, and --refuter flags from /run."""
        tokens = raw_arg.split()
        depends_on: str | None = None
        workflow_name: str | None = None
        model_preset: str | None = None
        role_overrides: dict[str, RoleRoutingConfig] = {}
        enable_refuter = False
        remaining: list[str] = []
        usage = (
            "Usage: /run <alias> [--workflow <name>] [--preset <name>] "
            "[--model <role=runner:model>] [--depends-on <task_id>] [--refuter] <title>"
        )

        def _read_value(flag: str, idx: int) -> tuple[str, int]:
            token = tokens[idx]
            if token.startswith(f"{flag}="):
                val = token.split("=", 1)[1].strip()
                if not val:
                    raise ValueError(f"Missing value for {flag}. {usage}")
                return val, idx + 1
            if idx + 1 >= len(tokens) or not tokens[idx + 1].strip():
                raise ValueError(f"Missing value for {flag}. {usage}")
            return tokens[idx + 1].strip(), idx + 2

        idx = 0
        while idx < len(tokens):
            token = tokens[idx]
            if token == "--refuter":
                enable_refuter = True
                idx += 1
                continue
            if token == "--depends-on" or token.startswith("--depends-on="):
                depends_on, idx = _read_value("--depends-on", idx)
                continue
            if token == "--workflow" or token.startswith("--workflow="):
                workflow_name, idx = _read_value("--workflow", idx)
                continue
            if token == "--preset" or token.startswith("--preset="):
                model_preset, idx = _read_value("--preset", idx)
                continue
            if token == "--model" or token.startswith("--model="):
                spec, idx = _read_value("--model", idx)
                role, routing = parse_role_override_spec(spec)
                role_overrides[role] = routing
                continue
            remaining.append(token)
            idx += 1
        return (
            depends_on,
            workflow_name,
            model_preset,
            role_overrides,
            enable_refuter,
            " ".join(remaining),
        )

    def _cmd_run(self, arg: str) -> str:
        (
            depends_on_task_id,
            workflow_name,
            model_preset,
            role_overrides,
            enable_refuter,
            cleaned_arg,
        ) = self._extract_run_flags(arg)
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
            workflow_name=workflow_name,
            model_preset=model_preset,
            role_overrides=role_overrides or None,
            enable_refuter=enable_refuter,
        )
        extras: list[str] = [f"workflow={created.workflow_name}"]
        if created.enable_refuter:
            extras.append("refuter=on")
        if created.model_preset:
            extras.append(f"preset={created.model_preset}")
        if created.depends_on_task_id:
            extras.append(f"depends_on={created.depends_on_task_id}")
        return (
            f"Enqueued {created.task_id} [{created.status.value}] "
            f"on {target_repo.name} ({', '.join(extras)}): {created.title}"
        )

    def _cmd_workflows(self, arg: str) -> str:
        if self._workflow_loader is None:
            return "Workflow loader is not configured."
        repo_path: Path | None = None
        cfg: FactoryConfig | None = None
        cleaned = arg.strip()
        if cleaned:
            if cleaned in self._repo_aliases:
                repo_path = self._repo_aliases[cleaned]
                cfg = self._config_resolver(repo_path)
            else:
                raise ValueError(f"Unknown repo alias '{cleaned}'.")
        else:
            repo_path, cfg = self._resolve_default_or_first_config()

        profiles = self._workflow_loader.list_workflows(
            repo_path=repo_path,
            workflows_dir=cfg.workflows_dir if cfg is not None else None,
            global_workflows_dir=self._global_workflows_dir,
        )
        if not profiles:
            return "No workflow profiles found."
        lines = ["Available Workflows:"]
        active_wf = cfg.workflow if cfg is not None else None
        for profile in profiles:
            marker = " *" if active_wf == profile.name else ""
            stages_chain = " -> ".join(s.id for s in profile.stages if s.enabled)
            lines.append(f"- {profile.name}{marker} ({profile.source}): {stages_chain}")
            if profile.description:
                lines.append(f"  {profile.description}")
        return "\n".join(lines)

    def _cmd_metrics(self, arg: str) -> str:
        tokens = arg.split()
        if len(tokens) > 1:
            raise ValueError("Usage: /metrics [workflow]")
        workflow_filter = tokens[0].strip() if tokens else None
        metrics = self._store.get_workflow_metrics(workflow_name=workflow_filter)
        if not metrics:
            if workflow_filter:
                return f"No metrics recorded for workflow '{workflow_filter}'."
            return "No workflow metrics recorded yet."

        lines = ["Workflow Metrics:"]
        for m in metrics:
            lines.append(
                f"- {m.workflow_name}: tasks={m.total_tasks} "
                f"(ok={m.completed_tasks}, fail={m.failed_tasks}, "
                f"cancel={m.cancelled_tasks}, active={m.active_tasks}) | "
                f"success={m.success_rate * 100:.0f}% | "
                f"cost=${m.total_cost_usd:.4f} (avg=${m.avg_cost_usd:.4f}) | "
                f"tokens={m.total_input_tokens}/{m.total_output_tokens}/{m.total_cached_tokens} | "
                f"avg_dur={m.avg_duration_sec:.1f}s | avg_steps={m.avg_step_runs:.1f}"
            )
        return "\n".join(lines)

    def _cmd_models(self, arg: str) -> str:
        tokens = arg.split()
        runners = self._orchestrator.list_registered_runners()
        repo_path, cfg = self._resolve_default_or_first_config()

        if not tokens:
            lines = [f"Registered Runners: {', '.join(runners) or '(none)'}"]
            if cfg is not None:
                if cfg.model_catalog:
                    lines.append("Model Catalog:")
                    for runner_name, models in sorted(cfg.model_catalog.items()):
                        lines.append(f"  - {runner_name}: {', '.join(models)}")
                runtime_settings = self._store.list_runtime_settings()
                eff_preset, eff_roles, sources = describe_effective_roles(
                    cfg,
                    repo_path=repo_path,
                    runtime_settings=runtime_settings,
                )
                lines.append(f"Active Preset: {eff_preset or '(none)'}")
                lines.append("Effective Roles:")
                for role_name, routing in sorted(eff_roles.items()):
                    src = sources.get(role_name, "base")
                    lines.append(
                        f"  - {role_name}: {routing.runner}:{routing.model} [{src}]"
                    )
            return "\n".join(lines)

        sub = tokens[0].lower()
        if sub == "set":
            if len(tokens) == 2 and "=" in tokens[1]:
                role, routing = parse_role_override_spec(tokens[1])
            elif len(tokens) == 4:
                role = tokens[1].strip()
                runner = tokens[2].strip()
                model = tokens[3].strip()
                if not role or not runner or not model:
                    raise ValueError("Usage: /models set <role> <runner> <model>")
                routing = RoleRoutingConfig(runner=runner, model=model)
            else:
                raise ValueError(
                    "Usage: /models set <role> <runner> <model> "
                    "or /models set <role>=<runner>:<model>"
                )
            if routing.runner not in runners:
                registered_str = ", ".join(runners) or "(none)"
                raise ValueError(
                    f"Unknown runner '{routing.runner}'. Registered: {registered_str}"
                )
            existing = deserialize_role_overrides(
                self._store.get_runtime_setting(RUNTIME_SCOPE_GLOBAL, RUNTIME_KEY_ROLE_OVERRIDES)
            )
            existing[role] = routing
            payload = serialize_role_overrides(existing)
            assert payload is not None
            self._store.set_runtime_setting(
                RUNTIME_SCOPE_GLOBAL, RUNTIME_KEY_ROLE_OVERRIDES, payload
            )
            return f"✅ Updated role '{role}' -> {routing.runner}:{routing.model} (scope: global)."

        if sub == "reset":
            if len(tokens) == 1:
                removed = self._store.delete_runtime_setting(
                    RUNTIME_SCOPE_GLOBAL, RUNTIME_KEY_ROLE_OVERRIDES
                )
                return (
                    "🔄 Cleared all global role model overrides."
                    if removed
                    else "No global role model overrides were set."
                )
            if len(tokens) == 2:
                role = tokens[1].strip()
                existing = deserialize_role_overrides(
                    self._store.get_runtime_setting(
                        RUNTIME_SCOPE_GLOBAL, RUNTIME_KEY_ROLE_OVERRIDES
                    )
                )
                if role not in existing:
                    return f"No global override set for role '{role}'."
                del existing[role]
                payload = serialize_role_overrides(existing)
                if payload is None:
                    self._store.delete_runtime_setting(
                        RUNTIME_SCOPE_GLOBAL, RUNTIME_KEY_ROLE_OVERRIDES
                    )
                else:
                    self._store.set_runtime_setting(
                        RUNTIME_SCOPE_GLOBAL, RUNTIME_KEY_ROLE_OVERRIDES, payload
                    )
                return f"🔄 Reset global override for role '{role}'."
            raise ValueError("Usage: /models reset [role]")

        raise ValueError("Usage: /models [set <role> <runner> <model> | reset [role]]")

    def _cmd_preset(
        self,
        arg: str,
    ) -> tuple[str, tuple[tuple[TelegramInlineButton, ...], ...]]:
        _repo_path, cfg = self._resolve_default_or_first_config()
        if cfg is None:
            raise ValueError("No repository configured to resolve presets.")
        cleaned = arg.strip()

        if not cleaned:
            runtime_settings = self._store.list_runtime_settings()
            eff_preset, _roles, _sources = describe_effective_roles(
                cfg,
                repo_path=_repo_path,
                runtime_settings=runtime_settings,
            )
            if not cfg.presets:
                return "No model presets configured in factory.yaml.", _NO_KEYBOARD
            lines = [f"Model Presets (active: {eff_preset or 'none'}):"]
            buttons: list[TelegramInlineButton] = []
            for name, preset in sorted(cfg.presets.items()):
                marker = " ✅" if name == eff_preset else ""
                desc = f" — {preset.description}" if preset.description else ""
                lines.append(f"- {name}{marker}{desc}")
                buttons.append(
                    TelegramInlineButton(
                        text=f"{'✅ ' if name == eff_preset else ''}{name}",
                        callback_data=f"preset:{name}",
                    )
                )
            rows: list[tuple[TelegramInlineButton, ...]] = [
                tuple(buttons[i : i + 2]) for i in range(0, len(buttons), 2)
            ]
            rows.append(
                (TelegramInlineButton(text="🔄 Reset preset", callback_data="preset:__clear__"),)
            )
            return "\n".join(lines), tuple(rows)

        if cleaned.lower() in {"reset", "clear"}:
            self._store.delete_runtime_setting(RUNTIME_SCOPE_GLOBAL, RUNTIME_KEY_ACTIVE_PRESET)
            return (
                "🔄 Cleared active model preset override (reverted to factory.yaml).",
                _NO_KEYBOARD,
            )

        if cleaned not in cfg.presets:
            available = ", ".join(sorted(cfg.presets)) or "(none)"
            raise ValueError(f"Unknown preset '{cleaned}'. Available: {available}")
        self._store.set_runtime_setting(
            RUNTIME_SCOPE_GLOBAL, RUNTIME_KEY_ACTIVE_PRESET, json.dumps(cleaned)
        )
        return f"✅ Active model preset set to '{cleaned}'.", _NO_KEYBOARD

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

    def _complete_approval(
        self,
        task_id: str,
        *,
        note: str | None = None,
        merge: bool | None = None,
        approved_by: str | None = None,
        expected_revision: str | None = None,
        allow_revision_prefix: bool = False,
    ) -> tuple[TaskRecord, str]:
        """Approve a task, sync linked backlog state if complete, and format reply."""
        before_delivery_count = sum(
            1
            for run in self._store.list_step_runs(task_id)
            if run.runner == "pr_delivery" and run.summary
        )
        cfg = self._resolve_task_config(task_id)
        updated = self._orchestrator.approve_task(
            task_id,
            note=note,
            config=cfg,
            merge=merge,
            approved_by=approved_by,
            expected_revision=expected_revision,
            allow_revision_prefix=allow_revision_prefix,
        )
        if updated.status == TaskStatus.COMPLETED and hasattr(self._store, "list_backlog_items"):
            BacklogService(store=self._store, orchestrator=self._orchestrator).sync_task_status(
                updated.task_id
            )
        msg = (
            f"✅ Task {updated.task_id} -> {updated.status.value} "
            f"(stage: {updated.current_stage})"
        )
        if updated.pr_url:
            msg += f"\nPR: {updated.pr_url}"
        delivery_runs = [
            run
            for run in self._store.list_step_runs(updated.task_id)
            if run.runner == "pr_delivery" and run.summary
        ]
        if len(delivery_runs) > before_delivery_count:
            msg += f"\nDelivery: {delivery_runs[-1].summary}"
        return updated, msg

    def _cmd_approve(
        self,
        arg: str,
        *,
        default_merge: bool | None = None,
        chat_id: int | None = None,
    ) -> str:
        stripped = arg.strip()
        if not stripped:
            usage = (
                "/approve_merge <task_id> [--revision <sha>] [note]"
                if default_merge is True
                else "/approve <task_id> [--merge|--no-merge] [--revision <sha>] [note]"
            )
            raise ValueError(f"Usage: {usage}")
        parts = stripped.split(None, 1)
        task_id = parts[0]
        rest = parts[1].strip() if len(parts) > 1 else ""
        merge = default_merge
        expected_revision: str | None = None
        while rest:
            opt_parts = rest.split(None, 1)
            token = opt_parts[0]
            remaining = opt_parts[1].strip() if len(opt_parts) > 1 else ""
            if token == "--merge":
                merge = True
                rest = remaining
            elif token == "--no-merge":
                if default_merge is True:
                    raise ValueError("--no-merge cannot be combined with /approve_merge.")
                merge = False
                rest = remaining
            elif token == "--revision":
                rev_parts = remaining.split(None, 1)
                if not rev_parts or not rev_parts[0].strip():
                    raise ValueError("--revision requires a commit SHA value.")
                expected_revision = rev_parts[0].strip()
                rest = rev_parts[1].strip() if len(rev_parts) > 1 else ""
            else:
                break
        note = rest or None
        actor = f"telegram:{chat_id}" if chat_id is not None else "telegram:operator"
        _, msg = self._complete_approval(
            task_id,
            note=note,
            merge=merge,
            approved_by=actor,
            expected_revision=expected_revision,
            allow_revision_prefix=bool(expected_revision and len(expected_revision) < 40),
        )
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
        cancelled = self._orchestrator.cancel_task(
            task_id, reason=reason, config=self._resolve_task_config_for_cancel(task_id)
        )
        return f"🛑 Task {cancelled.task_id} -> {cancelled.status.value} ({cancelled.error or ''})"

    def _cmd_retry(self, chat_id: int, arg: str) -> str:
        tokens = arg.strip().split()
        if not tokens:
            raise ValueError(
                "Usage: /retry <task_id> [--stage <stage_id>] [--model <role=runner:model>] "
                "[--pause <number>] [--max-corrections <number>] [note]"
            )
        task_id = tokens[0]
        target_stage: str | None = None
        role_overrides: dict[str, RoleRoutingConfig] = {}
        note_parts: list[str] = []
        numbers: dict[str, int] = {}
        idx = 1
        while idx < len(tokens):
            tok = tokens[idx]
            if tok == "--stage" and idx + 1 < len(tokens):
                target_stage = tokens[idx + 1].strip()
                idx += 2
                continue
            if tok.startswith("--stage="):
                target_stage = tok.split("=", 1)[1].strip()
                idx += 1
                continue
            if tok in {"--pause", "--max-corrections"} and idx + 1 < len(tokens):
                if not tokens[idx + 1].isdecimal():
                    raise ValueError(f"{tok} necesita un número.")
                numbers[tok] = int(tokens[idx + 1])
                idx += 2
                continue
            if tok == "--model" and idx + 1 < len(tokens):
                role_name, routing = parse_role_override_spec(tokens[idx + 1])
                role_overrides[role_name] = routing
                idx += 2
                continue
            if tok.startswith("--model="):
                role_name, routing = parse_role_override_spec(tok.split("=", 1)[1])
                role_overrides[role_name] = routing
                idx += 1
                continue
            note_parts.append(tok)
            idx += 1
        cfg = self._resolve_task_config(task_id)
        updated = self._orchestrator.retry_task(
            task_id,
            target_stage=target_stage,
            note=" ".join(note_parts) if note_parts else None,
            requested_by=f"telegram:{chat_id}",
            role_overrides=role_overrides or None,
            config=cfg,
            pause_id=numbers.get("--pause"),
            max_corrections=numbers.get("--max-corrections"),
        )
        return (
            f"🔄 Task {updated.task_id} -> {updated.status.value} "
            f"(stage: {updated.current_stage})."
        )

    def _cmd_park(self, chat_id: int, arg: str) -> str:
        parts = arg.strip().split(None, 1)
        if not parts:
            raise ValueError("Usage: /park <task_id> [reason]")
        task_id = parts[0]
        reason = parts[1].strip() if len(parts) > 1 else None
        parked = self._orchestrator.park_task(
            task_id, reason=reason, requested_by=f"telegram:{chat_id}"
        )
        return f"⏸️ Task {parked.task_id} parked ({parked.parked_reason or ''})."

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
        if cmd == "/workflows":
            return self._cmd_workflows(arg), _NO_KEYBOARD
        if cmd == "/metrics":
            return self._cmd_metrics(arg), _NO_KEYBOARD
        if cmd == "/models":
            return self._cmd_models(arg), _NO_KEYBOARD
        if cmd == "/preset":
            return self._cmd_preset(arg)
        if cmd in {"/new", "/discover"}:
            return self._cmd_new(chat_id, arg, cmd_name=cmd)
        if cmd == "/confirm":
            return self._cmd_confirm(chat_id, arg), _NO_KEYBOARD
        if cmd == "/discard":
            return self._cmd_discard(chat_id), _NO_KEYBOARD
        if cmd == "/approve":
            return self._cmd_approve(arg, chat_id=chat_id), _NO_KEYBOARD
        if cmd == "/approve_merge":
            return self._cmd_approve(arg, default_merge=True, chat_id=chat_id), _NO_KEYBOARD
        if cmd == "/decide":
            return self._cmd_decide(arg), _NO_KEYBOARD
        if cmd == "/feedback":
            return self._cmd_feedback(arg), _NO_KEYBOARD
        if cmd == "/retry":
            return self._cmd_retry(chat_id, arg), _NO_KEYBOARD
        if cmd == "/park":
            return self._cmd_park(chat_id, arg), _NO_KEYBOARD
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

        if action == "preset":
            if item_id == "__clear__":
                self._store.delete_runtime_setting(
                    RUNTIME_SCOPE_GLOBAL, RUNTIME_KEY_ACTIVE_PRESET
                )
                self._safe_answer_callback(callback_id, "Preset cleared")
                self._client.send_message(
                    update.chat_id,
                    "🔄 Cleared active model preset override (reverted to factory.yaml).",
                )
                return
            _repo_path, cfg = self._resolve_default_or_first_config()
            if cfg is None or item_id not in cfg.presets:
                raise ValueError(f"Unknown preset '{item_id}'.")
            self._store.set_runtime_setting(
                RUNTIME_SCOPE_GLOBAL, RUNTIME_KEY_ACTIVE_PRESET, json.dumps(item_id)
            )
            self._safe_answer_callback(callback_id, f"Preset: {item_id}")
            self._client.send_message(
                update.chat_id,
                f"✅ Active model preset set to '{item_id}'.",
            )
            return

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

        if action == "retry_stage":
            subparts = item_id.split(":", 1)
            if len(subparts) != 2 or not subparts[0].strip() or not subparts[1].strip():
                raise ValueError(f"Invalid retry_stage callback payload '{raw_data}'.")
            stage_id = subparts[0].strip()
            target_task_id, _, pause = subparts[1].strip().partition(":")
            cfg = self._resolve_task_config(target_task_id)
            updated = self._orchestrator.retry_task(
                target_task_id,
                target_stage=stage_id,
                requested_by=f"telegram:{update.chat_id}",
                config=cfg,
                pause_id=int(pause) if pause.isdecimal() else None,
            )
            self._safe_answer_callback(callback_id, f"Retrying {target_task_id} ({stage_id})")
            self._client.send_message(
                update.chat_id,
                f"🔄 Task {updated.task_id} -> {updated.status.value} (stage: {stage_id}).",
            )
            return

        if action == "retry_options":
            cfg = self._resolve_task_config(item_id)
            diag = self._orchestrator.diagnose_retry(item_id, config=cfg)
            lines = [
                (
                    f"🔎 Diagnóstico {diag.task_id}: "
                    f"causa={diag.failure_cause.value}, etapa={diag.failed_stage}"
                ),
                f"Motivo: {diag.failure_reason}",
                (
                    f"Intentos: {diag.total_attempts} | "
                    f"Rama: {diag.recoverable_changes.branch_name or '-'}"
                ),
                f"Recomendada: {diag.recommended_stage or '-'}",
            ]
            suffix = ""
            if diag.pause:
                suffix = f":{diag.pause['id']}"
                lines.append(
                    f"Pausa {diag.pause['id']}: cada botón permite una sola corrección. "
                    f"Más correcciones: /retry {diag.task_id} --pause {diag.pause['id']} "
                    "--max-corrections 2"
                )
                lines.extend(f"· {o['label']}: {o['description']}" for o in diag.pause["options"])
            if diag.order_change:
                lines.append(
                    "La ficha cambió después de encolar. El reintento usa el texto congelado:\n"
                    + diag.order_change[:800]
                )
            if diag.integrity.issues:
                lines.append(f"⚠️ Integridad: {'; '.join(diag.integrity.issues)}")
            stage_buttons = tuple(
                TelegramInlineButton(
                    text=("⭐ " if opt.recommended else "") + opt.stage_id,
                    callback_data=f"retry_stage:{opt.stage_id}:{diag.task_id}{suffix}",
                )
                for opt in diag.target_options[:4]
            )
            rows: list[tuple[TelegramInlineButton, ...]] = []
            if stage_buttons:
                rows.append(stage_buttons[:2])
                if len(stage_buttons) > 2:
                    rows.append(stage_buttons[2:4])
            rows.append(
                (TelegramInlineButton(text="⏸️ Aparcar", callback_data=f"park:{diag.task_id}"),)
            )
            self._safe_answer_callback(callback_id, f"Opciones para {diag.task_id}")
            self._client.send_message(
                update.chat_id,
                "\n".join(lines),
                inline_keyboard=tuple(rows),
            )
            return

        task_id = item_id
        if action == "retry":
            cfg = self._resolve_task_config(task_id)
            updated = self._orchestrator.retry_task(
                task_id,
                requested_by=f"telegram:{update.chat_id}",
                config=cfg,
            )
            self._safe_answer_callback(callback_id, f"Retrying {task_id}")
            self._client.send_message(
                update.chat_id,
                f"🔄 Task {updated.task_id} -> {updated.status.value} "
                f"(stage: {updated.current_stage}).",
            )
            return

        if action == "park":
            parked = self._orchestrator.park_task(
                task_id, requested_by=f"telegram:{update.chat_id}"
            )
            self._safe_answer_callback(callback_id, f"Parked {task_id}")
            self._client.send_message(
                update.chat_id,
                f"⏸️ Task {parked.task_id} aparcada sin perder cambios.",
            )
            return
        if action in {"approve", "approve_merge", "approve_only"}:
            expected_revision: str | None = None
            target_task_id = task_id
            if ":" in task_id:
                sub = task_id.split(":", 1)
                target_task_id = sub[0].strip()
                expected_revision = sub[1].strip() or None
            merge_flag = (
                True if action == "approve_merge" else False if action == "approve_only" else None
            )
            _updated, msg = self._complete_approval(
                target_task_id,
                merge=merge_flag,
                approved_by=f"telegram:{update.chat_id}",
                expected_revision=expected_revision,
                allow_revision_prefix=bool(expected_revision),
            )
            ack = (
                f"Approved & merging {target_task_id}"
                if action == "approve_merge"
                else f"Approved (PR only) {target_task_id}"
                if action == "approve_only"
                else f"Approved {target_task_id}"
            )
            self._safe_answer_callback(callback_id, ack)
            self._client.send_message(update.chat_id, msg)
            return

        if action == "cancel":
            cancelled = self._orchestrator.cancel_task(
                task_id, config=self._resolve_task_config_for_cancel(task_id)
            )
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
