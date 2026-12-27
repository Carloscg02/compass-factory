"""End-to-end TDD tests for operational context across Discovery, SDD, ODD, and receipts."""

from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from compass_factory.adapters.config_loader import load_factory_config
from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.operational_probe import SubprocessOperationalProbe
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.adapters.workflow_loader import FileWorkflowLoader
from compass_factory.cli import _task_to_jsonable
from compass_factory.core.discovery import DiscoveryService
from compass_factory.core.models import (
    FactoryConfig,
    OperationalProbeConfig,
    OperationalProbeResult,
    RiskPolicyConfig,
    RoleRoutingConfig,
    RunRequest,
    RunResult,
    RunStatus,
    TaskStatus,
    VerificationCommands,
)
from compass_factory.core.operational_context import parse_operational_trace_block
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.core.registry import RunnerRegistry
from compass_factory.core.verification import (
    deserialize_verification_evidence,
    format_pr_evidence_markdown,
)


class _ScriptedRunner:
    def __init__(self, name: str, handler) -> None:
        self.name = name
        self._handler = handler
        self.requests: list[RunRequest] = []

    def run(self, request: RunRequest) -> RunResult:
        self.requests.append(request)
        return self._handler(request, len(self.requests))


class _RecordingProbe:
    def __init__(self, value: str = "http://10.20.30.40:8787/api/health") -> None:
        self.value = value
        self.calls: list[tuple[str, int | None]] = []

    def run_probe(
        self, probe: OperationalProbeConfig, *, max_timeout_sec: int | None = None
    ) -> OperationalProbeResult:
        self.calls.append((probe.id, max_timeout_sec))
        return OperationalProbeResult(
            probe_id=probe.id,
            ok=True,
            value=self.value,
            observed_at=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        )


def _init_git_repo(repo_path: Path) -> None:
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
    (repo_path / "app.py").write_text("def ok() -> bool:\n    return True\n", encoding="utf-8")
    (repo_path / "test_app.py").write_text(
        "from app import ok\n\ndef test_ok() -> None:\n    assert ok()\n", encoding="utf-8"
    )
    (repo_path / "docs" / "brain" / "decisions").mkdir(parents=True, exist_ok=True)
    (repo_path / "docs" / "brain" / "architecture.md").write_text(
        "# Architecture\nHexagonal core.\n", encoding="utf-8"
    )
    (repo_path / "docs" / "brain" / "decisions" / "index.md").write_text(
        "# ADR Index\n- ADR-0001: Hexagonal Core\n", encoding="utf-8"
    )
    subprocess.run(["git", "add", "."], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "Initial commit"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )


