from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.cli import app
from compass_factory.core.models import StepRunInput, TaskStatus

runner = CliRunner()


def _create_sample_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "workflows").mkdir(parents=True)
    (repo / "workflows" / "customwf.yaml").write_text(
        """
name: customwf
description: Custom repo flow
stages:
  - id: analyze
    kind: agent
    role: spec_writer
    read_only: true
    decision_gate: true
    audit_verdict: false
  - id: patch
    kind: agent
    role: builder
  - id: risk_gate
    kind: gate
    read_only: true
""",
        encoding="utf-8",
    )
    (repo / "factory.yaml").write_text(
        """
workflow: sdd
presets:
  cheap:
    description: Free models
    roles:
      builder:
        runner: opencode
        model: opencode/deepseek:free
  frontier:
    description: Best models
    roles:
      builder:
        runner: agy
        model: claude-opus-4
active_preset: cheap
model_catalog:
  agy:
    - gemini-2.5-pro
    - claude-opus-4
  opencode:
    - opencode/deepseek:free
""",
        encoding="utf-8",
    )
    return repo


def test_cli_workflows_and_metrics_json_and_tables(tmp_path: Path) -> None:
    repo = _create_sample_repo(tmp_path)
    db_path = tmp_path / "factory.db"

    wf_json = runner.invoke(app, ["workflows", "--repo", str(repo), "--json"])
    assert wf_json.exit_code == 0, wf_json.output
    wf_list = json.loads(wf_json.stdout)
    names = {item["name"] for item in wf_list}
    assert {"sdd", "odd", "customwf"}.issubset(names)

    wf_table = runner.invoke(app, ["workflows", "--repo", str(repo)])
    assert wf_table.exit_code == 0, wf_table.output
    assert "odd" in wf_table.stdout
    assert "customwf" in wf_table.stdout

    store = SqliteTaskStore(db_path)
    store.initialize()
    store.create_task("t-sdd", str(repo.resolve()), "SDD", workflow_name="sdd")
    store.transition_task("t-sdd", TaskStatus.RUNNING)
    store.record_step_run("t-sdd", StepRunInput(stage_id="spec", duration_sec=5.0, cost_usd=0.2))
    store.transition_task("t-sdd", TaskStatus.COMPLETED)

    store.create_task(
        "t-odd", str(repo.resolve()), "ODD", initial_stage="explore", workflow_name="odd"
    )
    store.transition_task("t-odd", TaskStatus.RUNNING)
    store.record_step_run(
        "t-odd", StepRunInput(stage_id="explore", duration_sec=2.0, cost_usd=0.05)
    )
    store.transition_task("t-odd", TaskStatus.COMPLETED)

    m_json = runner.invoke(app, ["metrics", "--db", str(db_path), "--json"])
    assert m_json.exit_code == 0, m_json.output
    metrics_payload = json.loads(m_json.stdout)
    by_wf = {item["workflow_name"]: item for item in metrics_payload}
    assert set(by_wf.keys()) == {"odd", "sdd"}
    assert by_wf["odd"]["completed_tasks"] == 1
    assert round(by_wf["odd"]["total_cost_usd"], 4) == 0.05

    m_table = runner.invoke(app, ["metrics", "--db", str(db_path), "--workflow", "odd"])
    assert m_table.exit_code == 0, m_table.output
    assert "odd" in m_table.stdout
    assert "0.0500" in m_table.stdout


def test_cli_models_preset_config_and_run_enqueue_overrides(tmp_path: Path) -> None:
    repo = _create_sample_repo(tmp_path)
    db_path = tmp_path / "factory.db"

    cfg_res = runner.invoke(app, ["config", "--repo", str(repo)])
    assert cfg_res.exit_code == 0, cfg_res.output
    assert "workflow" in cfg_res.stdout
    assert "cheap" in cfg_res.stdout

    # Preset switch + reset
    p_set = runner.invoke(
        app, ["preset", "frontier", "--repo", str(repo), "--db", str(db_path), "--json"]
    )
    assert p_set.exit_code == 0, p_set.output
    assert json.loads(p_set.stdout)["active_preset"] == "frontier"

    p_bad = runner.invoke(
        app, ["preset", "nonexistent", "--repo", str(repo), "--db", str(db_path)]
    )
    assert p_bad.exit_code != 0

    p_reset = runner.invoke(
        app, ["preset", "--reset", "--repo", str(repo), "--db", str(db_path), "--json"]
    )
    assert p_reset.exit_code == 0, p_reset.output
    assert json.loads(p_reset.stdout)["active_preset"] == "cheap"

    # Models set + inspect + reset
    m_set = runner.invoke(
        app,
        [
            "models",
            "--repo",
            str(repo),
            "--db",
            str(db_path),
            "--set",
            "builder=opencode:opencode/qwen:free",
            "--json",
        ],
    )
    assert m_set.exit_code == 0, m_set.output
    m_payload = json.loads(m_set.stdout)
    assert m_payload["roles"]["builder"]["runner"] == "opencode"
    assert m_payload["roles"]["builder"]["model"] == "opencode/qwen:free"
    assert m_payload["roles"]["builder"]["source"] == "runtime:global"

    m_bad_runner = runner.invoke(
        app,
        [
            "models",
            "--repo",
            str(repo),
            "--db",
            str(db_path),
            "--set",
            "builder=invalid_runner:model",
        ],
    )
    assert m_bad_runner.exit_code != 0

    m_reset = runner.invoke(
        app, ["models", "--reset", "--repo", str(repo), "--db", str(db_path), "--json"]
    )
    assert m_reset.exit_code == 0, m_reset.output
    assert json.loads(m_reset.stdout)["roles"]["builder"]["source"] == "preset:cheap"

    # Run --enqueue-only with --workflow, --preset, --model
    run_res = runner.invoke(
        app,
        [
            "run",
            "--repo",
            str(repo),
            "--db",
            str(db_path),
            "--task",
            "Implement CLI overrides",
            "--workflow",
            "odd",
            "--preset",
            "frontier",
            "--model",
            "builder=opencode:deepseek:v4",
            "--enqueue-only",
            "--json",
        ],
    )
    assert run_res.exit_code == 0, run_res.output
    task_payload = json.loads(run_res.stdout)
    assert task_payload["workflow_name"] == "odd"
    assert task_payload["current_stage"] == "explore"
    assert task_payload["model_preset"] == "frontier"
    assert "deepseek:v4" in task_payload["role_overrides_json"]

    status_res = runner.invoke(app, ["status", task_payload["task_id"], "--db", str(db_path)])
    assert status_res.exit_code == 0, status_res.output
    assert "odd" in status_res.stdout
    assert "frontier" in status_res.stdout
