import json
from pathlib import Path

from typer.testing import CliRunner

from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.cli import app
from compass_factory.core.models import StepRunInput, TaskStatus

runner = CliRunner()


def test_cli_config_json_returns_effective_cascade_and_stages(tmp_path: Path) -> None:
    repo = tmp_path / "demo-repo"
    (repo / "docs" / "brain").mkdir(parents=True)
    (repo / "docs" / "brain" / "architecture.md").write_text(
        """## 2. Verification Commands
- **Unit & Integration Tests (In-Loop TDD)**: `pytest -q`
- **Static / Lint Gate**: `ruff check`
- **E2E / Browser UI Tests (Optional)**: `N/A`
""",
        encoding="utf-8",
    )
    (repo / "factory.yaml").write_text(
        """
commands:
  worktree_setup_cmd: "echo setup"
stage_overrides:
  consolidate:
    enabled: false
""",
        encoding="utf-8",
    )

    result = runner.invoke(app, ["config", "--repo", str(repo), "--json"])
    assert result.exit_code == 0, result.output

    payload = json.loads(result.stdout)
    assert payload["commands"]["worktree_setup_cmd"] == "echo setup"
    assert payload["commands"]["test_cmd"] == "pytest -q"
    stages = {stage["id"]: stage for stage in payload["stages"]}
    assert stages["consolidate"]["enabled"] is False
    assert stages["build"]["enabled"] is True


def test_cli_config_human_output_and_missing_repo_error(tmp_path: Path) -> None:
    repo = tmp_path / "ok-repo"
    repo.mkdir()

    ok_res = runner.invoke(app, ["config", "--repo", str(repo)])
    assert ok_res.exit_code == 0
    assert "worktree_setup_cmd" in ok_res.stdout
    assert "risk_gate" in ok_res.stdout

    err_res = runner.invoke(app, ["config", "--repo", str(tmp_path / "missing-repo")])
    assert err_res.exit_code != 0


def test_cli_status_lists_tasks_shows_detail_with_steps_and_handles_missing_task(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "factory.db"
    store = SqliteTaskStore(db_path)
    store.initialize()
    store.create_task("task-101", repo_path="/repos/demo", title="Implement config loader")
    store.transition_task("task-101", TaskStatus.RUNNING, current_stage="build")
    store.record_step_run(
        "task-101",
        StepRunInput(
            stage_id="build",
            role="builder",
            runner="agy",
            model="default",
            attempt=1,
            exit_code=0,
            status="success",
            duration_sec=5.2,
            input_tokens=120,
            output_tokens=45,
            cost_usd=0.002,
            summary="Built module",
        ),
    )

    list_res = runner.invoke(app, ["status", "--db", str(db_path)])
    assert list_res.exit_code == 0
    assert "task-101" in list_res.stdout
    assert "RUNNING" in list_res.stdout

    detail_res = runner.invoke(app, ["status", "task-101", "--db", str(db_path)])
    assert detail_res.exit_code == 0
    assert "Implement config loader" in detail_res.stdout
    assert "build" in detail_res.stdout
    assert "Built module" in detail_res.stdout

    missing_res = runner.invoke(app, ["status", "task-999", "--db", str(db_path)])
    assert missing_res.exit_code != 0


def test_cli_status_preserves_square_brackets_in_titles_without_rich_markup_stripping(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "factory.db"
    store = SqliteTaskStore(db_path)
    store.initialize()
    title = "Add format_summary(stats: dict[str, float | int]) -> str"
    store.create_task("task-brackets", repo_path="/repos/demo", title=title)

    list_res = runner.invoke(app, ["status", "--db", str(db_path)])
    assert list_res.exit_code == 0
    assert "dict[str, float | int]" in list_res.stdout

    detail_res = runner.invoke(app, ["status", "task-brackets", "--db", str(db_path)])
    assert detail_res.exit_code == 0
    assert "dict[str, float | int]" in detail_res.stdout
