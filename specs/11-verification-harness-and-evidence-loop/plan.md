# Plan Técnico: Spec 11 (`11-verification-harness-and-evidence-loop`)

> **Spec de referencia**: [`specs/11-verification-harness-and-evidence-loop/spec.md`](spec.md)

---

## 1. Architecture Alignment

Alineación estricta con [`docs/brain/architecture.md`](../../docs/brain/architecture.md):

- **Arquitectura Hexagonal (Reglas 1–2, 4)**:
  - Toda lógica de detección Anti-Gaming, construcción/serialización de `VerificationEvidence`, formateo de contexto *Skeptic* para el Auditor, tabla Markdown para PR y *Exception Report* reside en un módulo puro sin I/O: `src/compass_factory/core/verification.py`.
  - Cero hardcoding personal (`Zero Personal Hardcoding`), tipado estricto en todos los contratos nuevos.
- **TDD en Seams reales (Regla 3)**:
  - Tests unitarios puros sobre `core/verification.py` y `core/risk_gate.py`.
  - Tests de integración reales sobre repositorios Git en `tmp_path` (`GitWorktreeManager.inspect_diff_details`), SQLite real (`SqliteTaskStore` con migración idempotente), `SddPipelineOrchestrator` con `SubprocessChecker` real, `JsonlFileNotifier`, `TelegramNotifier`, `TelegramBotService` y `CliRunner`.
- **Thin Client CLI (Regla 6)**:
  - `cli.py` solo añade `--json` y renderizado de `verification_evidence` en `factory status`, delegando parsing/formateo en `core/verification.py`.
- **Extensibilidad Abierta (Regla 7)**:
  - `VerificationEvidence` incluye `artifacts: tuple[EvidenceArtifact, ...] = ()` para acoplar sin rotura de esquema futuras evidencias multimedia (PNG/MP4 de Playwright / `e2e.com`) en Fase 4 PWA.
  - Los 4 workflows declarativos (`sdd`, `odd`, `compass-odd`, `odd-no-rdd`) activan `e2e_cmd` por contrato sin acoplar `core/` a Playwright ni a ningún framework externo.

---

## 2. ADR Gate

Consulta realizada a [`docs/brain/decisions/index.md`](../../docs/brain/decisions/index.md):

- **ADR-0001 (Arquitectura Hexagonal)**: Cumplido. Los nuevos contratos (`inspect_diff_details`, `save_verification_evidence`) se añaden en `ports/` y sus implementaciones concretas en `adapters/`, manteniendo `core/` libre de I/O.
- **ADR-0002 (Contrato `compass-harness`, FSM, `AgentRunner` y Persistencia Dual)**: Cumplido. No se alteran los 7 estados del Nivel 1 de la FSM ni se rompe compatibilidad con `compass-harness`; al contrario, se completa la alineación ejecutando `e2e_cmd` leído desde `docs/brain/architecture.md`. No requiere un nuevo ADR.

## 3. UI / Frontend Gate

- Esta Spec 11 **no** crea ni modifica interfaz visual web (HTML/CSS/React/Vue/Svelte). No aplica el UI Gate; la parte visual/multimedia queda alineada con Fase 4 (Compass Control Center PWA) en `docs/PRODUCT_INTENT.md`.

---

## 4. Diseño Detallado por Componente

### 4.1 Modelos y Dominio Puro (`core/models.py`, `core/verification.py`, `core/risk_gate.py`)
- En `core/models.py`:
  - `FileDiffDetail(path, status, added_lines, deleted_lines, added_content_lines=())`
  - `TamperingReport(flagged, deleted_test_files=(), modified_test_files=(), added_skip_markers=(), modified_check_configs=(), reasons=())`
  - `CheckEvidenceItem(command, passed, exit_code, duration_sec, error_excerpt=None)`
  - `EvidenceArtifact(path, kind, mime_type=None, size_bytes=None)`
  - `VerificationEvidence(stage_id, checks=(), all_checks_passed=True, tampering=TamperingReport(flagged=False), risk_level=None, triggered_risk_rules=(), exception_summary=None, artifacts=(), recorded_at="")`
  - `TaskRecord.verification_evidence_json: str | None = None`
  - `NotificationEvent.evidence: VerificationEvidence | None = None`
