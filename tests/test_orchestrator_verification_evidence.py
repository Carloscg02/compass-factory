"""End-to-end TDD tests for Spec 11 verification evidence, anti-gaming, PRs, Telegram, and CLI."""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from order_contract_support import confirmed
from typer.testing import CliRunner

from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.notifiers import (
    CompositeNotifier,
    JsonlFileNotifier,
    TelegramNotifier,
)
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.adapters.workflow_loader import FileWorkflowLoader
from compass_factory.cli import app
from compass_factory.core.models import (
    DeliveryConfig,
    FactoryConfig,
    GitSyncConfig,
    NotificationEvent,
    PipelineStageConfig,
    PrDeliveryResult,
    RiskPolicyConfig,
    RoleRoutingConfig,
    RunRequest,
    RunResult,
    RunStatus,
    StageKind,
    TaskStatus,
    TelegramInlineButton,
    TelegramUpdate,
    TimeoutConfig,
    VerificationCommands,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.core.registry import RunnerRegistry
from compass_factory.core.telegram_bot import TelegramBotService
from compass_factory.core.verification import deserialize_verification_evidence

cli_runner = CliRunner()


class FakeAgentRunner:
    def __init__(self, name: str, handler: Callable[[RunRequest, int], RunResult]) -> None:
        self.name = name
        self._handler = handler
        self.calls: list[RunRequest] = []

    def run(self, request: RunRequest) -> RunResult:
        self.calls.append(request)
        return self._handler(request, len(self.calls))


class FakePrDelivery:
    def __init__(self, pr_url: str = "https://github.com/org/repo/pull/55") -> None:
        self.pr_url = pr_url
        self.calls: list[dict[str, Any]] = []

    def deliver_pr(
        self,
        *,
        worktree_path: Path,
        branch_name: str,
        title: str,
        body: str,
        delivery_config: DeliveryConfig,
        draft: bool,
        auto_merge: bool,
        existing_pr_url: str | None = None,
        **_governance: object,
    ) -> PrDeliveryResult:
        self.calls.append(
            {
                "worktree_path": worktree_path,
                "branch_name": branch_name,
                "title": title,
                "body": body,
                "draft": draft,
                "auto_merge": auto_merge,
                "existing_pr_url": existing_pr_url,
            }
        )
        action = "draft_created" if draft else ("pr_merged" if auto_merge else "pr_ready")
        return PrDeliveryResult(
            branch_name=branch_name,
            pr_url=self.pr_url,
            draft=draft,
            merged=auto_merge and not draft,
            action=action,
        )


class RecordingTelegramClient:
    def __init__(self, updates: list[TelegramUpdate] | None = None) -> None:
        self.updates = list(updates or [])
        self.sent_messages: list[dict[str, Any]] = []
        self.callback_answers: list[dict[str, Any]] = []

    def get_updates(
        self,
        *,
        offset: int | None = None,
        timeout_sec: int = 20,
    ) -> list[TelegramUpdate]:
        del offset, timeout_sec
        batch = self.updates
        self.updates = []
        return batch

    def send_message(
        self,
        chat_id: int,
        text: str,
        *,
        inline_keyboard: tuple[tuple[TelegramInlineButton, ...], ...] = (),
    ) -> int:
        self.sent_messages.append(
            {"chat_id": chat_id, "text": text, "inline_keyboard": inline_keyboard}
        )
        return len(self.sent_messages)

    def answer_callback_query(self, callback_query_id: str, text: str | None = None) -> None:
        self.callback_answers.append({"callback_query_id": callback_query_id, "text": text})


class RecordingNotifier:
    def __init__(self) -> None:
        self.events: list[NotificationEvent] = []

    def notify(self, event: NotificationEvent) -> None:
        self.events.append(event)


def _init_git_repo(repo_path: Path) -> None:
    repo_path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.name", "Test User"], cwd=repo_path, check=True, capture_output=True
    )
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )
    (repo_path / "app.py").write_text(
        "def add(a: int, b: int) -> int:\n    return a + b\n",
        encoding="utf-8",
    )
    (repo_path / "tests").mkdir()
    (repo_path / "tests" / "test_app.py").write_text(
        "from app import add\n\ndef test_add() -> None:\n    assert add(1, 2) == 3\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "Initial commit"], cwd=repo_path, check=True, capture_output=True
    )


