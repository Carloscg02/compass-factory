"""Pure domain TDD tests for on-demand operational context resolution (Spec 24)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from compass_factory.core.models import (
    InstallationOperationalFact,
    OperationalContextConfig,
    OperationalFactLevel,
    OperationalFreshness,
    OperationalIssueKind,
    OperationalProbeConfig,
    OperationalProbeResult,
    ProjectOperationalConfig,
)
from compass_factory.core.operational_context import (
    format_operational_context_for_stage,
    format_operational_trace_block,
    parse_operation_sheet,
    parse_operational_trace_block,
    parse_operations_index,
    resolve_operational_context,
    sanitize_operational_text,
)


class _RecordingProbe:
    def __init__(self, responses: dict[str, OperationalProbeResult] | None = None) -> None:
        self.responses = responses or {}
        self.calls: list[tuple[str, int | None]] = []

    def run_probe(
        self, probe: OperationalProbeConfig, *, max_timeout_sec: int | None = None
    ) -> OperationalProbeResult:
        self.calls.append((probe.id, max_timeout_sec))
        if probe.id in self.responses:
            return self.responses[probe.id]
        return OperationalProbeResult(
            probe_id=probe.id,
            ok=False,
            error="no fake probe response configured",
            observed_at="2026-12-14T12:00:00Z",
        )


def _write_ops_repo(
    repo: Path,
    *,
    index_rows: list[str],
    sheets: dict[str, str],
) -> None:
    ops_dir = repo / "docs" / "brain" / "operations"
    ops_dir.mkdir(parents=True, exist_ok=True)
    header = "\n".join(
        [
            "# Indice de Contexto Operativo",
            "",
            "| Tema | Tareas aplicables | Entorno | Ficha |",
            "|---|---|---|---|",
            "| *(ejemplo-servicio)* | *(despliegue, salud)* | *(staging)* | *(`<tema>.md`)* |",
            *index_rows,
            "",
        ]
    )
    (ops_dir / "index.md").write_text(header, encoding="utf-8")
    for rel_path, content in sheets.items():
        target = ops_dir / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


def test_parse_operations_index_ignores_fences_and_placeholders() -> None:
    raw = """# Indice de Contexto Operativo

```markdown
| fake-topic | deploy | production | fake.md |
```

| Tema | Tareas aplicables | Entorno | Ficha |
|---|---|---|---|
| *(ejemplo-servicio)* | *(despliegue, salud)* | *(staging)* | *(`<tema>.md`)* |
| `ci-cd-deploy` | despliegue, systemd, salud | `production` | [`ci-cd.md`](production/ci-cd.md) |
| `db-backups` | migracion, postgres | `staging` | db-backups.md |
"""
    refs = parse_operations_index(raw)
    assert len(refs) == 2
    assert refs[0].topic == "ci-cd-deploy"
    assert refs[0].applicable_tasks == ("despliegue", "systemd", "salud")
    assert refs[0].environment == "production"
    assert refs[0].relative_path == "production/ci-cd.md"
    assert refs[1].topic == "db-backups"
    assert refs[1].environment == "staging"
    assert refs[1].relative_path == "db-backups.md"


def test_parse_operation_sheet_extracts_levels_and_ignores_template_placeholders() -> None:
    content = """# Ficha Operativa: `ci-cd-deploy`

- **Tema**: `ci-cd-deploy`
- **Tareas aplicables**: despliegue, verificacion de salud, systemd
- **Entorno**: `production`
- **Fuente autorizada**: `probe:health-bind`

## 1. Referencias Logicas
- Variables esperadas: `env:HEALTH_URL`

## 2. Afirmaciones por Nivel de Evidencia

### Ejemplo
- `health_url`: `http://127.0.0.1:8787/health`

### Valor declarado
- `health_url`: `http://10.20.30.40:8787/api/health`

