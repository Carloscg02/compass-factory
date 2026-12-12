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
