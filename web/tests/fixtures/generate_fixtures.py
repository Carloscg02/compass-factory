"""Generate real API JSON fixtures for web/ unit & E2E tests using FastAPI TestClient."""

from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

from compass_factory.adapters.config_loader import CascadeConfigLoader
from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.local_artifact_store import LocalArtifactStore
from compass_factory.adapters.local_live_log import JsonlLiveLogSink
from compass_factory.adapters.notifiers import JsonlFileNotifier
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.adapters.web_api import WebAppContext, create_web_app
from compass_factory.adapters.workflow_loader import FileWorkflowLoader
from compass_factory.core.discovery import DiscoveryService
from compass_factory.core.fsm import DEFAULT_PIPELINE_STAGES
from compass_factory.core.models import (
    ArtifactsConfig,
    CheckEvidenceItem,
    EvidenceArtifact,
    FactoryConfig,
    ModelPresetConfig,
    RiskLevel,
    RiskPolicyConfig,
    RoleRoutingConfig,
    RunRequest,
    RunResult,
    RunStatus,
    StepRunInput,
    TamperingReport,
    TaskStatus,
    TimeoutConfig,
    VerificationCommands,
    VerificationEvidence,
    WebConfig,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.core.registry import RunnerRegistry
from compass_factory.core.verification import serialize_verification_evidence

FIXTURE_TOKEN = "fixture-secret-token-0123456789abcdef"

# Minimal valid 1x1 PNG bytes
PNG_1X1 = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00"
    b"\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


class _FakeRunner:
    def __init__(self, name: str) -> None:
        self.name = name

    def run(self, request: RunRequest) -> RunResult:
        _ = request
        return RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output=(
                "He revisado el repositorio y detecto dos puntos clave.\n\n"
                "- El modulo principal requiere endpoints REST.\n"
                "- Conviene validar cobertura antes de abrir PR.\n\n"
                "---DISCOVERY_BRIEF---\n"
                "Title: Implement auth audit endpoint\n"
                "Add read-only endpoint and tests for audit trail.\n"
                "---END_DISCOVERY_BRIEF---"
            ),
            input_tokens=120,
            output_tokens=64,
            cached_tokens=16,
            cost_usd=0.0042,
            runner=self.name,
            model="fast",
        )


