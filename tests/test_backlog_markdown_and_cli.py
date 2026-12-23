"""TDD tests for Task 3: Markdown backlog parser/renderer & CLI (CA-6, CA-7)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.cli import app
from compass_factory.core.backlog import BacklogService
from compass_factory.core.backlog_markdown import (
    parse_backlog_markdown,
    render_backlog_markdown,
)
from compass_factory.core.models import (
    BacklogItemKind,
    BacklogItemStatus,
    BacklogPriority,
    TaskStatus,
)


def test_parse_and_render_backlog_markdown_round_trip() -> None:
    sample_md = """# Backlog — demo

## Phase: Fase 4 — Control Center PWA [P1] [OPEN]
<!-- key: phase-fase-4-control-center-pwa -->
Resumen de la fase.

### Spec 13: Almacén Multimedia [P1] [DONE]
<!-- key: spec-13-almacen-multimedia -->
Detalles en Markdown...

### Spec 14: Web API [P0] [x]
- SSE streaming
- Bearer auth

## Standalone Features

### [P0] Reintento de tareas FAILED desde la etapa fallida [OPEN]
<!-- key: reintento-de-tareas-failed -->
Descripción y requisitos en Markdown...

### [ ] Soporte para webhooks salientes [P3]
"""
    entries = parse_backlog_markdown(sample_md)
    assert len(entries) == 5

    phase = entries[0]
    assert phase.kind == BacklogItemKind.PHASE
    assert phase.title == "Fase 4 — Control Center PWA"
    assert phase.priority == BacklogPriority.P1
    assert phase.status == BacklogItemStatus.OPEN
    assert phase.source_key == "phase-fase-4-control-center-pwa"
    assert "Resumen de la fase." in phase.details_md

    child_1 = entries[1]
    assert child_1.kind == BacklogItemKind.FEATURE
    assert child_1.parent_source_key == phase.source_key
    assert child_1.status == BacklogItemStatus.DONE
    assert child_1.source_key == "spec-13-almacen-multimedia"
    assert child_1.position == 0

    child_2 = entries[2]
    assert child_2.parent_source_key == phase.source_key
    assert child_2.priority == BacklogPriority.P0
    assert child_2.status == BacklogItemStatus.DONE
    assert child_2.source_key  # deterministic slug generated
    assert child_2.position == 1
    assert "- SSE streaming" in child_2.details_md

    standalone_1 = entries[3]
    assert standalone_1.kind == BacklogItemKind.FEATURE
    assert standalone_1.parent_source_key is None
    assert standalone_1.priority == BacklogPriority.P0
    assert standalone_1.source_key == "reintento-de-tareas-failed"

    standalone_2 = entries[4]
    assert standalone_2.parent_source_key is None
    assert standalone_2.priority == BacklogPriority.P3
    assert standalone_2.status == BacklogItemStatus.OPEN


def test_parse_numbered_list_format_like_deferred_md() -> None:
    deferred_like = """# Backlog Comprometido

## Próximas mejoras