def _make_config(
    tmp_path: Path,
    *,
    test_cmd: str | None = None,
    e2e_cmd: str = "N/A",
    auto_merge_low_risk: bool = True,
    delivery_enabled: bool = True,
) -> FactoryConfig:
    stages = (
        PipelineStageConfig(id="build", kind=StageKind.AGENT, role="builder"),
        PipelineStageConfig(
            id="check",
            kind=StageKind.COMMAND,
            commands=("test_cmd", "lint_cmd", "e2e_cmd"),
            on_failure_goto="build",
            max_retries=1,
        ),
        PipelineStageConfig(
            id="code_audit",
            kind=StageKind.AGENT,
            role="auditor",
            read_only=True,
            audit_verdict=True,
            on_failure_goto="build",
            max_retries=1,
        ),
        PipelineStageConfig(id="risk_gate", kind=StageKind.GATE, read_only=True),
    )
    return FactoryConfig(
        db_path=tmp_path / "factory.db",
        worktree_base_dir=tmp_path / "worktrees",
        brain_path=None,
        commands=VerificationCommands(
            worktree_setup_cmd="N/A",
            test_cmd=test_cmd or f'"{sys.executable}" -m pytest -q',
            lint_cmd="N/A",
            e2e_cmd=e2e_cmd,
        ),
        roles={
            "builder": RoleRoutingConfig(runner="fake-builder", model="build-m"),
            "auditor": RoleRoutingConfig(runner="fake-auditor", model="audit-m"),
        },
        stages=stages,
        timeouts=TimeoutConfig(agent_timeout_sec=30, command_timeout_sec=30),
        risk_policy=RiskPolicyConfig(auto_merge_low_risk=auto_merge_low_risk),
        git_sync=GitSyncConfig(fetch_before_worktree=False, merge_before_push=False),
        delivery=DeliveryConfig(enabled=delivery_enabled, draft_on_high_risk=True),
    )