def _init_git_repo(repo_path: Path) -> None:
    repo_path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.name", "Fixture User"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.email", "fixture@example.com"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )
    (repo_path / "app.py").write_text("print('kband')\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "Initial commit"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )


def _write_json(out_dir: Path, filename: str, payload: object) -> None:
    target = out_dir / filename
    target.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def main() -> None:
    out_dir = Path(__file__).resolve().parent / "api"
    out_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="kband-fixtures-") as tmp:
        tmp_path = Path(tmp)
        repo_alpha = tmp_path / "repo-alpha"
        repo_beta = tmp_path / "repo-beta"
        _init_git_repo(repo_alpha)
        _init_git_repo(repo_beta)

        state_dir = tmp_path / "state"
        db_path = state_dir / "factory.db"
        events_path = state_dir / "events.jsonl"
        live_logs_dir = state_dir / "live_logs"
        artifacts_root = state_dir / "artifacts"

        cfg = FactoryConfig(
            db_path=db_path,
            worktree_base_dir=tmp_path / "worktrees",
            brain_path=None,
            commands=VerificationCommands(test_cmd="pytest", lint_cmd="ruff check", e2e_cmd="N/A"),
            roles={
                "spec_writer": RoleRoutingConfig(runner="agy", model="fast"),
                "builder": RoleRoutingConfig(runner="agy", model="fast"),
                "auditor": RoleRoutingConfig(runner="opencode", model="fast"),
                "discovery": RoleRoutingConfig(runner="agy", model="fast"),
            },
            stages=DEFAULT_PIPELINE_STAGES,
            timeouts=TimeoutConfig(agent_timeout_sec=30, command_timeout_sec=30),
            risk_policy=RiskPolicyConfig(auto_merge_low_risk=True, max_diff_lines=400),
            artifacts=ArtifactsConfig(root_dir=artifacts_root),
            web=WebConfig(
                host="127.0.0.1",
                port=8787,
                cookie_secure=False,
                events_path=events_path,
                live_logs_dir=live_logs_dir,
                repos={"alpha": repo_alpha, "beta": repo_beta},
            ),
            presets={
                "balanced": ModelPresetConfig(
                    name="balanced",
                    description="Equilibrado",
                    roles={"builder": RoleRoutingConfig(runner="opencode", model="sonnet")},
                ),
                "fast": ModelPresetConfig(
                    name="fast",
                    description="Rápido",
                    roles={"spec_writer": RoleRoutingConfig(runner="agy", model="fast")},
                ),
            },
            model_catalog={
                "agy": ("fast", "pro"),
                "codex": ("default", "gpt-6-luna"),
                "opencode": ("fast", "sonnet"),
            },
        )

        store = SqliteTaskStore(db_path)
        store.initialize()
        worktree_mgr = GitWorktreeManager(cfg.worktree_base_dir)
        artifact_store = LocalArtifactStore(cfg.artifacts)
        live_sink = JsonlLiveLogSink(live_logs_dir)
        notifier = JsonlFileNotifier(events_path)

        registry = RunnerRegistry()
        registry.register("agy", _FakeRunner("agy"))
        registry.register("codex", _FakeRunner("codex"))
        registry.register("opencode", _FakeRunner("opencode"))

        orchestrator = SddPipelineOrchestrator(
            store=store,
            worktree_manager=worktree_mgr,
            runner_registry=registry,
            checker=SubprocessChecker(),
            notifier=notifier,
            workflow_loader=FileWorkflowLoader(),
            artifact_store=artifact_store,
            live_log_sink=live_sink,
        )
        discovery_service = DiscoveryService(
            store=store,
            orchestrator=orchestrator,
            runner_registry=registry,
            worktree_manager=worktree_mgr,
            notifier=notifier,
        )
        ctx = WebAppContext(
            config=cfg,
            config_loader=CascadeConfigLoader(),
            store=store,
            orchestrator=orchestrator,
            discovery_service=discovery_service,
            artifact_store=artifact_store,
            live_log_sink=live_sink,
            workflow_loader=FileWorkflowLoader(),
            worktree_manager=worktree_mgr,
            events_path=events_path,
            auth_token=FIXTURE_TOKEN,
        )

        # 1. Task with ADR pending_decision (3 options)
        t_adr = orchestrator.enqueue_task(
            repo_path=repo_alpha,
            title="Elegir almacenamiento de sesiones",
            task_id="task-adr-001",
            config=cfg,
            workflow_name="sdd",
            model_preset="balanced",
        )
        store.transition_task(t_adr.task_id, TaskStatus.RUNNING, current_stage="spec")
        store.record_step_run(
            t_adr.task_id,
            StepRunInput(
                stage_id="spec",
                role="spec_writer",
                runner="agy",
                model="fast",
                attempt=1,
                exit_code=0,
                status="success",
                duration_sec=4.2,
                input_tokens=400,
                output_tokens=220,
                cached_tokens=80,
                cost_usd=0.012,
                summary="Se detecta decision arquitectonica sobre persistencia.",
            ),
        )
        store.transition_task(
            t_adr.task_id,
            TaskStatus.AWAITING_APPROVAL,
            current_stage="spec",
            pending_decision_json=json.dumps(
                {
                    "summary": "¿Dónde persistir las sesiones activas?",
                    "affected_adrs": ["ADR-0002", "ADR-0003"],
                    "options": [
                        "SQLite local (sin dependencias externas, latencia < 2ms)",
                        "Redis compartido (multi-instancia, requiere servicio extra)",
                        "Memoria del proceso (se pierde al reiniciar)",
                    ],
                    "raw_block": "SPEC_DECISION: NEEDS_HUMAN_DECISION",
                }
            ),
        )

        # 2. Task AWAITING_APPROVAL without pending_decision (normal approval checkpoint)
        t_app = orchestrator.enqueue_task(
            repo_path=repo_beta,
            title="Añadir exportacion CSV en métricas",
            task_id="task-approval-002",
            config=cfg,
            workflow_name="sdd",
            pause_after_spec=True,
        )
        store.transition_task(t_app.task_id, TaskStatus.RUNNING, current_stage="risk_gate")
        store.record_step_run(
            t_app.task_id,
            StepRunInput(
                stage_id="build",
                role="builder",
                runner="agy",
                model="fast",
                attempt=1,
                exit_code=0,
                status="success",
                duration_sec=12.5,
                input_tokens=900,
                output_tokens=450,
                cached_tokens=150,
                cost_usd=0.031,
                summary="Implementada ruta de exportacion y tests.",
            ),
        )
        store.transition_task(
            t_app.task_id,
            TaskStatus.AWAITING_APPROVAL,
            current_stage="risk_gate",
        )

        # 3. Task RUNNING with current_stage and step_runs
        t_run = orchestrator.enqueue_task(
            repo_path=repo_alpha,
            title="Refactorizar adaptador de logs en vivo",
            task_id="task-running-003",
            config=cfg,
            workflow_name="sdd",
        )
        store.transition_task(t_run.task_id, TaskStatus.RUNNING, current_stage="build")
        store.record_step_run(
            t_run.task_id,
            StepRunInput(
                stage_id="spec",
                role="spec_writer",
                runner="agy",
                model="fast",
                attempt=1,
                exit_code=0,
                status="success",
                duration_sec=5.1,
                input_tokens=320,
                output_tokens=180,
                cost_usd=0.009,
                summary="Especificacion aprobada.",
            ),
        )

        # 4. Task COMPLETED with step_runs, verification_evidence, diff.patch, and PNG artifact
        t_done = orchestrator.enqueue_task(
            repo_path=repo_alpha,
            title="Corregir fallback SPA 404/405",
            task_id="task-completed-004",
            config=cfg,
            workflow_name="sdd",
        )
        store.transition_task(t_done.task_id, TaskStatus.RUNNING, current_stage="check")
        store.record_step_run(
            t_done.task_id,
            StepRunInput(
                stage_id="build",
                role="builder",
                runner="opencode",
                model="sonnet",
                attempt=1,
                exit_code=0,
                status="success",
                duration_sec=18.4,
                input_tokens=1200,
                output_tokens=600,
                cached_tokens=300,
                cost_usd=0.045,
                summary="Fallback SPA implementado con tests.",
            ),
        )
        store.record_step_run(
            t_done.task_id,
            StepRunInput(
                stage_id="check",
                role=None,
                runner=None,
                model=None,
                attempt=1,
                exit_code=0,
                status="success",
                duration_sec=2.3,
                summary="pytest y ruff en verde.",
            ),
        )

        staging = artifact_store.prepare_staging_dir(t_done.task_id)
        (staging / "home-mobile.png").write_bytes(PNG_1X1)
        collected = artifact_store.collect_media_artifacts(t_done.task_id, [staging])
        artifact_store.cleanup_staging_dir(t_done.task_id)
        artifact_store.save_diff_snapshot(
            t_done.task_id,
            (
                "diff --git a/app.py b/app.py\n"
                "index 1111111..2222222 100644\n"
                "--- a/app.py\n"
                "+++ b/app.py\n"
                "@@ -1 +1,2 @@\n"
                " print('kband')\n"
                "+print('ready')\n"
            ),
        )
        evidence = VerificationEvidence(
            stage_id="check",
            checks=(
                CheckEvidenceItem(command="pytest", passed=True, exit_code=0, duration_sec=1.8),
                CheckEvidenceItem(command="ruff check", passed=True, exit_code=0, duration_sec=0.5),
            ),
            all_checks_passed=True,
            tampering=TamperingReport(flagged=False),
            risk_level=RiskLevel.LOW_RISK,
            triggered_risk_rules=(),
            artifacts=tuple(
                EvidenceArtifact(
                    path=a.path,
                    kind=a.kind,
                    mime_type=a.mime_type,
                    size_bytes=a.size_bytes,
                )
                for a in collected
            ),
            recorded_at="2026-12-11T08:00:00Z",
        )
        store.save_verification_evidence(t_done.task_id, serialize_verification_evidence(evidence))
        store.transition_task(t_done.task_id, TaskStatus.COMPLETED, current_stage="risk_gate")

        # 5. Task FAILED with error
        t_fail = orchestrator.enqueue_task(
            repo_path=repo_beta,
            title="Migrar esquema legado",
            task_id="task-failed-005",
            config=cfg,
            workflow_name="sdd",
        )
        store.transition_task(t_fail.task_id, TaskStatus.RUNNING, current_stage="check")
        store.transition_task(
            t_fail.task_id,
            TaskStatus.FAILED,
            current_stage="check",
            error="Command 'pytest' failed with exit code 1.",
        )

        # Discovery sessions: 1 ACTIVE with user+assistant messages, 1 CONFIRMED
        app = create_web_app(ctx)
        client = TestClient(app)

        login_res = client.post("/api/auth/login", json={"token": FIXTURE_TOKEN})
        assert login_res.status_code == 200, login_res.text

        s1_res = client.post(
            "/api/discovery/sessions",
            json={"repo_alias": "alpha", "initial_idea": "Panel de metricas por repo"},
        )
        assert s1_res.status_code == 201, s1_res.text
        s1_id = s1_res.json()["session"]["session_id"]

        s1_reply = client.post(
            f"/api/discovery/sessions/{s1_id}/messages",
            json={"message": "Incluye tasa de exito y coste medio."},
        )
        assert s1_reply.status_code == 200, s1_reply.text

        s2_res = client.post(
            "/api/discovery/sessions",
            json={"repo_alias": "beta", "initial_idea": "Soporte de webhooks"},
        )
        assert s2_res.status_code == 201, s2_res.text
        s2_id = s2_res.json()["session"]["session_id"]
        s2_confirm = client.post(
            f"/api/discovery/sessions/{s2_id}/confirm",
            json={"pause_after_spec": False, "model_preset": "fast"},
        )
        assert s2_confirm.status_code == 200, s2_confirm.text

        endpoints: list[tuple[str, str]] = [
            ("me.json", "/api/auth/me"),
            ("meta.json", "/api/meta"),
            ("metrics.json", "/api/metrics"),
            ("tasks.json", "/api/tasks"),
            ("task-adr.json", f"/api/tasks/{t_adr.task_id}"),
            ("task-approval.json", f"/api/tasks/{t_app.task_id}"),
            ("task-running.json", f"/api/tasks/{t_run.task_id}"),
            ("task-completed.json", f"/api/tasks/{t_done.task_id}"),
            ("task-failed.json", f"/api/tasks/{t_fail.task_id}"),
            ("task-diff.json", f"/api/tasks/{t_done.task_id}/diff"),
            ("task-artifacts.json", f"/api/tasks/{t_done.task_id}/artifacts"),
            ("discovery-sessions.json", "/api/discovery/sessions"),
            ("discovery-session.json", f"/api/discovery/sessions/{s1_id}"),
        ]

        for filename, url in endpoints:
            res = client.get(url)
            assert res.status_code == 200, f"GET {url} -> {res.status_code}: {res.text}"
            _write_json(out_dir, filename, res.json())

        print(f"Generated {len(endpoints)} fixture files in {out_dir}")


if __name__ == "__main__":
    main()