def _add_ops_docs(repo_path: Path, *, health_sheet: str) -> None:
    ops_dir = repo_path / "docs" / "brain" / "operations"
    ops_dir.mkdir(parents=True, exist_ok=True)
    (ops_dir / "index.md").write_text(
        """# Indice de Contexto Operativo

| Tema | Tareas aplicables | Entorno | Ficha |
|---|---|---|---|
| *(ejemplo-servicio)* | *(despliegue, salud)* | *(staging)* | *(`<tema>.md`)* |
| `ci-cd-deploy` | despliegue, salud, systemd, health | `production` | ci-cd.md |
""",
        encoding="utf-8",
    )
    (ops_dir / "ci-cd.md").write_text(health_sheet, encoding="utf-8")
    (repo_path / "docs" / "PRIVATE_LOCAL.md").write_text(
        "SENTINEL_PRIVATE_LOCAL_SECRET_ABC_999\n", encoding="utf-8"
    )
    subprocess.run(
        ["git", "add", "docs/brain/operations"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "commit", "-m", "Add operational context sheets"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )


def _make_config_with_global(
    tmp_path: Path,
    repo: Path,
    *,
    global_yaml: str,
    workflow: str = "sdd",
) -> FactoryConfig:
    global_cfg_path = tmp_path / "global_factory.yaml"
    global_cfg_path.write_text(global_yaml, encoding="utf-8")
    cfg = load_factory_config(repo, global_config_path=global_cfg_path)
    wf_profile = FileWorkflowLoader().load(workflow, repo_path=repo)
    stages = tuple(
        replace(stage, commands=("test_cmd", "lint_cmd")) if stage.id == "check" else stage
        for stage in wf_profile.stages
    )
    return FactoryConfig(
        db_path=tmp_path / "factory.db",
        worktree_base_dir=tmp_path / ".worktrees",
        brain_path=cfg.brain_path,
        commands=VerificationCommands(
            worktree_setup_cmd="N/A",
            test_cmd="python3 -c 'assert True'",
            lint_cmd="python3 -c 'assert True'",
            e2e_cmd="N/A",
        ),
        roles={
            "discovery": RoleRoutingConfig("fake", "disc-model"),
            "spec_writer": RoleRoutingConfig("fake", "spec-model"),
            "builder": RoleRoutingConfig("fake", "build-model"),
            "auditor": RoleRoutingConfig("fake", "audit-model"),
        },
        stages=stages,
        risk_policy=RiskPolicyConfig(auto_merge_low_risk=False),
        workflow=workflow,
        operational_context=cfg.operational_context,
    )


def test_discovery_injects_ops_context_respects_short_timeout_and_skips_ui_false_positive(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo-disc"
    _init_git_repo(repo)
    _add_ops_docs(
        repo,
        health_sheet="""# Ficha Operativa: `ci-cd-deploy`

- **Tema**: `ci-cd-deploy`
- **Entorno**: `production`
- **Fuente autorizada**: `probe:health-bind`

### Ejemplo
- `health_url`: `http://127.0.0.1:8787/health`

### Hecho observado
- **Observacion**: *(pendiente)*
- **Fecha**: `YYYY-MM-DD`
- **Vigencia**: *(p. ej. 24h)*
""",
    )
    cfg = _make_config_with_global(
        tmp_path,
        repo,
        global_yaml=f"""
operational_context:
  default_environment: production
  discovery_probe_timeout_sec: 7
  projects:
    repo-disc:
      repo_path: {repo}
      probes:
        - id: probe:health-bind
          command: ["{sys.executable}", "-c", "print('ok')"]
          environment: production
          topic: ci-cd-deploy
          fact_key: health_url
          ttl: 24h
          timeout_sec: 30
""",
    )
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()

    prompts: list[str] = []

    def handler(req: RunRequest, _call_idx: int) -> RunResult:
        prompts.append(req.prompt)
        return RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output=(
                "Ok.\n---DISCOVERY_BRIEF---\nTitle: Check deploy health\n"
                "Verify production health\n---END_DISCOVERY_BRIEF---"
            ),
        )

    runner = _ScriptedRunner("fake", handler)
    registry = RunnerRegistry()
    registry.register("fake", runner)
    wt = GitWorktreeManager(cfg.worktree_base_dir)
    probe = _RecordingProbe()
    orch = SddPipelineOrchestrator(
        store=store,
        worktree_manager=wt,
        runner_registry=registry,
        checker=SubprocessChecker(),
        workflow_loader=FileWorkflowLoader(),
        operational_probe=probe,
    )
    discovery = DiscoveryService(
        store=store,
        orchestrator=orch,
        runner_registry=registry,
        worktree_manager=wt,
        operational_probe=probe,
    )

    session, _ = discovery.start_session(
        chat_id=1001,
        repo_alias="repo-disc",
        repo_path=repo,
        initial_idea="[env:production] Desplegar servicio systemd y validar salud",
        config=cfg,
    )
    assert probe.calls == [("probe:health-bind", 7)]
    assert "http://10.20.30.40:8787/api/health" in prompts[-1]
    assert "EXAMPLE_MISMATCH" in prompts[-1]
    assert "SENTINEL_PRIVATE_LOCAL_SECRET_ABC_999" not in prompts[-1]

    # Reply turn refreshes context and still enforces short timeout
    _replied, reply_text = discovery.reply_session(
        chat_id=1001,
        message="Comprobar tambien systemd en production",
        config=cfg,
    )
    assert reply_text
    assert probe.calls[-1] == ("probe:health-bind", 7)

    _confirmed, task = discovery.confirm_session(session_id=session.session_id, config=cfg)
    assert task.context_brief is not None
    parsed_trace = parse_operational_trace_block(task.context_brief)
    assert parsed_trace is not None
    assert parsed_trace.selected_sheets == ("ci-cd.md",)

    # Simulate expiry between Discovery and spec execution -> planner sees Changed Since Discovery
    expired_sheet = """# Ficha Operativa: `ci-cd-deploy`

- **Tema**: `ci-cd-deploy`
- **Entorno**: `production`
- **Fuente autorizada**: `install:systemd`

### Hecho observado
- `health_url`: `http://10.20.30.40:8787/api/health`
- **Fecha**: `2026-12-01T00:00:00Z`
- **Vigencia**: `1h`
"""
    (repo / "docs" / "brain" / "operations" / "ci-cd.md").write_text(
        expired_sheet, encoding="utf-8"
    )
    subprocess.run(["git", "add", "docs/brain/operations/ci-cd.md"], cwd=repo, check=True)
    subprocess.run(
        ["git", "commit", "-m", "Expire sheet"], cwd=repo, check=True, capture_output=True
    )

    spec_prompts: list[str] = []

    def spec_escalate_handler(req: RunRequest, _idx: int) -> RunResult:
        spec_prompts.append(req.prompt)
        return RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output=(
                "SPEC_DECISION: NEEDS_HUMAN_DECISION\n"
                "---HUMAN_DECISION---\n"
                "Affected ADRs: none\n"
                "Confirmar endpoint de salud tras caducidad del hecho observado.\n"
                "1. Usar http://10.20.30.40:8787/api/health (Recommended)\n"
                "2. Verificar manualmente en VPS\n"
                "---END_HUMAN_DECISION---\n"
            ),
        )

    runner._handler = spec_escalate_handler
    paused = orch.run_task(task.task_id, repo, cfg, auto_commit=False)
    assert paused.status == TaskStatus.AWAITING_APPROVAL
    assert "Changed Since Discovery:" in spec_prompts[0]
    assert "[EXPIRED]" in spec_prompts[0]
    assert "SPEC_DECISION: NEEDS_HUMAN_DECISION" in spec_prompts[0]
    assert paused.pending_decision_json is not None

    # Negative check: UI task mentioning "estado del servicio" and "health" gets 0 ops context
    probe.calls.clear()
    runner._handler = handler
    ui_session, _ = discovery.start_session(
        chat_id=1002,
        repo_alias="repo-disc",
        repo_path=repo,
        initial_idea=(
            'Ajustar tipografia en web/src/Header.tsx para mostrar «estado del servicio» '
            'y badge "health"'
        ),
        config=cfg,
    )
    assert probe.calls == []
    assert "Operational Context (On-Demand):" not in prompts[-1]
    _ui_conf, ui_task = discovery.confirm_session(session_id=ui_session.session_id, config=cfg)
    assert parse_operational_trace_block(ui_task.context_brief) is None