### Hecho observado
- **Observacion**: *(pendiente de registrar comprobacion real)*
- **Fecha**: `YYYY-MM-DD`
- **Vigencia**: *(p. ej. 7d / 24h)*
- **Verificacion**: *(comando o fuente autorizada utilizada)*
"""
    doc = parse_operation_sheet("production/ci-cd.md", content)
    assert doc.topic == "ci-cd-deploy"
    assert doc.environment == "production"
    assert doc.authorized_source == "probe:health-bind"
    assert len(doc.example_facts) == 1
    assert doc.example_facts[0].key == "health_url"
    assert doc.example_facts[0].value == "http://127.0.0.1:8787/health"
    assert len(doc.declared_facts) == 1
    assert doc.declared_facts[0].value == "http://10.20.30.40:8787/api/health"
    assert doc.observed_facts == ()
    assert doc.missing_observed_placeholder is True


def test_sanitize_operational_text_redacts_secrets_tokens_and_private_paths() -> None:
    raw = (
        "token: ghp_abcdefghijklmnopqrstuvwxyz012345\n"
        "password=super-secret-value-99\n"
        "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9\n"
        "key_path=/home/alice/ssh/deploy_key\n"
        "win_path=C:\\Users\\alice\\secrets.txt\n"
        "-----BEGIN OPENSSH PRIVATE KEY-----\n"
        "b3BlbnNzaC1rZXktdjEAAAA=\n"
        "-----END OPENSSH PRIVATE KEY-----\n"
        "safe=env:API_TOKEN\n"
    )
    sanitized, reasons = sanitize_operational_text(raw)
    assert "ghp_abcdefghijklmnopqrstuvwxyz012345" not in sanitized
    assert "super-secret-value-99" not in sanitized
    assert "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9" not in sanitized
    assert "/home/alice/" not in sanitized
    assert "C:\\Users\\alice\\" not in sanitized
    assert "b3BlbnNzaC1rZXktdjEAAAA=" not in sanitized
    assert "env:API_TOKEN" in sanitized
    assert len(reasons) >= 4


def test_repo_without_operations_dir_returns_empty_bundle(tmp_path: Path) -> None:
    repo = tmp_path / "plain-repo"
    repo.mkdir()
    probe = _RecordingProbe()
    bundle = resolve_operational_context(
        workspace_dir=repo,
        repo_path=repo,
        task_text="Refactor unit tests for calculator",
        config=OperationalContextConfig(),
        stage_role="planner",
        probe_runner=probe,
    )
    assert bundle.has_content is False
    assert bundle.selected_sheets == ()
    assert bundle.facts == ()
    assert bundle.issues == ()
    assert probe.calls == []
    assert format_operational_context_for_stage(bundle, "planner", 2400) is None


def test_ui_task_even_mentioning_service_status_and_health_copy_selects_zero_sheets(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "kband-ui"
    _write_ops_repo(
        repo,
        index_rows=[
            "| `ci-cd-deploy` | despliegue, estado del servicio, health, systemd | "
            "`production` | ci-cd.md |"
        ],
        sheets={
            "ci-cd.md": """# Ficha Operativa: `ci-cd-deploy`

- **Tema**: `ci-cd-deploy`
- **Tareas aplicables**: despliegue, estado del servicio, health, systemd
- **Entorno**: `production`
- **Fuente autorizada**: `probe:health-bind`