1. **[P1] Holdout Scenarios**: Validar cambios con escenarios ocultos.
2. [x] **Healthcheck Docker**: Verificar arranque del contenedor.
3. Normal feature without tags
"""
    entries = parse_backlog_markdown(deferred_like)
    assert len(entries) == 3
    assert entries[0].kind == BacklogItemKind.FEATURE
    assert entries[0].priority == BacklogPriority.P1
    assert "Holdout Scenarios" in entries[0].title
    assert entries[1].status == BacklogItemStatus.DONE
    assert entries[2].priority == BacklogPriority.P2


def test_import_export_round_trip_and_anti_path_traversal(tmp_path: Path) -> None:
    repo_path = tmp_path / "repo"
    (repo_path / "docs" / "brain").mkdir(parents=True)
    outside = tmp_path / "secret.md"
    outside.write_text("## Phase: Hack\n", encoding="utf-8")

    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()
    svc = BacklogService(store=store)

    # Anti-path-traversal rejection
    with pytest.raises(ValueError, match="outside repository"):
        svc.import_from_markdown("demo", repo_path, file_path="../secret.md")
    with pytest.raises(ValueError, match="outside repository"):
        svc.export_to_markdown("demo", repo_path, file_path=outside)

    # Create items in DB without source_key (as if from PWA)
    phase = svc.create_item(
        repo_alias="demo",
        repo_path=repo_path,
        title="Fase 4B",
        kind=BacklogItemKind.PHASE,
        summary="Backlog unificado",
    )
    svc.create_item(
        repo_alias="demo",
        repo_path=repo_path,
        title="Spec A",
        parent_id=phase.item_id,
        priority=BacklogPriority.P1,
        details_md="- Primer requisito",
        position=0,
    )
    svc.create_item(
        repo_alias="demo",
        repo_path=repo_path,
        title="Standalone Bugfix",
        priority=BacklogPriority.P0,
    )

    exported_path = svc.export_to_markdown("demo", repo_path)
    assert exported_path == (repo_path / "docs" / "brain" / "backlog.md").resolve()
    rendered = exported_path.read_text(encoding="utf-8")
    assert "## Phase: Fase 4B" in rendered
    assert "### Spec A [P1] [OPEN]" in rendered

    # Re-importing exported file is idempotent (0 created, 3 skipped)
    report_1 = svc.import_from_markdown("demo", repo_path)
    assert report_1.scanned == 3
    assert report_1.created == 0
    assert report_1.skipped_existing == 3

    # Importing into a fresh DB recreates all 3 items with parent relationship intact
    fresh_store = SqliteTaskStore(tmp_path / "fresh.db")
    fresh_store.initialize()
    fresh_svc = BacklogService(store=fresh_store)
    report_2 = fresh_svc.import_from_markdown("demo", repo_path)
    assert report_2.created == 3
    fresh_items = fresh_svc.list_items(repo_alias="demo")
    assert len(fresh_items) == 3
    fresh_phase = next(i for i in fresh_items if i.kind == BacklogItemKind.PHASE)
    fresh_child = next(i for i in fresh_items if i.title == "Spec A")
    assert fresh_child.parent_id == fresh_phase.item_id

    # Re-rendering matches canonically
    rerendered = render_backlog_markdown(fresh_items, "demo")
    assert rerendered == rendered


def test_cli_backlog_commands_end_to_end(tmp_path: Path) -> None:
    repo_path = tmp_path / "myrepo"
    repo_path.mkdir(parents=True)
    db_path = tmp_path / "factory.db"
    global_cfg = tmp_path / "factory.yaml"
    global_cfg.write_text(
        f"web:\n  repos:\n    myrepo: {repo_path}\n",
        encoding="utf-8",
    )
    details_file = tmp_path / "details.md"
    details_file.write_text("## Criterios\n- Criterio 1\n", encoding="utf-8")

    runner = CliRunner()

    # Add phase
    res_phase = runner.invoke(
        app,
        [
            "backlog",
            "add",
            "--repo",
            "myrepo",
            "--title",
            "Fase Alpha",
            "--kind",
            "phase",
            "--priority",
            "P1",
            "--summary",
            "Resumen fase",
            "--db",
            str(db_path),
            "--global-config",
            str(global_cfg),
            "--json",
        ],
    )
    assert res_phase.exit_code == 0, res_phase.output
    phase_data = json.loads(res_phase.output)
    phase_id = phase_data["item_id"]
    assert phase_data["kind"] == "phase"

    # Add child feature with --details-file
    res_feat = runner.invoke(
        app,
        [
            "backlog",
            "add",
            "--repo",
            "myrepo",
            "--title",
            "Spec One",
            "--parent",
            phase_id,
            "--priority",
            "P0",
            "--details-file",
            str(details_file),
            "--db",
            str(db_path),
            "--global-config",
            str(global_cfg),
            "--json",
        ],
    )
    assert res_feat.exit_code == 0, res_feat.output
    feat_data = json.loads(res_feat.output)
    feat_id = feat_data["item_id"]
    assert feat_data["parent_id"] == phase_id
    assert "- Criterio 1" in feat_data["details_md"]

    # List --json
    res_list = runner.invoke(
        app,
        [
            "backlog",
            "list",
            "--repo",
            "myrepo",
            "--db",
            str(db_path),
            "--global-config",
            str(global_cfg),
            "--json",
        ],
    )
    assert res_list.exit_code == 0, res_list.output
    listed = json.loads(res_list.output)
    assert len(listed) == 2

    # Show --json
    res_show = runner.invoke(
        app,
        [
            "backlog",
            "show",
            feat_id,
            "--db",
            str(db_path),
            "--global-config",
            str(global_cfg),
            "--json",
        ],
    )
    assert res_show.exit_code == 0, res_show.output
    assert json.loads(res_show.output)["item_id"] == feat_id

    # Export to docs/brain/backlog.md
    res_export = runner.invoke(
        app,
        [
            "backlog",
            "export",
            "--repo",
            "myrepo",
            "--db",
            str(db_path),
            "--global-config",
            str(global_cfg),
        ],
    )
    assert res_export.exit_code == 0, res_export.output
    backlog_md = repo_path / "docs" / "brain" / "backlog.md"
    assert backlog_md.is_file()
    assert "Spec One" in backlog_md.read_text(encoding="utf-8")

    # Remove phase (cascades child)
    res_remove = runner.invoke(
        app,
        [
            "backlog",
            "remove",
            phase_id,
            "--db",
            str(db_path),
            "--global-config",
            str(global_cfg),
        ],
    )
    assert res_remove.exit_code == 0, res_remove.output

    # Import back from docs/brain/backlog.md
    res_import = runner.invoke(
        app,
        [
            "backlog",
            "import",
            "--repo",
            "myrepo",
            "--db",
            str(db_path),
            "--global-config",
            str(global_cfg),
            "--json",
        ],
    )
    assert res_import.exit_code == 0, res_import.output
    import_report = json.loads(res_import.output)
    assert import_report["created"] == 2
    assert import_report["updated"] == 0

    # Edit docs/brain/backlog.md and re-import via CLI using repo path (resolves alias 'myrepo')
    backlog_md.write_text(
        backlog_md.read_text(encoding="utf-8")
        .replace("### Spec One [P0] [OPEN]", "### Spec One Refreshed [P1] [DONE]")
        .replace("- Criterio 1", "- Criterio 1\n- Criterio 2"),
        encoding="utf-8",
    )
    res_reimport = runner.invoke(
        app,
        [
            "backlog",
            "import",
            "--repo",
            str(repo_path),
            "--db",
            str(db_path),
            "--global-config",
            str(global_cfg),
            "--json",
        ],
    )
    assert res_reimport.exit_code == 0, res_reimport.output
    reimport_report = json.loads(res_reimport.output)
    assert reimport_report["repo_alias"] == "myrepo"
    assert reimport_report["created"] == 0
    assert reimport_report["updated"] == 1
    assert reimport_report["items"][0]["title"] == "Spec One Refreshed"
    assert reimport_report["items"][0]["priority"] == "P1"
    assert reimport_report["items"][0]["status"] == "DONE"
    assert "- Criterio 2" in reimport_report["items"][0]["details_md"]


def test_cli_backlog_import_rejects_same_basename_different_repo_path(tmp_path: Path) -> None:
    repo_a = tmp_path / "org_a" / "app"
    repo_b = tmp_path / "org_b" / "app"
    (repo_a / "docs" / "brain").mkdir(parents=True)
    (repo_b / "docs" / "brain").mkdir(parents=True)

    (repo_a / "docs" / "brain" / "backlog.md").write_text(
        "## Standalone Features\n\n### [P1] Original A [OPEN]\n<!-- key: item-1 -->\nBody A.\n",
        encoding="utf-8",
    )
    (repo_b / "docs" / "brain" / "backlog.md").write_text(
        "## Standalone Features\n\n### [P2] Hijack B [DONE]\n<!-- key: item-1 -->\nBody B.\n",
        encoding="utf-8",
    )

    db_path = tmp_path / "factory.db"
    global_cfg = tmp_path / "factory.yaml"
    global_cfg.write_text("{}\n", encoding="utf-8")
    runner = CliRunner()

    res_a = runner.invoke(
        app,
        [
            "backlog",
            "import",
            "--repo",
            str(repo_a),
            "--db",
            str(db_path),
            "--global-config",
            str(global_cfg),
            "--json",
        ],
    )
    assert res_a.exit_code == 0, res_a.output

    res_b = runner.invoke(
        app,
        [
            "backlog",
            "import",
            "--repo",
            str(repo_b),
            "--db",
            str(db_path),
            "--global-config",
            str(global_cfg),
            "--json",
        ],
    )
    assert res_b.exit_code != 0

    store = SqliteTaskStore(db_path)
    items = store.list_backlog_items(repo_alias="app", include_archived=True)
    assert len(items) == 1
    assert items[0].title == "Original A"
    assert items[0].status == BacklogItemStatus.OPEN
    assert Path(items[0].repo_path).resolve() == repo_a.resolve()


def test_cli_backlog_import_migrates_historical_dir_alias_to_configured_alias(
    tmp_path: Path,
) -> None:
    repo_path = tmp_path / "compass-factory"
    (repo_path / "docs" / "brain").mkdir(parents=True)
    backlog_md = repo_path / "docs" / "brain" / "backlog.md"
    backlog_md.write_text(
        (
            "## Standalone Features\n\n"
            "### [P1] Item Historico [OPEN]\n"
            "<!-- key: item-historico -->\n"
            "Detalle v1.\n"
        ),
        encoding="utf-8",
    )

    db_path = tmp_path / "factory.db"
    empty_cfg = tmp_path / "empty.yaml"
    empty_cfg.write_text("{}\n", encoding="utf-8")
    runner = CliRunner()

    # Step 1: Historical import without configured alias (stored under directory basename)
    res_first = runner.invoke(
        app,
        [
            "backlog",
            "import",
            "--repo",
            str(repo_path),
            "--db",
            str(db_path),
            "--global-config",
            str(empty_cfg),
            "--json",
        ],
    )
    assert res_first.exit_code == 0, res_first.output
    assert json.loads(res_first.output)["repo_alias"] == "compass-factory"

    store = SqliteTaskStore(db_path)
    hist_item = store.list_backlog_items(repo_alias="compass-factory")[0]
    t = store.create_task("task-cli-hist", str(repo_path), "Item Historico")
    store.transition_task(t.task_id, TaskStatus.RUNNING, current_stage="build")
    store.transition_task(t.task_id, TaskStatus.COMPLETED, current_stage="risk_gate")
    store.update_backlog_item(hist_item.item_id, task_id=t.task_id)

    # Step 2: Config later maps 'kband' -> repo_path; CLI --repo <path> must NOT duplicate
    configured_cfg = tmp_path / "configured.yaml"
    configured_cfg.write_text(
        f"web:\n  repos:\n    kband: {repo_path}\n",
        encoding="utf-8",
    )
    backlog_md.write_text(
        (
            "## Standalone Features\n\n"
            "### [P0] Item Historico Actualizado [DONE]\n"
            "<!-- key: item-historico -->\n"
            "Detalle v2.\n"
        ),
        encoding="utf-8",
    )

    res_second = runner.invoke(
        app,
        [
            "backlog",
            "import",
            "--repo",
            str(repo_path),
            "--db",
            str(db_path),
            "--global-config",
            str(configured_cfg),
            "--json",
        ],
    )
    assert res_second.exit_code == 0, res_second.output
    report = json.loads(res_second.output)
    assert report["repo_alias"] == "kband"
    assert report["created"] == 0
    assert report["updated"] == 1

    all_items = store.list_backlog_items(include_archived=True)
    assert len(all_items) == 1
    assert all_items[0].item_id == hist_item.item_id
    assert all_items[0].task_id == t.task_id
    assert all_items[0].repo_alias == "kband"
    assert all_items[0].title == "Item Historico Actualizado"
    assert all_items[0].status == BacklogItemStatus.DONE


def test_cli_backlog_export_preserves_historical_items_after_alias_change_without_import(
    tmp_path: Path,
) -> None:
    repo_path = tmp_path / "compass-factory"
    (repo_path / "docs" / "brain").mkdir(parents=True)
    backlog_md = repo_path / "docs" / "brain" / "backlog.md"
    backlog_md.write_text(
        (
            "# Backlog — compass-factory\n\n"
            "## Phase: Bloque Historico [P1] [OPEN]\n"
            "<!-- key: phase-bloque-hist -->\n"
            "Resumen fase.\n\n"
            "### Spec Historica 1 [P1] [DONE]\n"
            "<!-- key: spec-historica-1 -->\n"
            "Detalle 1.\n\n"
            "## Standalone Features\n\n"
            "### [P0] Spec Historica 2 [OPEN]\n"
            "<!-- key: spec-historica-2 -->\n"
            "Detalle 2.\n"
        ),
        encoding="utf-8",
    )

    db_path = tmp_path / "factory.db"
    empty_cfg = tmp_path / "empty.yaml"
    empty_cfg.write_text("{}\n", encoding="utf-8")
    runner = CliRunner()

    # Step 1: Historical import stored under directory basename 'compass-factory'
    res_import = runner.invoke(
        app,
        [
            "backlog",
            "import",
            "--repo",
            str(repo_path),
            "--db",
            str(db_path),
            "--global-config",
            str(empty_cfg),
            "--json",
        ],
    )
    assert res_import.exit_code == 0, res_import.output
    assert json.loads(res_import.output)["repo_alias"] == "compass-factory"

    # Step 2: Config later introduces alias 'demo' for the same repo_path,
    # and user runs `backlog export` BEFORE running `backlog import`.
    configured_cfg = tmp_path / "configured.yaml"
    configured_cfg.write_text(
        f"web:\n  repos:\n    demo: {repo_path}\n",
        encoding="utf-8",
    )
    backlog_md.write_text("# stale\n", encoding="utf-8")

    res_export = runner.invoke(
        app,
        [
            "backlog",
            "export",
            "--repo",
            str(repo_path),
            "--db",
            str(db_path),
            "--global-config",
            str(configured_cfg),
        ],
    )
    assert res_export.exit_code == 0, res_export.output

    exported_text = backlog_md.read_text(encoding="utf-8")
    assert "Bloque Historico" in exported_text
    assert "Spec Historica 1" in exported_text
    assert "Spec Historica 2" in exported_text
    assert "spec-historica-1" in exported_text
    assert "spec-historica-2" in exported_text


def test_export_to_markdown_rejects_ambiguous_split_aliases_for_same_repo(
    tmp_path: Path,
) -> None:
    repo_path = tmp_path / "compass-factory"
    (repo_path / "docs" / "brain").mkdir(parents=True)
    backlog_md = repo_path / "docs" / "brain" / "backlog.md"
    original_md = "# Backlog — untouched\n\n### Keep me [OPEN]\n"
    backlog_md.write_text(original_md, encoding="utf-8")

    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()
    svc = BacklogService(store=store)

    svc.create_item(
        repo_alias="compass-factory",
        repo_path=repo_path,
        title="Item Under Old Alias",
    )
    svc.create_item(
        repo_alias="demo",
        repo_path=repo_path,
        title="Item Under New Alias",
    )

    with pytest.raises(ValueError, match="Ambiguous|multiple aliases"):
        svc.export_to_markdown("demo", repo_path)

    assert backlog_md.read_text(encoding="utf-8") == original_md


def test_cli_backlog_import_prefers_web_repos_over_telegram_repos_on_shared_alias(
    tmp_path: Path,
) -> None:
    repo_web = tmp_path / "repo-web"
    repo_tg = tmp_path / "repo-tg"
    (repo_web / "docs" / "brain").mkdir(parents=True)
    (repo_tg / "docs" / "brain").mkdir(parents=True)
    (repo_web / "docs" / "brain" / "backlog.md").write_text(
        (
            "## Standalone Features\n\n"
            "### [P1] Web Repo Spec [OPEN]\n"
            "<!-- key: web-repo-spec -->\n"
            "From web repo.\n"
        ),
        encoding="utf-8",
    )

    cfg_path = tmp_path / "global.yaml"
    cfg_path.write_text(
        (
            f"telegram:\n  repos:\n    shared: {repo_tg}\n"
            f"web:\n  repos:\n    shared: {repo_web}\n"
        ),
        encoding="utf-8",
    )
    db_path = tmp_path / "factory.db"
    runner = CliRunner()

    res = runner.invoke(
        app,
        [
            "backlog",
            "import",
            "--repo",
            str(repo_web),
            "--db",
            str(db_path),
            "--global-config",
            str(cfg_path),
            "--json",
        ],
    )
    assert res.exit_code == 0, res.output
    report = json.loads(res.output)
    assert report["repo_alias"] == "shared"
    assert report["created"] == 1


def test_cli_backlog_import_reports_conflicts_without_failing(tmp_path: Path) -> None:
    repo_path = tmp_path / "repo-cli-conflict"
    (repo_path / "docs" / "brain").mkdir(parents=True)
    backlog_md = repo_path / "docs" / "brain" / "backlog.md"
    backlog_md.write_text(
        "# Backlog — demo\n\n## Standalone Features\n\n"
        "### [P2] Ficha Base [OPEN]\n<!-- key: ficha-cli -->\nDetalle base.\n",
        encoding="utf-8",
    )
    cfg_path = tmp_path / "global.yaml"
    cfg_path.write_text(f"web:\n  repos:\n    demo: {repo_path}\n", encoding="utf-8")
    db_path = tmp_path / "factory.db"
    runner = CliRunner()

    res_first = runner.invoke(
        app,
        [
            "backlog", "import", "--repo", "demo",
            "--db", str(db_path), "--global-config", str(cfg_path),
        ],
    )
    assert res_first.exit_code == 0, res_first.output

    store = SqliteTaskStore(db_path)
    item = store.find_backlog_item_by_source_key("demo", "ficha-cli")
    assert item is not None
    store.update_backlog_item(item.item_id, details_md="Detalle kband CLI.")
    backlog_md.write_text(
        "# Backlog — demo\n\n## Standalone Features\n\n"
        "### [P2] Ficha Base [OPEN]\n<!-- key: ficha-cli -->\nDetalle markdown CLI.\n",
        encoding="utf-8",
    )

    res_text = runner.invoke(
        app,
        [
            "backlog", "import", "--repo", "demo",
            "--db", str(db_path), "--global-config", str(cfg_path),
        ],
    )
    assert res_text.exit_code == 0, res_text.output
    assert "conflicts=1" in res_text.output
    assert "ficha-cli" in res_text.output
    assert "details_md" in res_text.output

    res_json = runner.invoke(
        app,
        [
            "backlog", "import", "--repo", "demo", "--db", str(db_path),
            "--global-config", str(cfg_path), "--json",
        ],
    )
    assert res_json.exit_code == 0, res_json.output
    payload = json.loads(res_json.output)
    assert payload["conflicted"] == 1
    assert payload["conflicts"][0]["source_key"] == "ficha-cli"
    assert payload["conflicts"][0]["fields"] == ["details_md"]
    assert store.get_backlog_item(item.item_id).details_md == "Detalle kband CLI."