def test_sdd_e2e_injects_clean_context_preserves_clean_auditor_and_receipt(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo-sdd"
    _init_git_repo(repo)
    fresh_ts = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    _add_ops_docs(
        repo,
        health_sheet=f"""# Ficha Operativa: `ci-cd-deploy`

- **Tema**: `ci-cd-deploy`
- **Entorno**: `production`
- **Fuente autorizada**: `install:systemd`

### Ejemplo
- `health_url`: `http://127.0.0.1:8787/health`

### Hecho observado
- `health_url`: `http://10.20.30.40:8787/api/health`
- **Fecha**: `{fresh_ts}`
- **Vigencia**: `48h`
""",
    )
    cfg = _make_config_with_global(
        tmp_path,
        repo,
        workflow="sdd",
        global_yaml=f"""
operational_context:
  default_environment: production
  max_chars: 2400
  compact_max_chars: 1400
  projects:
    repo-sdd:
      repo_path: {repo}
""",
    )
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()

    stage_prompts: list[tuple[str, str]] = []
    audit_calls = 0

    def handler(req: RunRequest, _call_idx: int) -> RunResult:
        nonlocal audit_calls
        if "Stage: spec" in req.prompt:
            stage_prompts.append(("spec", req.prompt))
            assert "http://10.20.30.40:8787/api/health" in req.prompt
            assert "default-PROCEED" in req.prompt
            return RunResult(
                status=RunStatus.SUCCESS, exit_code=0, output="SPEC_DECISION: PROCEED\nSpec ok"
            )
        if "Stage: build" in req.prompt:
            stage_prompts.append(("build", req.prompt))
            assert "http://10.20.30.40:8787/api/health" in req.prompt
            (req.workspace_dir / "app.py").write_text(
                "def ok() -> bool:\n    return True\n\ndef deploy_ok() -> bool:\n    return True\n",
                encoding="utf-8",
            )
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Built.")
        if "Stage: code_audit" in req.prompt:
            audit_calls += 1
            stage_prompts.append((f"code_audit_{audit_calls}", req.prompt))
            assert "http://10.20.30.40:8787/api/health" in req.prompt
            assert "UNIQUE_PRIOR_AUDIT_MARKER_DO_NOT_LEAK" not in req.prompt
            if audit_calls == 1:
                return RunResult(
                    status=RunStatus.SUCCESS,
                    exit_code=0,
                    output=(
                        "UNIQUE_PRIOR_AUDIT_MARKER_DO_NOT_LEAK\n"
                        "VERDICT: REQUEST_CHANGES"
                    ),
                )
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED")
        if "Stage: consolidate" in req.prompt:
            stage_prompts.append(("consolidate", req.prompt))
            assert "Operational Context (On-Demand):" not in req.prompt
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Consolidated.")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok")

    runner = _ScriptedRunner("fake", handler)
    registry = RunnerRegistry()
    registry.register("fake", runner)
    orch = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(cfg.worktree_base_dir),
        runner_registry=registry,
        checker=SubprocessChecker(),
        workflow_loader=FileWorkflowLoader(),
        operational_probe=SubprocessOperationalProbe(),
    )

    task = orch.enqueue_task(repo, "[env:production] Publicar despliegue systemd y salud", cfg)
    done = orch.run_task(task.task_id, repo, cfg, auto_commit=False)
    assert done.status == TaskStatus.COMPLETED
    assert audit_calls == 2

    all_prompts_text = "\n".join(p for _, p in stage_prompts)
    assert "SENTINEL_PRIVATE_LOCAL_SECRET_ABC_999" not in all_prompts_text

    steps = store.list_step_runs(task.task_id)
    ops_steps = [s for s in steps if s.runner == "operational_context"]
    assert len(ops_steps) == 1  # recorded once without inflating retries on unchanged fingerprint

    evidence = deserialize_verification_evidence(done.verification_evidence_json)
    assert evidence is not None
    assert evidence.operational_context is not None
    assert evidence.operational_context.environment == "production"
    assert evidence.operational_context.selected_sheets == ("ci-cd.md",)
    pr_md = format_pr_evidence_markdown(evidence)
    assert "Operational Context" in pr_md
    assert "ci-cd.md" in pr_md

    json_payload = _task_to_jsonable(done)
    ops_json = json_payload["verification_evidence"]["operational_context"]
    assert ops_json["environment"] == "production"
    assert ops_json["selected_sheets"] == ["ci-cd.md"]