### Hecho observado
- `health_url`: `http://10.20.30.40:8787/api/health`
- **Fecha**: `2026-12-14T10:00:00Z`
- **Vigencia**: `24h`
"""
        },
    )
    probe = _RecordingProbe(
        {
            "probe:health-bind": OperationalProbeResult(
                probe_id="probe:health-bind",
                ok=True,
                value="http://10.20.30.40:8787/api/health",
                observed_at="2026-12-14T11:00:00Z",
            )
        }
    )
    config = OperationalContextConfig(
        default_environment="production",
        projects={
            "kband-ui": ProjectOperationalConfig(
                project_key="kband-ui",
                repo_path=str(repo),
                probes=(
                    OperationalProbeConfig(
                        id="probe:health-bind",
                        command=("echo", "ok"),
                        environment="production",
                        topic="ci-cd-deploy",
                        fact_key="health_url",
                        verify_on_resolve=True,
                    ),
                ),
            )
        },
    )

    # Pure UI copy task mentioning "estado del servicio" and "health" (quoted and unquoted)
    for ui_task in (
        "Ajustar tipografia y contraste en web/src/features/factory/StatusBar.tsx "
        'para mostrar «estado del servicio» y etiqueta "health" en la cabecera movil',
        "Mejorar contraste de tipografia en interfaz UI y cabecera movil para "
        "estado del servicio y health",
    ):
        probe.calls.clear()
        bundle = resolve_operational_context(
            workspace_dir=repo,
            repo_path=repo,
            task_text=ui_task,
            config=config,
            stage_role="planner",
            probe_runner=probe,
            now=datetime(2026, 12, 14, 12, 0, tzinfo=UTC),
        )
        assert bundle.has_content is False
        assert bundle.selected_sheets == ()
        assert bundle.facts == ()
        assert probe.calls == []
        assert any(o.reason == "irrelevant_ui_task" for o in bundle.omissions)


def test_ambiguous_environment_never_mixes_staging_and_production(tmp_path: Path) -> None:
    repo = tmp_path / "ambiguous-env-repo"
    _write_ops_repo(
        repo,
        index_rows=[
            "| `ci-cd-deploy` | despliegue, systemd, salud | `staging` | staging.md |",
            "| `ci-cd-deploy` | despliegue, systemd, salud | `production` | production.md |",
        ],
        sheets={
            "staging.md": (
                "# Ficha Operativa: `ci-cd-deploy`\n"
                "- **Entorno**: `staging`\n"
                "- **Fuente autorizada**: `install:systemd`\n"
                "### Hecho observado\n"
                "- `health_url`: `http://192.168.50.9:8787/staging`\n"
                "- **Fecha**: `2026-12-14T10:00:00Z`\n"
                "- **Vigencia**: `24h`\n"
            ),
            "production.md": (
                "# Ficha Operativa: `ci-cd-deploy`\n"
                "- **Entorno**: `production`\n"
                "- **Fuente autorizada**: `install:systemd`\n"
                "### Hecho observado\n"
                "- `health_url`: `http://10.20.30.40:8787/prod`\n"
                "- **Fecha**: `2026-12-14T10:00:00Z`\n"
                "- **Vigencia**: `24h`\n"
            ),
        },
    )
    bundle = resolve_operational_context(
        workspace_dir=repo,
        repo_path=repo,
        task_text="Revisar despliegue systemd y salud",
        config=OperationalContextConfig(default_environment=None),
        stage_role="planner",
        now=datetime(2026, 12, 14, 12, 0, tzinfo=UTC),
    )
    assert bundle.selected_sheets == ()
    assert bundle.facts == ()
    assert any(i.kind == OperationalIssueKind.MISSING for i in bundle.issues)
    assert any(o.reason == "ambiguous_environment" for o in bundle.omissions)
    rendered = format_operational_context_for_stage(bundle, "planner", 2400) or ""
    assert "192.168.50.9" not in rendered
    assert "10.20.30.40" not in rendered


def test_blocks_path_traversal_symlinks_and_private_local_never_read(tmp_path: Path) -> None:
    repo = tmp_path / "sec-repo"
    (repo / "docs").mkdir(parents=True)
    (repo / "docs" / "PRIVATE_LOCAL.md").write_text(
        "SENTINEL_PRIVATE_LOCAL_DO_NOT_LEAK_123", encoding="utf-8"
    )
    outside = tmp_path / "outside_secret.md"
    outside.write_text("SENTINEL_OUTSIDE_SYMLINK_SECRET_456", encoding="utf-8")

    _write_ops_repo(
        repo,
        index_rows=[
            "| `deploy-private` | deploy | `production` | ../../PRIVATE_LOCAL.md |",
            "| `deploy-symlink` | deploy | `production` | escape.md |",
        ],
        sheets={},
    )
    escape_link = repo / "docs" / "brain" / "operations" / "escape.md"
    escape_link.symlink_to(outside)

    bundle = resolve_operational_context(
        workspace_dir=repo,
        repo_path=repo,
        task_text="[env:production] Desplegar servicio con deploy",
        config=OperationalContextConfig(),
        stage_role="planner",
    )
    assert bundle.selected_sheets == ()
    blocked = [i for i in bundle.issues if i.kind == OperationalIssueKind.PATH_BLOCKED]
    assert len(blocked) == 2
    formatted = format_operational_context_for_stage(bundle, "planner", 2400) or ""
    assert "SENTINEL_PRIVATE_LOCAL_DO_NOT_LEAK_123" not in formatted
    assert "SENTINEL_OUTSIDE_SYMLINK_SECRET_456" not in formatted


def test_observed_overrides_example_mismatch_and_project_environment_isolation(
    tmp_path: Path,
) -> None:
    repo_a = tmp_path / "project-a"
    repo_b = tmp_path / "project-b"
    _write_ops_repo(
        repo_a,
        index_rows=[
            "| `ci-cd-deploy` | despliegue, salud, systemd | `production` | prod-deploy.md |",
            "| `ci-cd-deploy` | despliegue, salud, systemd | `staging` | staging-deploy.md |",
        ],
        sheets={
            "prod-deploy.md": """# Ficha Operativa: `ci-cd-deploy`

- **Tema**: `ci-cd-deploy`
- **Tareas aplicables**: despliegue, salud, systemd
- **Entorno**: `production`
- **Fuente autorizada**: `install:systemd`

