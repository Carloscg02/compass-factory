"""TDD tests for Spec 13 T3: Orchestrator, WorktreeHygieneService, and CLI artifact flows."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from typer.testing import CliRunner

from compass_factory.adapters.config_loader import load_factory_config
from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.local_artifact_store import LocalArtifactStore
from compass_factory.adapters.notifiers import JsonlFileNotifier
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.cli import app
from compass_factory.core.hygiene import WorktreeHygieneService
from compass_factory.core.models import (
    ArtifactsConfig,
    CommandCheckResult,
    FactoryConfig,
    RiskPolicyConfig,
    RunRequest,
    RunResult,
    RunStatus,
    StageCheckReport,
    TaskStatus,
    VerificationCommands,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.core.registry import RunnerRegistry
from compass_factory.core.verification import deserialize_verification_evidence

cli_runner = CliRunner()


def _init_git_repo(repo_path: Path, *, e2e_cmd: str = "N/A") -> None:
    repo_path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.name", "Test User"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )
    (repo_path / "README.md").write_text("# Demo\n", encoding="utf-8")
    (repo_path / ".gitignore").write_text("test-results/\n")
    (repo_path / "factory.yaml").write_text(
        f"""
commands:
  test_cmd: "N/A"
  lint_cmd: "N/A"
  e2e_cmd: {json.dumps(e2e_cmd)}
stage_overrides:
  check:
    commands: ["e2e_cmd"]