def test_odd_e2e_preserves_handoff_and_backwards_compat_without_ops_sheets(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo-odd"
    _init_git_repo(repo)
    fresh_ts = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    _add_ops_docs(
        repo,
        health_sheet=f"""# Ficha Operativa: `ci-cd-deploy`

- **Tema**: `ci-cd-deploy`
- **Entorno**: `production`
- **Fuente autorizada**: `install:systemd`

### Hecho observado
- `health_url`: `http://10.20.30.40:8787/api/health`
- **Fecha**: `{fresh_ts}`
- **Vigencia**: `48h`
""",
    )
    cfg = _make_config_with_global(
        tmp_path,
        repo,
        workflow="odd",
        global_yaml=f"""
operational_context:
  default_environment: production
  projects:
    repo-odd:
      repo_path: {repo}
""",
    )
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()

    def odd_handler(req: RunRequest, _idx: int) -> RunResult:
        if "Stage: explore" in req.prompt:
            assert "http://10.20.30.40:8787/api/health" in req.prompt
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output=(
                    "SPEC_DECISION: PROCEED\n"
                    "## Allowed edit surfaces\n- app.py\nHANDOFF_TOKEN_ODD_42"
                ),
            )
        if "Stage: implement" in req.prompt:
            assert "HANDOFF_TOKEN_ODD_42" in req.prompt
            assert "http://10.20.30.40:8787/api/health" in req.prompt
            (req.workspace_dir / "app.py").write_text(
                "def ok() -> bool:\n    return True\n# odd\n", encoding="utf-8"
            )
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Implemented.")
        if "Stage: review" in req.prompt:
            assert "http://10.20.30.40:8787/api/health" in req.prompt
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED")
        if "Stage: consolidate" in req.prompt:
            assert "compass check" not in req.prompt
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok")

    runner = _ScriptedRunner("fake", odd_handler)
    registry = RunnerRegistry()
    registry.register("fake", runner)
    orch = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(cfg.worktree_base_dir),
        runner_registry=registry,
        checker=SubprocessChecker(),
        workflow_loader=FileWorkflowLoader(),
    )

    task = orch.enqueue_task(repo, "[env:production] Desplegar servicio systemd", cfg)
    done = orch.run_task(task.task_id, repo, cfg, auto_commit=False)
    assert done.status == TaskStatus.COMPLETED
    ev = deserialize_verification_evidence(done.verification_evidence_json)
    assert ev is not None and ev.operational_context is not None

    # Historical VerificationEvidence without operational_context deserializes cleanly
    legacy_json = json.dumps(
        {
            "stage_id": "check",
            "checks": [],
            "all_checks_passed": True,
            "tampering": {"flagged": False},
            "recorded_at": "2026-12-01T00:00:00Z",
        }
    )
    legacy_ev = deserialize_verification_evidence(legacy_json)
    assert legacy_ev is not None
    assert legacy_ev.operational_context is None

    # Repo without docs/brain/operations/ runs normally with zero operational_context artifacts
    plain_repo = tmp_path / "plain-repo"
    _init_git_repo(plain_repo)

    def plain_handler(req: RunRequest, _idx: int) -> RunResult:
        assert "Operational Context (On-Demand):" not in req.prompt
        if "Stage: explore" in req.prompt:
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="SPEC_DECISION: PROCEED")
        if "Stage: implement" in req.prompt:
            (req.workspace_dir / "app.py").write_text(
                "def ok() -> bool:\n    return True\n# plain\n", encoding="utf-8"
            )
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok")
        if "Stage: review" in req.prompt:
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok")

    runner._handler = plain_handler
    plain_task = orch.enqueue_task(plain_repo, "Simple change", cfg)
    plain_done = orch.run_task(plain_task.task_id, plain_repo, cfg, auto_commit=False)
    assert plain_done.status == TaskStatus.COMPLETED
    plain_ev = deserialize_verification_evidence(plain_done.verification_evidence_json)
    assert plain_ev is not None and plain_ev.operational_context is None
    plain_steps = store.list_step_runs(plain_task.task_id)
    assert not any(s.runner == "operational_context" for s in plain_steps)
