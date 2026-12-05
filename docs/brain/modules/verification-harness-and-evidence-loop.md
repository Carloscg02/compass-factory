# Módulo Vertical: `verification-harness-and-evidence-loop` (`Spec 11`)

> **Spec de referencia**: [`specs/11-verification-harness-and-evidence-loop/spec.md`](../../../specs/11-verification-harness-and-evidence-loop/spec.md)  
> **Estado**: Implementado, verificado (`283 passed` totales) y auditado (`VERDICT: APPROVED`).

---

## 1. Capacidad Funcional
Capa transversal ligera y sin fricción de *Verification Engineering* integrada directamente sobre las etapas ya existentes (`check`/`verify`, `auditor`/`review`, `risk_gate`) de todos los workflows declarativos:

1. **Activación Real de `e2e_cmd` (Playwright / *Agent Eyes*)**:
   - Los 4 workflows nativos (`sdd.yaml`, `odd.yaml`, `compass-odd.yaml`, `odd-no-rdd.yaml`) incluyen `e2e_cmd` en sus etapas `check`/`verify`. Si un repo deja `e2e_cmd: N/A`, el sobrecoste es 0; si define Playwright u otro comando E2E en `docs/brain/architecture.md` o `factory.yaml`, se ejecuta automáticamente.
2. **Guardarraíl Anti-Gaming Determinista (`core/verification.py`, 0 tokens)**:
   - `GitWorktreeManager.inspect_diff_details` + `analyze_test_tampering` inspeccionan el diff real contra `base_ref` detectando borrado de tests preexistentes (`status="D"`), modificaciones destructivas en tests preexistentes (`deleted_lines > 0`), nuevos marcadores `skip`/`xfail` en líneas `+` de tests y cambios en configuraciones dedicadas de verificación (`pytest.ini`, `ruff.toml`, `vitest.config.*`, `playwright.config.*`, etc., dejando `pyproject.toml` gobernado por `RiskPolicyConfig.protected_paths`).
   - **Sin bloqueos rígidos que atasquen refactors**: cuando `tampering.flagged` es `True`, fuerza `RiskLevel.HIGH_RISK` en `RiskGate` (impidiendo `auto_merge_low_risk`), eleva `evaluate_rdd_review_plan` a `RddReviewTier.HIGH` (4 lentes `4R`) e inyecta alerta explícita al Auditor. Crear tests nuevos o solo añadir casos en TDD queda 100 % limpio.
3. **Grounding del Auditor + Regla *Skeptic* (0 llamadas LLM extra)**:
   - `format_auditor_verification_context` inyecta en el turno existente del Auditor/Revisor los checks deterministas realmente ejecutados (`PASS`/`FAIL`, `exit_code`, duración), el estado Anti-Gaming y la regla *Skeptic* para contrastar afirmaciones en docs/`handoff.md`/`tasks.md` contra el diff y la evidencia observada.
4. **Recibo de Evidencia (`VerificationEvidence`) y *Exception Reports***:
   - Modelo puro extensible (incluye `artifacts: tuple[EvidenceArtifact, ...]` listo para futuras capturas PNG/MP4 en Fase 4 PWA).
   - Persistido en SQLite (`tasks.verification_evidence_json` con migración idempotente vía `save_verification_evidence`) y emitido como objeto JSON estructurado en `events.jsonl` (`NotificationEvent.evidence`).
   - Superficies: sección `## Verification Evidence` en el cuerpo del PR de GitHub (`GhPrDelivery`), resumen compacto + **Exception Report** en Telegram (`TelegramNotifier`, `/status <id>`, `/logs <id>`) y bloque/tabla en CLI `factory status <id> [--json]`.

---

## 2. Corte Vertical (Dominio → Puertos → Adaptadores → CLI/Telegram)

1. **Dominio puro (`src/compass_factory/core/`)**:
   - [`models.py`](../../../src/compass_factory/core/models.py): `FileDiffDetail`, `TamperingReport`, `CheckEvidenceItem`, `EvidenceArtifact`, `VerificationEvidence`, `TaskRecord.verification_evidence_json`, `NotificationEvent.evidence`.
   - [`verification.py`](../../../src/compass_factory/core/verification.py): `is_test_path`, `is_check_config_path`, `analyze_test_tampering`, `build_verification_evidence`, serialización JSON y formateadores (`format_auditor_verification_context`, `format_pr_evidence_markdown`, `format_evidence_compact_summary`, `format_exception_report`).
   - [`risk_gate.py`](../../../src/compass_factory/core/risk_gate.py): `evaluate_risk` y `evaluate_rdd_review_plan` extendidos con `tampering: TamperingReport | None = None`.
   - [`orchestrator.py`](../../../src/compass_factory/core/orchestrator.py) y [`telegram_bot.py`](../../../src/compass_factory/core/telegram_bot.py): recolección/persistencia de evidencia, grounding *Skeptic*, `## Verification Evidence` en PRs, *Exception Reports* en `task_failed` y visibilidad en `/status` y `/logs`.
2. **Puertos (`src/compass_factory/ports/`)**:
   - [`worktree_manager.py`](../../../src/compass_factory/ports/worktree_manager.py): `inspect_diff_details`.
   - [`task_store.py`](../../../src/compass_factory/ports/task_store.py): `save_verification_evidence`.
3. **Adaptadores, Workflows y CLI (`src/compass_factory/`)**:
   - [`workflows/sdd.yaml`](../../../src/compass_factory/workflows/sdd.yaml), [`workflows/odd.yaml`](../../../src/compass_factory/workflows/odd.yaml), [`workflows/compass-odd.yaml`](../../../src/compass_factory/workflows/compass-odd.yaml), [`workflows/odd-no-rdd.yaml`](../../../src/compass_factory/workflows/odd-no-rdd.yaml).
   - [`git_worktree.py`](../../../src/compass_factory/adapters/git_worktree.py), [`sqlite_store.py`](../../../src/compass_factory/adapters/sqlite_store.py), [`notifiers.py`](../../../src/compass_factory/adapters/notifiers.py) y [`cli.py`](../../../src/compass_factory/cli.py).

---

## 3. Suite de Pruebas (`tests/`)
- `tests/test_verification_core.py` (11 casos: Anti-Gaming positivo/negativo sin falsos positivos como `sys.exit`/`pyproject.toml`, escalado `RiskGate`/RDD 4R, serialización y formateadores).
- `tests/test_verification_adapters.py` (3 casos: `e2e_cmd` en los 4 workflows con `N/A` y activo, `GitWorktreeManager.inspect_diff_details` en Git real, y migración SQLite pre-Spec-11 + `save_verification_evidence`).
- `tests/test_orchestrator_verification_evidence.py` (3 casos end-to-end: tampering -> Auditor grounding + `HIGH_RISK` + Draft PR + `events.jsonl` + Telegram + CLI `--json`; fallo con *Exception Report*; adición TDD limpia con auto-merge + PR evidence + reanudación tras `COOLDOWN`).
