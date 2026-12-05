# Tasks: Spec 11 (`11-verification-harness-and-evidence-loop`)

> Regla SDD: cada tarea `[x]` completada debe seguir el ciclo `RED -> GREEN -> REFACTOR` e incluir su bloque `Prueba Observada:` con salida real de consola.

---

- [x] **T1 — Modelos de Evidencia, Módulo Puro `core/verification.py` y Escalado en `RiskGate` / RDD (`CA-2`)**
  - Añadir `FileDiffDetail`, `TamperingReport`, `CheckEvidenceItem`, `EvidenceArtifact`, `VerificationEvidence`, `TaskRecord.verification_evidence_json` y `NotificationEvent.evidence` en `src/compass_factory/core/models.py`.
  - Implementar `src/compass_factory/core/verification.py` (cero I/O): detección Anti-Gaming (`is_test_path`, `is_check_config_path`, `analyze_test_tampering`), construcción/serialización JSON de `VerificationEvidence`, y formateadores (`format_auditor_verification_context`, `format_pr_evidence_markdown`, `format_evidence_compact_summary`, `format_exception_report`).
  - Extender `evaluate_risk` y `evaluate_rdd_review_plan` en `src/compass_factory/core/risk_gate.py` para forzar `HIGH_RISK` / `RddReviewTier.HIGH` (4R) ante `tampering.flagged=True`.
  - Crear suite TDD `tests/test_verification_core.py`.
  - Prueba Observada:
    ```text
    $ .venv/bin/pytest tests/test_verification_core.py -v && .venv/bin/ruff check src/compass_factory/core/models.py src/compass_factory/core/verification.py src/compass_factory/core/risk_gate.py tests/test_verification_core.py
    11 passed in 0.12s
    All checks passed!
    ```

- [x] **T2 — `e2e_cmd` en Workflows Nativos, `inspect_diff_details` en Git y Migración SQLite (`CA-1`, `CA-2`, `CA-4`)**
  - Añadir `e2e_cmd` a las etapas `check`/`verify` de `src/compass_factory/workflows/{sdd,odd,compass-odd,odd-no-rdd}.yaml` y actualizar las aserciones de comandos exactos en `tests/test_workflow_profiles.py` y `tests/test_rdd_risk_tiered_review.py`.
  - Añadir `inspect_diff_details` en `src/compass_factory/ports/worktree_manager.py` y `src/compass_factory/adapters/git_worktree.py`.
  - Añadir columna `verification_evidence_json` con migración idempotente y `save_verification_evidence` en `src/compass_factory/ports/task_store.py` y `src/compass_factory/adapters/sqlite_store.py`.
  - Crear suite TDD `tests/test_verification_adapters.py` verificando `e2e_cmd`, Git real en `tmp_path` y migración SQLite pre-Spec-11.
  - Prueba Observada:
    ```text
    $ .venv/bin/pytest tests/test_verification_adapters.py tests/test_workflow_profiles.py tests/test_rdd_risk_tiered_review.py -v && .venv/bin/ruff check src/compass_factory/ports/worktree_manager.py src/compass_factory/ports/task_store.py src/compass_factory/adapters/git_worktree.py src/compass_factory/adapters/sqlite_store.py tests/test_verification_adapters.py tests/test_workflow_profiles.py tests/test_rdd_risk_tiered_review.py
    16 passed in 2.55s
    All checks passed!
    ```

- [x] **T3 — Integración en `SddPipelineOrchestrator`, PR Evidence, `events.jsonl`, Telegram y CLI (`CA-3`, `CA-4`, `CA-5`)**
  - Conectar recolección/persistencia de `VerificationEvidence`, grounding del Auditor (`Verification & Evidence Context` + regla *Skeptic*), escalado `HIGH_RISK` por Anti-Gaming, cuerpo `## Verification Evidence` en PRs (Draft y final), y *Exception Reports* en `task_failed` / `task_awaiting_approval` dentro de `src/compass_factory/core/orchestrator.py`.
  - Asegurar serialización limpia de `NotificationEvent.evidence` en `src/compass_factory/adapters/notifiers.py` (`JsonlFileNotifier`) y resumen compacto en `TelegramNotifier` / `TelegramBotService` (`/status <id>`).
  - Exponer evidencia de verificación en `factory status <id>` y añadir `--json` a `factory status` en `src/compass_factory/cli.py` (manteniendo CLI *thin client*).
  - Crear suite TDD `tests/test_orchestrator_verification_evidence.py`.
  - Prueba Observada:
    ```text
    $ .venv/bin/pytest tests/test_orchestrator_verification_evidence.py -v && .venv/bin/ruff check src/compass_factory/core/orchestrator.py src/compass_factory/adapters/notifiers.py src/compass_factory/core/telegram_bot.py src/compass_factory/cli.py tests/test_orchestrator_verification_evidence.py
    3 passed in 0.82s
    All checks passed!
    ```

- [x] **T4 — Verificación Global y Barrera de Calidad (`pytest`, `ruff check`, `compass check`)**
  - Ejecutar la suite completa `pytest`, `ruff check src tests` y `compass check`, confirmando `0` errores y cero regresiones en las Specs 01–10.
  - Prueba Observada:
    ```text
    $ .venv/bin/pytest
    283 passed in 28.94s

    $ .venv/bin/ruff check src tests
    All checks passed!

    $ compass check
    === COMPASS_CHECK_PASSED ===
    Proyecto verificado correctamente en: /home/carlos/compass-factory
    - Archivos del Cerebro: 5/5 presentes
    - Presupuestos de contexto respetados (AGENTS.md y handoff.md)
    - Aislamiento O(1) de decisiones tecnicas respetado
    - Enlaces simbolicos: 5 activos, 0 rotos
    - Tareas con Prueba Observada auditadas: 33 completadas validas
    ```