def test_tampering_grounds_auditor_forces_high_risk_pr_jsonl_telegram_and_cli(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    events_file = tmp_path / "events.jsonl"
    tg_client = RecordingTelegramClient()
    mem_notifier = RecordingNotifier()
    notifier = CompositeNotifier(
        [
            mem_notifier,
            JsonlFileNotifier(events_file),
            TelegramNotifier(tg_client, chat_ids=[1001]),
        ]
    )
    pr_delivery = FakePrDelivery(pr_url="https://github.com/org/repo/pull/88")
    cfg = _make_config(
        tmp_path,
        test_cmd=f'"{sys.executable}" -c "print(\'tests ok\')"',
        e2e_cmd=f'"{sys.executable}" -c "print(\'e2e ok\')"',
        auto_merge_low_risk=True,
    )
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()

    def build_handler(req: RunRequest, _n: int) -> RunResult:
        # Builder weakens existing test by deleting lines and adding skip marker
        (req.workspace_dir / "tests" / "test_app.py").write_text(
            "import pytest\n\n"
            "@pytest.mark.skip(reason='skip')\n"
            "def test_add() -> None:\n"
            "    assert False\n",
            encoding="utf-8",
        )
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="All tests pass!")

    auditor_prompts: list[str] = []

    def audit_handler(req: RunRequest, _n: int) -> RunResult:
        auditor_prompts.append(req.prompt)
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED")

    registry = RunnerRegistry()
    registry.register("fake-builder", FakeAgentRunner("fake-builder", build_handler))
    registry.register("fake-auditor", FakeAgentRunner("fake-auditor", audit_handler))

    orch = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(cfg.worktree_base_dir),
        runner_registry=registry,
        checker=SubprocessChecker(),
        notifier=notifier,
        pr_delivery=pr_delivery,
        workflow_loader=FileWorkflowLoader(),
    )

    task = orch.enqueue_task(repo, "Fix add behavior", cfg, task_id="task-tamper-1")
    result = orch.run_task(task.task_id, repo, cfg)

    # Even with auto_merge_low_risk=True and small diff, tampering forces HIGH_RISK
    assert result.status == TaskStatus.AWAITING_APPROVAL
    assert result.pr_url == "https://github.com/org/repo/pull/88"

    # CA-3: Auditor prompt grounded with executed checks, tampering alert, and Skeptic rule
    assert len(auditor_prompts) == 1
    assert "Verification & Evidence Context:" in auditor_prompts[0]
    assert "tests ok" in auditor_prompts[0]
    assert "e2e ok" in auditor_prompts[0]
    assert "Anti-Gaming Diff Inspection: FLAGGED" in auditor_prompts[0]
    assert "Skeptic" in auditor_prompts[0]

    # CA-4: SQLite persists VerificationEvidence with risk_level=high_risk and tampering=True
    saved = store.get_task("task-tamper-1")
    assert saved is not None
    evidence = deserialize_verification_evidence(saved.verification_evidence_json)
    assert evidence is not None
    assert len(evidence.checks) == 2
    assert evidence.tampering.flagged is True
    assert evidence.risk_level is not None and evidence.risk_level.value == "high_risk"

    # CA-4: Draft PR body includes ## Verification Evidence
    assert len(pr_delivery.calls) == 1
    assert pr_delivery.calls[0]["draft"] is True
    pr_body = pr_delivery.calls[0]["body"]
    assert "## Verification Evidence" in pr_body
    assert "FLAGGED" in pr_body
    assert "high_risk" in pr_body

    # CA-4: events.jsonl has nested evidence object on task_awaiting_approval
    lines = [json.loads(line) for line in events_file.read_text(encoding="utf-8").splitlines()]
    approval_events = [line for line in lines if line["event_type"] == "task_awaiting_approval"]
    assert len(approval_events) == 1
    assert isinstance(approval_events[0]["evidence"], dict)
    assert approval_events[0]["evidence"]["tampering"]["flagged"] is True

    # CA-5: TelegramNotifier message includes compact evidence summary
    assert len(tg_client.sent_messages) == 1
    assert "FLAGGED" in tg_client.sent_messages[0]["text"]

    # CA-5: TelegramBotService /status <task-id> shows evidence summary
    tg_client.updates = [TelegramUpdate(update_id=1, chat_id=1001, text="/status task-tamper-1")]
    bot = TelegramBotService(
        client=tg_client,
        store=store,
        orchestrator=orch,
        config_resolver=lambda _r: cfg,
        allowed_chat_ids=(1001,),
        default_repo=repo,
    )
    bot.poll_once()
    status_msg = tg_client.sent_messages[-1]["text"]
    assert "task-tamper-1" in status_msg
    assert "FLAGGED" in status_msg
    assert "high_risk" in status_msg

    # CA-5: CLI factory status <id> and factory status <id> --json
    cli_human = cli_runner.invoke(app, ["status", "task-tamper-1", "--db", str(cfg.db_path)])
    assert cli_human.exit_code == 0
    assert "verification_evidence" in cli_human.stdout
    assert "FLAGGED" in cli_human.stdout

    cli_json = cli_runner.invoke(
        app, ["status", "task-tamper-1", "--db", str(cfg.db_path), "--json"]
    )
    assert cli_json.exit_code == 0
    parsed = json.loads(cli_json.stdout)
    assert parsed["task_id"] == "task-tamper-1"
    assert parsed["verification_evidence"]["tampering"]["flagged"] is True
    assert parsed["verification_evidence"]["risk_level"] == "high_risk"