""",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "Initial commit"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )


class _ScriptedRunner:
    def __init__(self, name: str = "stub", *, fail_first_e2e_fix_second: bool = False) -> None:
        self.name = name
        self.fail_first_e2e_fix_second = fail_first_e2e_fix_second
        self.build_calls = 0

    def run(self, request: RunRequest) -> RunResult:
        if "Stage: spec" in request.prompt:
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output="Spec ready\nDECISION: PROCEED",
                runner="stub",
                model="fast",
            )
        if "Stage: build" in request.prompt:
            self.build_calls += 1
            mode = "fail" if (self.fail_first_e2e_fix_second and self.build_calls == 1) else "pass"
            (request.workspace_dir / "feature.py").write_text(
                f"MODE = {mode!r}\n", encoding="utf-8"
            )
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output=f"Built attempt {self.build_calls}",
                runner="stub",
                model="fast",
            )
        if "Stage: code_audit" in request.prompt:
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output="Looks good\nVERDICT: APPROVED",
                runner="stub",
                model="fast",
            )
        return RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output="Consolidated",
            runner="stub",
            model="fast",
        )


def _e2e_script_command() -> str:
    code = (
        "import os, pathlib; "
        "import feature; "
        "staging = pathlib.Path(os.environ['COMPASS_ARTIFACTS_DIR']); "
        "wt_dir = pathlib.Path('test-results'); wt_dir.mkdir(exist_ok=True); "
        "shot = 'fail.png' if feature.MODE == 'fail' else 'pass.png'; "
        "(staging / shot).write_bytes(b'PNG_DATA'); "
        "(wt_dir / 'trace.mp4').write_bytes(b'MP4_DATA'); "
        "import sys; sys.exit(1 if feature.MODE == 'fail' else 0)"
    )
    return f'"{sys.executable}" -B -c "{code}"'


def test_orchestrator_collects_media_on_fail_and_retry_and_saves_diff_snapshot(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo, e2e_cmd=_e2e_script_command())
    db_path = tmp_path / "factory.db"
    events_path = tmp_path / "events.jsonl"
    artifacts_root = tmp_path / "artifacts"

    cfg = load_factory_config(repo)
    cfg = FactoryConfig(
        db_path=db_path,
        worktree_base_dir=tmp_path / "worktrees",
        brain_path=None,
        commands=cfg.commands,
        roles={
            "spec_writer": cfg.roles["spec_writer"],
            "builder": cfg.roles["builder"],
            "auditor": cfg.roles["auditor"],
        },
        stages=cfg.stages,
        risk_policy=RiskPolicyConfig(auto_merge_low_risk=True),
        artifacts=ArtifactsConfig(root_dir=artifacts_root, max_diff_bytes=50_000),
    )

    store = SqliteTaskStore(db_path)
    store.initialize()
    wt_mgr = GitWorktreeManager(cfg.worktree_base_dir)
    artifact_store = LocalArtifactStore(cfg.artifacts)
    registry = RunnerRegistry()
    registry.register("agy", _ScriptedRunner(fail_first_e2e_fix_second=True))
    registry.register("opencode", _ScriptedRunner())

    orchestrator = SddPipelineOrchestrator(
        store=store,
        worktree_manager=wt_mgr,
        runner_registry=registry,
        checker=SubprocessChecker(),
        notifier=JsonlFileNotifier(events_path),
        artifact_store=artifact_store,
    )

    orchestrator.enqueue_task(repo, "Verify visual artifacts", cfg, task_id="task-e2e-1")
    final_task = orchestrator.run_task("task-e2e-1", repo, cfg, base_ref="main")

    assert final_task.status == TaskStatus.COMPLETED
    evidence = deserialize_verification_evidence(final_task.verification_evidence_json)
    assert evidence is not None
    paths = {art.path: art for art in evidence.artifacts}
    # Retry cleared fail.png and kept latest pass.png + trace.mp4 + diff.patch
    assert "fail.png" not in paths
    assert "pass.png" in paths
    shot = paths["pass.png"]
    assert shot.kind == "screenshot"
    assert shot.sha256 == hashlib.sha256(b"PNG_DATA").hexdigest()
    assert shot.attempt == evidence.attempt == 2
    assert shot.stage_id == evidence.stage_id == "check"
    assert evidence.candidate_digest and len(evidence.candidate_digest) == 64
    assert not evidence.evidence_stale
    assert paths["trace.mp4"].diagnostic
    assert "trace.mp4" in paths
    assert paths["trace.mp4"].kind == "video"
    assert "diff.patch" in paths
    assert paths["diff.patch"].kind == "diff"

    diff_text = artifact_store.resolve_artifact_path("task-e2e-1", "diff.patch").read_text(
        encoding="utf-8"
    )
    assert "feature.py" in diff_text
    assert "+MODE = 'pass'" in diff_text
    assert not (artifacts_root / "task-e2e-1" / ".staging").exists()

    # Check events.jsonl includes evidence.artifacts on task_completed
    events = [json.loads(line) for line in events_path.read_text(encoding="utf-8").splitlines()]
    completed_ev = [ev for ev in events if ev["event_type"] == "task_completed"]
    assert len(completed_ev) == 1
    ev_paths = {art["path"] for art in completed_ev[0]["evidence"]["artifacts"]}
    assert ev_paths == {"pass.png", "trace.mp4", "diff.patch"}

    # Remove worktree completely; artifacts remain accessible
    assert final_task.worktree_path is not None
    wt_mgr.remove_worktree(repo, Path(final_task.worktree_path), delete_branch=True)
    assert not Path(final_task.worktree_path).exists()
    assert artifact_store.resolve_artifact_path("task-e2e-1", "diff.patch").is_file()
    assert artifact_store.resolve_artifact_path("task-e2e-1", "pass.png").is_file()


def test_orchestrator_preserves_failure_artifacts_and_auto_prunes_media_on_complete(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo, e2e_cmd=_e2e_script_command())
    db_path = tmp_path / "factory.db"
    artifacts_root = tmp_path / "artifacts"

    cfg_base = load_factory_config(repo)
    # Force failure by building MODE='fail' and max_retries=0 on check
    patched_stages = tuple(
        s if s.id != "check" else type(s)(
            id=s.id,
            kind=s.kind,
            enabled=s.enabled,
            commands=s.commands,
            on_failure_goto=None,
            max_retries=0,
        )
        for s in cfg_base.stages
    )

    store = SqliteTaskStore(db_path)
    store.initialize()
    wt_mgr = GitWorktreeManager(tmp_path / "worktrees")

    # 1. Failing check still captures fail.png and trace.mp4
    fail_cfg = FactoryConfig(
        db_path=db_path,
        worktree_base_dir=tmp_path / "worktrees",
        brain_path=None,
        commands=cfg_base.commands,
        roles=cfg_base.roles,
        stages=patched_stages,
        artifacts=ArtifactsConfig(root_dir=artifacts_root),
    )
    fail_store = LocalArtifactStore(fail_cfg.artifacts)
    reg_fail = RunnerRegistry()
    reg_fail.register("agy", _ScriptedRunner(fail_first_e2e_fix_second=True))
    reg_fail.register("opencode", _ScriptedRunner())
    orch_fail = SddPipelineOrchestrator(
        store=store,
        worktree_manager=wt_mgr,
        runner_registry=reg_fail,
        checker=SubprocessChecker(),
        artifact_store=fail_store,
    )
    orch_fail.enqueue_task(repo, "Fail check artifacts", fail_cfg, task_id="task-fail-art")
    failed_task = orch_fail.run_task("task-fail-art", repo, fail_cfg, base_ref="main")
    assert failed_task.status == TaskStatus.FAILED
    fail_ev = deserialize_verification_evidence(failed_task.verification_evidence_json)
    assert fail_ev is not None
    assert all(a.diagnostic for a in fail_ev.artifacts)
    assert {a.path for a in fail_ev.artifacts} == {"fail.png", "trace.mp4"}

    # 2. auto_prune_on_complete=True deletes screenshots/videos on COMPLETED but keeps diff.patch
    prune_cfg = FactoryConfig(
        db_path=db_path,
        worktree_base_dir=tmp_path / "worktrees",
        brain_path=None,
        commands=cfg_base.commands,
        roles=cfg_base.roles,
        stages=cfg_base.stages,
        risk_policy=RiskPolicyConfig(auto_merge_low_risk=True),
        artifacts=ArtifactsConfig(root_dir=artifacts_root, auto_prune_on_complete=True),
    )
    reg_ok = RunnerRegistry()
    reg_ok.register("agy", _ScriptedRunner(fail_first_e2e_fix_second=False))
    reg_ok.register("opencode", _ScriptedRunner())
    orch_ok = SddPipelineOrchestrator(
        store=store,
        worktree_manager=wt_mgr,
        runner_registry=reg_ok,
        checker=SubprocessChecker(),
        artifact_store=LocalArtifactStore(prune_cfg.artifacts),
    )
    orch_ok.enqueue_task(repo, "Auto prune media", prune_cfg, task_id="task-auto-prune")
    done_task = orch_ok.run_task("task-auto-prune", repo, prune_cfg, base_ref="main")
    assert done_task.status == TaskStatus.COMPLETED
    done_ev = deserialize_verification_evidence(done_task.verification_evidence_json)
    assert done_ev is not None
    assert [a.path for a in done_ev.artifacts] == ["diff.patch"]
    assert [a.path for a in fail_store.list_artifacts("task-auto-prune")] == ["diff.patch"]


def test_orchestrator_legacy_checker_fake_without_extra_env_remains_compatible(
    tmp_path: Path,
) -> None:
    class _LegacyCheckerFake:
        def run_commands(
            self,
            workspace_dir: Path,
            commands: tuple[str, ...],
            command_config: VerificationCommands,
            timeout_sec: int,
        ) -> StageCheckReport:
            return StageCheckReport(
                passed=True,
                results=(
                    CommandCheckResult("pytest", 0, "ok", "", 0.1, True),
                ),
            )

    repo = tmp_path / "repo"
    _init_git_repo(repo)
    db_path = tmp_path / "factory.db"
    cfg = load_factory_config(repo)
    cfg = FactoryConfig(
        db_path=db_path,
        worktree_base_dir=tmp_path / "worktrees",
        brain_path=None,
        commands=cfg.commands,
        roles=cfg.roles,
        stages=cfg.stages,
        risk_policy=RiskPolicyConfig(auto_merge_low_risk=True),
        artifacts=ArtifactsConfig(root_dir=tmp_path / "artifacts"),
    )
    store = SqliteTaskStore(db_path)
    store.initialize()
    reg = RunnerRegistry()
    reg.register("agy", _ScriptedRunner())
    reg.register("opencode", _ScriptedRunner())
    orch = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(cfg.worktree_base_dir),
        runner_registry=reg,
        checker=_LegacyCheckerFake(),  # type: ignore[arg-type]
        artifact_store=LocalArtifactStore(cfg.artifacts),
    )
    orch.enqueue_task(repo, "Legacy checker", cfg, task_id="task-legacy-chk")
    res = orch.run_task("task-legacy-chk", repo, cfg, base_ref="main")
    assert res.status == TaskStatus.COMPLETED


def test_worktree_hygiene_prunes_expired_and_orphan_artifacts_safely(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    db_path = tmp_path / "factory.db"
    store = SqliteTaskStore(db_path)
    store.initialize()
    wt_mgr = GitWorktreeManager(tmp_path / "worktrees")
    art_store = LocalArtifactStore(ArtifactsConfig(root_dir=tmp_path / "artifacts"))

    # Create tasks in various states
    store.create_task("active-run", str(repo), "Active running")
    store.transition_task("active-run", TaskStatus.RUNNING, current_stage="build")
    store.create_task("recent-done", str(repo), "Recent completed")
    store.transition_task("recent-done", TaskStatus.RUNNING, current_stage="risk_gate")
    store.transition_task("recent-done", TaskStatus.COMPLETED, current_stage="risk_gate")
    store.create_task("old-failed", str(repo), "Old failed")
    store.transition_task("old-failed", TaskStatus.RUNNING, current_stage="check")
    store.transition_task("old-failed", TaskStatus.FAILED, current_stage="check")

    old_ts = (datetime.now(UTC) - timedelta(days=10)).isoformat()
    with store._connect() as conn:  # update timestamp for retention test
        conn.execute(
            "UPDATE tasks SET updated_at = ? WHERE task_id = ?",
            (old_ts, "old-failed"),
        )

    for tid in ("active-run", "recent-done", "old-failed", "orphan-dir"):
        art_store.save_diff_snapshot(tid, f"diff --git a/{tid}.py b/{tid}.py\n+x\n")

    hygiene = WorktreeHygieneService(
        store=store, worktree_manager=wt_mgr, artifact_store=art_store
    )

    dry_report = hygiene.prune([repo], retention_days=7, dry_run=True, include_orphans=True)
    assert dry_report.artifacts_pruned == 2  # old-failed + orphan-dir
    assert dry_report.artifacts_bytes_freed > 0
    assert set(art_store.list_task_ids()) == {
        "active-run",
        "recent-done",
        "old-failed",
        "orphan-dir",
    }

    real_report = hygiene.prune([repo], retention_days=7, dry_run=False, include_orphans=False)
    assert real_report.artifacts_pruned == 1  # only old-failed
    assert set(art_store.list_task_ids()) == {"active-run", "recent-done", "orphan-dir"}

    orphan_report = hygiene.prune([repo], retention_days=7, dry_run=False, include_orphans=True)
    assert orphan_report.artifacts_pruned == 1  # orphan-dir
    assert set(art_store.list_task_ids()) == {"active-run", "recent-done"}


def test_cli_artifacts_status_and_prune_commands(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    db_path = tmp_path / "factory.db"
    artifacts_root = tmp_path / "artifacts"
    (repo / "factory.yaml").write_text(
        f"""