### Ejemplo
- `health_url`: `http://127.0.0.1:8787/health`

### Valor declarado
- `health_url`: `http://10.20.30.40:8787/api/health`
""",
            "staging-deploy.md": """# Ficha Operativa: `ci-cd-deploy`

- **Tema**: `ci-cd-deploy`
- **Tareas aplicables**: despliegue, salud, systemd
- **Entorno**: `staging`
- **Fuente autorizada**: `install:systemd`

### Hecho observado
- `health_url`: `http://192.168.50.9:8787/staging-health`
- **Fecha**: `2026-12-14T10:00:00Z`
- **Vigencia**: `24h`
""",
        },
    )
    _write_ops_repo(
        repo_b,
        index_rows=["| `ci-cd-deploy` | despliegue, salud | `production` | b-prod.md |"],
        sheets={
            "b-prod.md": """# Ficha Operativa: `ci-cd-deploy`

- **Tema**: `ci-cd-deploy`
- **Entorno**: `production`
- **Fuente autorizada**: `install:b`

### Hecho observado
- `health_url`: `http://10.99.99.99:9000/b-health`
- **Fecha**: `2026-12-14T10:00:00Z`
- **Vigencia**: `24h`
"""
        },
    )

    config = OperationalContextConfig(
        projects={
            "project-a": ProjectOperationalConfig(
                project_key="project-a",
                repo_path=str(repo_a),
                facts=(
                    InstallationOperationalFact(
                        key="health_url",
                        value="http://10.20.30.40:8787/api/health",
                        topic="ci-cd-deploy",
                        environment="production",
                        level=OperationalFactLevel.OBSERVED,
                        source="install:systemd",
                        observed_at="2026-12-14T11:00:00Z",
                        ttl="24h",
                    ),
                ),
            ),
            "project-b": ProjectOperationalConfig(
                project_key="project-b",
                repo_path=str(repo_b),
                facts=(
                    InstallationOperationalFact(
                        key="health_url",
                        value="http://10.99.99.99:9000/b-health",
                        topic="ci-cd-deploy",
                        environment="production",
                        level=OperationalFactLevel.OBSERVED,
                        source="install:b",
                        observed_at="2026-12-14T11:00:00Z",
                        ttl="24h",
                    ),
                ),
            ),
        }
    )

    bundle_a_prod = resolve_operational_context(
        workspace_dir=repo_a,
        repo_path=repo_a,
        task_text="[env:production] Publicar despliegue systemd y comprobar salud",
        config=config,
        stage_role="planner",
        now=datetime(2026, 12, 14, 12, 0, tzinfo=UTC),
    )
    assert bundle_a_prod.environment == "production"
    assert bundle_a_prod.selected_sheets == ("prod-deploy.md",)
    assert any(
        o.item == "staging-deploy.md" and o.reason == "environment_mismatch"
        for o in bundle_a_prod.omissions
    )
    assert any(i.kind == OperationalIssueKind.EXAMPLE_MISMATCH for i in bundle_a_prod.issues)

    observed_vals = [
        f.value
        for f in bundle_a_prod.facts
        if f.level == OperationalFactLevel.OBSERVED and f.freshness == OperationalFreshness.VALID
    ]
    assert observed_vals == ["http://10.20.30.40:8787/api/health"]
    rendered = format_operational_context_for_stage(bundle_a_prod, "planner", 2400) or ""
    assert "http://10.20.30.40:8787/api/health" in rendered
    assert "192.168.50.9" not in rendered
    assert "10.99.99.99" not in rendered
    assert "default-PROCEED" in rendered


def test_expired_contradictory_missing_and_probe_refresh(tmp_path: Path) -> None:
    repo = tmp_path / "epistemic-repo"
    _write_ops_repo(
        repo,
        index_rows=[
            "| `ci-cd-deploy` | deploy, health | `production` | deploy.md |",
        ],
        sheets={
            "deploy.md": """# Ficha Operativa: `ci-cd-deploy`

- **Tema**: `ci-cd-deploy`
- **Entorno**: `production`
- **Fuente autorizada**: `probe:service-port`

### Valor declarado
- `listen_addr`: `10.0.0.5:8787`
- `service_unit`: *(pendiente)*