def test_exception_report_emitted_on_check_failure_exhaustion(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    tg_client = RecordingTelegramClient()
    mem_notifier = RecordingNotifier()
    notifier = CompositeNotifier([mem_notifier, TelegramNotifier(tg_client, chat_ids=[1001])])
    cfg = _make_config(
        tmp_path,
        test_cmd=(
            f'"{sys.executable}" -c "import sys; sys.stderr.write(\'boom failure\'); sys.exit(2)"'
        ),
        delivery_enabled=False,
    )
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()

    registry = RunnerRegistry()
    registry.register(
        "fake-builder",
        FakeAgentRunner(
            "fake-builder",
            lambda _r, _n: RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok"),
        ),
    )
    registry.register(
        "fake-auditor",
        FakeAgentRunner(
            "fake-auditor",
            lambda _r, _n: RunResult(
                status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED"
            ),
        ),
    )

    orch = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(cfg.worktree_base_dir),
        runner_registry=registry,
        checker=SubprocessChecker(),
        notifier=notifier,
    )

    task = orch.enqueue_task(repo, "Broken tests", cfg, task_id="task-fail-1")
    failed = orch.run_task(task.task_id, repo, cfg)

    assert failed.status == TaskStatus.FAILED
    fail_events = [e for e in mem_notifier.events if e.event_type == "task_review_paused"]
    assert len(fail_events) == 1
    assert "Exception Report" in fail_events[0].message
    assert "boom failure" in fail_events[0].message
    assert fail_events[0].evidence is not None
    assert fail_events[0].evidence.all_checks_passed is False
    assert "Exception Report" in tg_client.sent_messages[-1]["text"]


def test_clean_tdd_addition_auto_merges_with_pr_evidence_and_resumes_evidence_across_cooldown(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    subprocess.run(
        ["git", "remote", "add", "origin", "https://github.com/org/repo.git"],
        cwd=repo,
        check=True,
    )
    pr_delivery = FakePrDelivery(pr_url="https://github.com/org/repo/pull/99")
    cfg = _make_config(
        tmp_path,
        test_cmd=f'"{sys.executable}" -c "print(\'ok\')"',
        auto_merge_low_risk=True,
        delivery_enabled=True,
    )
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()

    def build_handler(req: RunRequest, _n: int) -> RunResult:
        # Clean new test + clean new module -> zero tampering
        (req.workspace_dir / "feature.py").write_text("VALUE = 10\n", encoding="utf-8")
        (req.workspace_dir / "tests" / "test_feature.py").write_text(
            "from feature import VALUE\n\ndef test_val() -> None:\n    assert VALUE == 10\n",
            encoding="utf-8",
        )
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Built cleanly")

    audit_calls = {"n": 0}
    auditor_prompts: list[str] = []

    def audit_handler(req: RunRequest, _n: int) -> RunResult:
        audit_calls["n"] += 1
        if audit_calls["n"] == 1:
            return RunResult(
                status=RunStatus.COOLDOWN,
                exit_code=1,
                output="",
                retry_after_sec=1,
                error="429 rate limit",
            )
        auditor_prompts.append(req.prompt)
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED")

    registry = RunnerRegistry()
    registry.register("fake-builder", FakeAgentRunner("fake-builder", build_handler))
    registry.register("fake-auditor", FakeAgentRunner("fake-auditor", audit_handler))

    orch = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(cfg.worktree_base_dir),
        runner_registry=registry,
        checker=SubprocessChecker(),
        pr_delivery=pr_delivery,
    )

    task = orch.enqueue_task(
        repo, "Clean feature", cfg, task_id="task-clean-1", **confirmed("Clean feature", cfg)
    )
    paused = orch.run_task(task.task_id, repo, cfg)
    assert paused.status == TaskStatus.PAUSED_COOLDOWN

    # Resume after cooldown: persisted verification_evidence_json must still ground Auditor
    store.resume_from_cooldown(task.task_id)
    done = orch.run_task(task.task_id, repo, cfg)
    assert done.status == TaskStatus.COMPLETED
    assert len(auditor_prompts) == 1
    assert "Verification & Evidence Context:" in auditor_prompts[0]
    assert "Anti-Gaming Diff Inspection: CLEAN" in auditor_prompts[0]

    assert len(pr_delivery.calls) == 1
    assert pr_delivery.calls[0]["draft"] is False
    assert pr_delivery.calls[0]["auto_merge"] is True
    assert "## Verification Evidence" in pr_delivery.calls[0]["body"]
    assert "CLEAN" in pr_delivery.calls[0]["body"]
    assert "low_risk" in pr_delivery.calls[0]["body"]