- En `core/verification.py`:
  - `is_test_path(path)` y `is_check_config_path(path)` (con patrones claros y acotados; excluye `pyproject.toml` de `is_check_config_path` porque ya está protegido por `RiskPolicyConfig.protected_paths`).
  - `analyze_test_tampering(diff_details)` evaluando:
    1. Tests preexistentes borrados (`status == "D"`).
    2. Tests preexistentes editados eliminando líneas (`status in {"M", "R"}` y `deleted_lines > 0`).
    3. Líneas `+` nuevas en archivos de test con marcadores de skip/xfail (`@pytest.mark.skip`, `@pytest.mark.skipif`, `@pytest.mark.xfail`, `pytest.skip(`, `pytest.xfail(`, `unittest.skip`, `test.skip(`, `it.skip(`, `describe.skip(`, `xit(`, `xtest(`).
    4. Archivos dedicados de configuración de verificación modificados o borrados.
  - Helpers de serialización JSON (`serialize_verification_evidence`, `deserialize_verification_evidence`) tolerantes a JSON nulo/corrupto.
  - Formateadores puros:
    - `format_auditor_verification_context(evidence, tampering)`
    - `format_pr_evidence_markdown(evidence)`
    - `format_evidence_compact_summary(evidence)`
    - `format_exception_report(task_id, stage_id, error, evidence, attempts)`
- En `core/risk_gate.py`:
  - `evaluate_risk(..., tampering: TamperingReport | None = None)`: si `tampering` tiene `flagged=True`, añade `test_tampering:<reason>` a `triggered` y fuerza `HIGH_RISK` (`requires_human_approval=True`, `auto_merge_allowed=False`).
  - `evaluate_rdd_review_plan(..., tampering: TamperingReport | None = None)`: propaga `tampering` a `evaluate_risk`, garantizando que cualquier manipulación de tests sube automáticamente a `RddReviewTier.HIGH` (4R, `skip_reviewer=False`).

### 4.2 Inspección Detallada de Diff (`ports/worktree_manager.py`, `adapters/git_worktree.py`)
- Añadir `inspect_diff_details(worktree_path: Path, base_ref: str = "HEAD") -> tuple[FileDiffDetail, ...]` a `WorktreeManagerPort` y `GitWorktreeManager` (`inspect_worktree_diff_details`).
- Implementación limpia usando `git diff --name-status --no-renames <base_ref>`, `git diff --numstat --no-renames <base_ref>`, `git diff -U0 --no-renames <base_ref>` (extrayendo únicamente líneas `+` añadidas para rutas detectadas por `is_test_path`, manteniendo consumo mínimo de memoria) y ficheros *untracked* (`git ls-files -z --others --exclude-standard`, también leyendo líneas si son ficheros de test para detectar `skip` en tests nuevos).

### 4.3 Persistencia SQLite (`ports/task_store.py`, `adapters/sqlite_store.py`)
- Añadir `verification_evidence_json TEXT` a `_SCHEMA_SQL` y migración idempotente `_ensure_column(conn, "tasks", "verification_evidence_json", "TEXT")` en `initialize()`.
- Añadir `save_verification_evidence(task_id: str, evidence_json: str | None) -> TaskRecord` a `TaskStorePort` y `SqliteTaskStore`.