### Hecho observado
- `listen_addr`: `10.0.0.1:8787`
- **Fecha**: `2026-12-01T00:00:00Z`
- **Vigencia**: `24h`
"""
        },
    )
    now = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
    cfg = OperationalContextConfig(
        default_environment="production",
        projects={
            "epistemic-repo": ProjectOperationalConfig(
                project_key="epistemic-repo",
                repo_path=str(repo),
                probes=(
                    OperationalProbeConfig(
                        id="probe:service-port",
                        command=("echo", "10.0.0.9:8787"),
                        environment="production",
                        topic="ci-cd-deploy",
                        fact_key="listen_addr",
                        ttl="12h",
                        timeout_sec=5,
                    ),
                ),
            )
        },
    )

    # Without probe refresh -> EXPIRED + CONTRADICTORY + MISSING
    bundle_no_probe = resolve_operational_context(
        workspace_dir=repo,
        repo_path=repo,
        task_text="Deploy service and verify port",
        config=cfg,
        stage_role="planner",
        now=now,
    )
    kinds_no_probe = {issue.kind for issue in bundle_no_probe.issues}
    assert OperationalIssueKind.EXPIRED in kinds_no_probe
    assert OperationalIssueKind.CONTRADICTORY in kinds_no_probe
    assert OperationalIssueKind.MISSING in kinds_no_probe

    # Probe runs once, refreshes EXPIRED, and flags CONTRADICTORY against declared 10.0.0.5:8787
    probe = _RecordingProbe(
        {
            "probe:service-port": OperationalProbeResult(
                probe_id="probe:service-port",
                ok=True,
                value="10.0.0.9:8787",
                observed_at=now.isoformat(),
            )
        }
    )
    bundle_with_probe = resolve_operational_context(
        workspace_dir=repo,
        repo_path=repo,
        task_text="Deploy service and verify port",
        config=cfg,
        stage_role="discovery",
        probe_runner=probe,
        max_probe_timeout_sec=10,
        now=now,
    )
    assert probe.calls == [("probe:service-port", 10)]
    assert any(
        f.source == "probe:probe:service-port" and f.freshness == OperationalFreshness.VALID
        for f in bundle_with_probe.facts
    )
    assert any(i.kind == OperationalIssueKind.CONTRADICTORY for i in bundle_with_probe.issues)


def test_budget_truncation_and_discovery_trace_delta(tmp_path: Path) -> None:
    repo = tmp_path / "trace-repo"
    _write_ops_repo(
        repo,
        index_rows=[
            "| `ci-cd-deploy` | deploy, systemd | `production` | deploy.md |",
            "| `backup-db` | backup, database | `production` | backup.md |",
        ],
        sheets={
            "deploy.md": """# Ficha Operativa: `ci-cd-deploy`

- **Tema**: `ci-cd-deploy`
- **Entorno**: `production`
- **Fuente autorizada**: `install:ops`

### Hecho observado
- `health_url`: `http://10.20.30.40:8787/api/health`
- `notes`: """
            + ("very-long-operational-note " * 60)
            + """
- **Fecha**: `2026-12-14T10:00:00Z`
- **Vigencia**: `6h`
""",
            "backup.md": (
                "# Ficha Operativa: `backup-db`\n"
                "- **Entorno**: `production`\n"
                "- **Fuente autorizada**: `install:ops`\n"
                "### Ejemplo\n"
                "- dump: x\n"
            ),
        },
    )
    t0 = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
    bundle_t0 = resolve_operational_context(
        workspace_dir=repo,
        repo_path=repo,
        task_text="[env:production] Deploy systemd service",
        config=OperationalContextConfig(),
        stage_role="discovery",
        now=t0,
    )
    rendered = format_operational_context_for_stage(bundle_t0, "auditor", 420)
    assert rendered is not None
    assert len(rendered) <= 420
    assert "Omitted:" in rendered

    trace_block = format_operational_trace_block(bundle_t0)
    assert trace_block is not None
    parsed_trace = parse_operational_trace_block(f"Brief body\n\n{trace_block}")
    assert parsed_trace is not None
    assert parsed_trace.fingerprint == bundle_t0.receipt.fingerprint

    # Advance clock past 6h TTL -> discovery_deltas highlights expiry/change
    bundle_t1 = resolve_operational_context(
        workspace_dir=repo,
        repo_path=repo,
        task_text="[env:production] Deploy systemd service",
        config=OperationalContextConfig(),
        stage_role="planner",
        now=t0 + timedelta(hours=10),
        discovery_trace=parsed_trace,
    )
    assert any(i.kind == OperationalIssueKind.EXPIRED for i in bundle_t1.issues)
    assert bundle_t1.discovery_deltas
    planner_text = format_operational_context_for_stage(bundle_t1, "planner", 2400) or ""
    assert "Changed Since Discovery:" in planner_text