artifacts:
  root_dir: {str(artifacts_root)!r}
  retention_days: 7
""",
        encoding="utf-8",
    )

    store = SqliteTaskStore(db_path)
    store.initialize()
    store.create_task("cli-art-1", str(repo), "CLI artifact task")
    store.create_task("cli-empty", str(repo), "Empty artifact task")

    art_store = LocalArtifactStore(ArtifactsConfig(root_dir=artifacts_root))
    src = tmp_path / "src"
    src.mkdir()
    (src / "shot.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"1" * 20)
    media = art_store.collect_media_artifacts("cli-art-1", [src])
    diff_art = art_store.save_diff_snapshot("cli-art-1", "diff --git a/a.py b/a.py\n+1\n")
    assert diff_art is not None

    from compass_factory.core.models import VerificationEvidence
    from compass_factory.core.verification import serialize_verification_evidence

    store.save_verification_evidence(
        "cli-art-1",
        serialize_verification_evidence(
            VerificationEvidence(stage_id="risk_gate", artifacts=(*media, diff_art))
        ),
    )

    # factory artifacts --json
    res_json = cli_runner.invoke(
        app,
        ["artifacts", "cli-art-1", "--repo", str(repo), "--db", str(db_path), "--json"],
    )
    assert res_json.exit_code == 0, res_json.output
    items = json.loads(res_json.stdout)
    assert len(items) == 2
    by_path = {item["path"]: item for item in items}
    assert by_path["shot.png"]["kind"] == "screenshot"
    assert by_path["diff.patch"]["kind"] == "diff"
    assert Path(by_path["shot.png"]["resolved_path"]).is_file()

    # factory artifacts empty task -> clean empty output
    res_empty = cli_runner.invoke(
        app,
        ["artifacts", "cli-empty", "--repo", str(repo), "--db", str(db_path), "--json"],
    )
    assert res_empty.exit_code == 0, res_empty.output
    assert json.loads(res_empty.stdout) == []

    res_empty_human = cli_runner.invoke(
        app,
        ["artifacts", "cli-empty", "--repo", str(repo), "--db", str(db_path)],
    )
    assert res_empty_human.exit_code == 0, res_empty_human.output

    # factory artifacts missing task -> controlled error
    res_missing = cli_runner.invoke(
        app,
        ["artifacts", "no-such-task", "--repo", str(repo), "--db", str(db_path)],
    )
    assert res_missing.exit_code != 0

    # factory status --json includes verification_evidence.artifacts
    status_json = cli_runner.invoke(
        app,
        ["status", "cli-art-1", "--db", str(db_path), "--json"],
    )
    assert status_json.exit_code == 0, status_json.output
    status_payload = json.loads(status_json.stdout)
    ev_arts = status_payload["verification_evidence"]["artifacts"]
    assert {a["path"] for a in ev_arts} == {"diff.patch", "shot.png"}

    # factory status (human) renders Verification Artifacts table
    status_human = cli_runner.invoke(
        app,
        ["status", "cli-art-1", "--db", str(db_path)],
    )
    assert status_human.exit_code == 0, status_human.output
    assert "shot.png" in status_human.stdout
    assert "diff.patch" in status_human.stdout

    # factory prune --json reports artifacts_pruned
    store.transition_task("cli-art-1", TaskStatus.RUNNING, current_stage="risk_gate")
    store.transition_task("cli-art-1", TaskStatus.COMPLETED, current_stage="risk_gate")
    old_ts = (datetime.now(UTC) - timedelta(days=10)).isoformat()
    with store._connect() as conn:
        conn.execute(
            "UPDATE tasks SET updated_at = ? WHERE task_id = ?",
            (old_ts, "cli-art-1"),
        )
    prune_json = cli_runner.invoke(
        app,
        ["prune", "--repo", str(repo), "--db", str(db_path), "--json"],
    )
    assert prune_json.exit_code == 0, prune_json.output
    prune_payload = json.loads(prune_json.stdout)
    assert prune_payload["artifacts_pruned"] == 1
    assert prune_payload["artifacts_bytes_freed"] > 0


def test_worker_binds_only_selected_captures_and_invalidates_on_feedback(tmp_path: Path) -> None:
    from compass_factory.core.models import PipelineStageConfig, StageKind
    from compass_factory.core.worker import FactoryWorker

    repo = tmp_path / "demo"
    _init_git_repo(repo)
    cfg = FactoryConfig(
        db_path=tmp_path / "factory.db",
        worktree_base_dir=tmp_path / "trees",
        brain_path=None,
        commands=VerificationCommands(e2e_cmd=(
            'cd "$COMPASS_ARTIFACTS_DIR" && '
            'printf %s "$COMPASS_EVIDENCE_LABELS" > one.png && '
            'printf %064d 1 > one.png.sha256'
        )),
        stages=(
            PipelineStageConfig("verify", StageKind.COMMAND, commands=("e2e_cmd",),
                                require_approval=True),
            PipelineStageConfig("risk_gate", StageKind.GATE),
        ),
        artifacts=ArtifactsConfig(root_dir=tmp_path / "artifacts"),
    )
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    files = LocalArtifactStore(cfg.artifacts)

    class InterruptedChecker:
        def run_commands(self, **kwargs):
            raise RuntimeError("interrupted")

    def pipeline(checker):
        return SddPipelineOrchestrator(
            store=store, worktree_manager=GitWorktreeManager(cfg.worktree_base_dir),
            runner_registry=RunnerRegistry(), checker=checker, artifact_store=files,
        )

    orchestrator = pipeline(SubprocessChecker())
    worker = FactoryWorker(store, orchestrator, lambda repo: cfg)
    tid = orchestrator.enqueue_task(
        repo, "[capture:one] [capture:one] [capture:../x] [capture:two] [capture:three]", cfg,
    ).task_id
    (files.prepare_staging_dir(tid) / "aborted.png").write_bytes(b"old")
    first = worker.run_once()
    assert first.status == TaskStatus.AWAITING_APPROVAL
    receipt = deserialize_verification_evidence(first.verification_evidence_json)
    shot, = receipt.artifacts
    assert receipt.missing_captures == ("two",)
    assert shot.build_digest == "0" * 63 + "1" and not shot.diagnostic
    assert files.resolve_artifact_path(tid, shot.path).read_text() == "one,two"

    def retry():
        return orchestrator.feedback_task(tid, "Retry", target_stage="verify", config=cfg)

    retry()
    (Path(first.worktree_path) / "app.py").write_text("v2")
    second = worker.run_once()
    updated = deserialize_verification_evidence(second.verification_evidence_json)
    assert updated.attempt == updated.artifacts[0].attempt == 2
    assert updated.candidate_digest != receipt.candidate_digest
    assert not updated.evidence_stale

    queued = retry()
    assert deserialize_verification_evidence(queued.verification_evidence_json).evidence_stale
    interrupted = FactoryWorker(store, pipeline(InterruptedChecker()), lambda repo: cfg).run_once()
    assert interrupted.status == TaskStatus.FAILED and "interrupted" in interrupted.error
    old = deserialize_verification_evidence(interrupted.verification_evidence_json)
    assert old.evidence_stale and old.attempt == 2


def test_worker_marks_source_mutation_during_checks_even_after_prune(tmp_path: Path) -> None:
    from compass_factory.core.models import GitSyncConfig, PipelineStageConfig, StageKind
    from compass_factory.core.worker import FactoryWorker

    repo = tmp_path / "demo"
    _init_git_repo(repo)
    cfg = FactoryConfig(
        db_path=tmp_path / "factory.db",
        worktree_base_dir=tmp_path / "trees",
        brain_path=None,
        commands=VerificationCommands(e2e_cmd="echo changed > source.py"),
        stages=(PipelineStageConfig("verify", StageKind.COMMAND, commands=("e2e_cmd",)),),
        git_sync=GitSyncConfig(auto_prune_after_complete=True),
    )
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    manager = GitWorktreeManager(cfg.worktree_base_dir)
    orch = SddPipelineOrchestrator(
        store=store, worktree_manager=manager,
        runner_registry=RunnerRegistry(), checker=SubprocessChecker(),
    )
    orch.enqueue_task(repo, "Detect source drift", cfg)
    done = FactoryWorker(store, orch, lambda repo: cfg).run_once()
    assert done.status == TaskStatus.COMPLETED
    assert not Path(done.worktree_path).exists()
    evidence = deserialize_verification_evidence(done.verification_evidence_json)
    assert evidence.evidence_stale and evidence.all_checks_passed
    assert evidence.candidate_digest == manager.candidate_digest(repo)