### 4.4 Workflows, Orquestador y Salidas (`workflows/*.yaml`, `core/orchestrator.py`, `core/telegram_bot.py`, `adapters/notifiers.py`, `cli.py`)
- Añadir `e2e_cmd` a los 4 workflows nativos (`sdd.yaml`, `odd.yaml`, `compass-odd.yaml`, `odd-no-rdd.yaml`).
- En `SddPipelineOrchestrator`:
  - `_inspect_tampering(worktree_path, base_ref)` usando `inspect_diff_details` + `analyze_test_tampering`.
  - `_run_command_stage`: construye y persiste `VerificationEvidence` en SQLite tras cada ejecución de checks.
  - `_run_agent_stage_with_decision`: cuando `expects_audit_verdict(stage)`, carga la última evidencia de SQLite, calcula el `TamperingReport` actual, lo pasa a `evaluate_rdd_review_plan` e inyecta `format_auditor_verification_context` en `build_stage_prompt`.
  - `_run_gate_stage`: pasa `tampering` a `evaluate_risk`, actualiza la evidencia persistida con `risk_level` y `triggered_risk_rules`, adjunta `format_pr_evidence_markdown` al cuerpo del Draft PR y emite `NotificationEvent` con `evidence` y resumen compacto en `message`.
  - `_finalize_completed`: adjunta `format_pr_evidence_markdown` al cuerpo del PR final y emite `NotificationEvent` con `evidence`.
  - `_fail_task`: genera `format_exception_report` a partir de la última evidencia y pasos registrados y lo emite en `task_failed` (con `evidence` adjunta en `NotificationEvent`).
- En `adapters/notifiers.py`: `JsonlFileNotifier` ya usa `asdict(event)`, por lo que `NotificationEvent.evidence` se serializa automáticamente como objeto JSON limpio (`null` si no existe).
- En `core/telegram_bot.py`: `/status <task-id>` incluye línea compacta de evidencia si `task.verification_evidence_json` está presente.
- En `cli.py`: `factory status [task_id] [--db] [--json]` renderiza el resumen de verificación en tabla y emite `verification_evidence` deserializado bajo `--json`.

---

## 5. Seams bajo Prueba (`tests/`)

1. **`tests/test_verification_core.py`**:
   - Tests unitarios puros de `analyze_test_tampering` (nuevo test limpio, adición pura limpia, borrado de test, edición destructiva de test preexistente, skip/xfail nuevo en Python/JS, edición de `pytest.ini`/`ruff.toml`, no falso positivo en `pyproject.toml` ni en código de producción).
   - Tests de `evaluate_risk` y `evaluate_rdd_review_plan` forzando `HIGH_RISK` / `RddReviewTier.HIGH` ante `tampering.flagged=True`.
   - Tests de serialización/deserialización de `VerificationEvidence`, `format_auditor_verification_context`, `format_pr_evidence_markdown` y `format_exception_report`.
2. **`tests/test_verification_adapters.py`**:
   - Tests reales sobre repositorio Git en `tmp_path` para `GitWorktreeManager.inspect_diff_details` (archivo nuevo, test modificado con borrado, test borrado, skip añadido en test untracked y tracked).
   - Tests reales de migración SQLite pre-Spec-11 + `SqliteTaskStore.save_verification_evidence`.
   - Tests de workflows nativos (`sdd`, `odd`, `compass-odd`, `odd-no-rdd`) confirmando presencia de `e2e_cmd` y ejecución real cuando `e2e_cmd != "N/A"`.
3. **`tests/test_orchestrator_verification_evidence.py`**:
   - Flujo end-to-end del orquestador donde el Builder introduce manipulación de tests: verifica que el Auditor recibe `Verification & Evidence Context` (checks reales + alerta Anti-Gaming + regla *Skeptic*), `RiskGate` fuerza `HIGH_RISK` (impidiendo `auto_merge_low_risk`), el cuerpo del Draft PR contiene `## Verification Evidence`, y `events.jsonl` persiste `evidence` como objeto JSON.
   - Flujo de fallo (`task_failed`) verificando que Telegram/notifier recibe el **Exception Report** estructurado con los checks fallidos.
   - Flujo de éxito limpio (`auto_merge_low_risk=True` con test nuevo) verificando que el PR final contiene `## Verification Evidence` y no hay falsos positivos de Anti-Gaming.
   - Tests de visibilidad en `TelegramBotService` (`/status <id>`) y CLI (`factory status <id>` y `factory status <id> --json`).
