# Spec 11: Verification Harness Ligero y Recibo de Evidencia (`11-verification-harness-and-evidence-loop`)

**Estado**: Implementado y Auditado (APPROVED)  
**Fase**: Fase 3 — Endurecimiento, Verificación Determinista y Trazabilidad por Evidencia (cuarto bloque de la Fase 3, reenfocado tras exploración de *Verification Engineering*).  
**Base de Diseño**: `docs/PRODUCT_INTENT.md` (Sección 2.1 y Decisiones 9–10), `docs/brain/architecture.md` (Reglas 1–7) y `docs/brain/decisions/0002-factory-architecture-and-pipeline.md`.

---

## 1. Problema y Alcance Funcional

En flujos agénticos autónomos, que un agente declare *"he terminado"* o que los tests pasen tras editar el árbol de trabajo no demuestra por sí solo que el cambio sea íntegro ni da visibilidad rápida al operador remoto. Además, hoy `compass-factory` tiene un hueco concreto respecto a `compass-harness`: aunque `CascadeConfigLoader` lee `e2e_cmd` desde `docs/brain/architecture.md` y `SubprocessChecker` sabe omitirlo si vale `N/A`, ninguno de los 4 workflows empaquetados (`sdd`, `odd`, `compass-odd`, `odd-no-rdd`) incluye `e2e_cmd` en su etapa `check`/`verify`.

Esta Spec 11 ("Slim / Pragmática") introduce una **capa transversal de Verification Engineering robusta y sin fricción** integrada sobre las etapas ya existentes (`check`/`verify`, `auditor`/`review`, `risk_gate`), sin duplicar workflows ni introducir bloqueos rígidos que atasquen refactors legítimos:

1. **Activación real de `e2e_cmd` (Playwright / *Agent Eyes*) en todos los workflows nativos**:
   - Incluir `e2e_cmd` en las etapas de verificación (`check`/`verify`) de `sdd.yaml`, `odd.yaml`, `compass-odd.yaml` y `odd-no-rdd.yaml`. Cuando `e2e_cmd` es `N/A`, el coste es 0; cuando un repositorio define Playwright u otro comando E2E en `docs/brain/architecture.md` o `factory.yaml`, se ejecuta automáticamente.
2. **Guardarraíl Anti-Gaming Determinista sobre `git diff` (0 tokens, sin bloqueos rígidos)**:
   - Inspeccionar de forma determinista el diff del worktree contra `base_ref` (`inspect_diff_details`) y detectar señales de manipulación de tests/checks (`analyze_test_tampering`):
     - Eliminación de archivos de test preexistentes (`status == "D"`).
     - Modificación destructiva de archivos de test preexistentes (`deleted_lines > 0` en ficheros ya existentes; crear tests nuevos o solo añadir casos sigue siendo 100 % limpio en TDD).
     - Incorporación de nuevos marcadores de skip/xfail (`@pytest.mark.skip`, `@pytest.mark.skipif`, `@pytest.mark.xfail`, `pytest.skip(`, `pytest.xfail(`, `unittest.skip`, `test.skip(`, `it.skip(`, `describe.skip(`, `xit(`, `xtest(`) en líneas `+` de archivos de test.
     - Edición o borrado de archivos dedicados de configuración de verificación (`pytest.ini`, `ruff.toml`, `.ruff.toml`, `mypy.ini`, `.flake8`, `vitest.config.*`, `jest.config.*`, `playwright.config.*`, `e2e.config.*`), manteniendo `pyproject.toml` gobernado por `RiskPolicyConfig.protected_paths`.
   - **Comportamiento graduado sin fricción**: si `tampering.flagged` es `True`, **no** atasca al Builder en bucles de bloqueo duro; en su lugar, inyecta una alerta explícita al Auditor y fuerza `HIGH_RISK` en `RiskGate` (y nivel `HIGH` / 4R en `evaluate_rdd_review_plan`), impidiendo cualquier `auto_merge_low_risk` silencioso y exigiendo revisión humana.
3. **Grounding del Auditor + Regla *Skeptic* (0 llamadas LLM extra)**:
   - Inyectar en el prompt del turno existente del Auditor/Revisor un bloque estructurado `Verification & Evidence Context` con los comandos deterministas realmente ejecutados (estado PASS/FAIL, código de salida, duración), las alertas de Anti-Gaming (si existen) y la regla *Skeptic* (contrastar que las afirmaciones en docs/`handoff.md`/`tasks.md` y el resumen del Builder coinciden con el diff real y la evidencia observada).
4. **Recibo de Evidencia (`VerificationEvidence`) + *Exception Reports***:
   - Modelo puro extensible `VerificationEvidence` (con campo `artifacts: tuple[EvidenceArtifact, ...]` preparado para adjuntar futuras capturas PNG/vídeos MP4 en Fase 4 PWA sin modificar `core/`).
   - Persistencia en SQLite (`tasks.verification_evidence_json` con migración idempotente) y emisión estructurada en `NotificationEvent` (`events.jsonl` listo para PWA).
   - Superficies de lectura y gobernanza:
     - **GitHub PR (`GhPrDelivery`)**: sección `## Verification Evidence` en el cuerpo del PR (Draft y Ready/Auto-Merge).
     - **Telegram (`TelegramNotifier` / `TelegramBotService`)**: resumen compacto de evidencia en aprobaciones/completados, **Exception Report** estructurado al fallar una tarea (`task_failed`) y línea de evidencia en `/status <id>`.
     - **CLI *thin client* (`cli.py`)**: bloque de evidencia en `factory status <id>` y soporte `--json` en `factory status`.

---

## 2. Fuera de Alcance (Non-Goals)

Queda explícitamente fuera de esta Spec 11:

- Envío multimedia en Telegram (`send_photo`/`send_video`) y captura/renderizado visual de PNG/MP4 desde Playwright o `e2e.com` (se mantiene en `docs/PRODUCT_INTENT.md` como capacidad planificada para la **Fase 4 — Compass Control Center PWA**).
- *Holdout Scenarios* externos fuera del repositorio (documentados en `docs/brain/deferred.md` como idea pospuesta solo bajo demanda).
- Comandos extra configurables (`extra_checks`, `high_risk_checks`), modos `tampering_policy` múltiples o flags de escape hatch (`--allow-check-edits`).
- Adaptadores extra de runner (`ClaudeCliRunner`, `CodexCliRunner`) y triggers desde GitHub Issues (corresponden a **Spec 12**).

---

## 3. Criterios de Aceptación (`CA-1` a `CA-5`)

### `CA-1` — Activación de `e2e_cmd` en Todos los Workflows Nativos
- **Dado** los 4 perfiles declarativos empaquetados (`sdd.yaml`, `odd.yaml`, `compass-odd.yaml`, `odd-no-rdd.yaml`):
  - `sdd.yaml` (`check`) incluye `("test_cmd", "lint_cmd", "e2e_cmd", "compass check")`.
  - `odd.yaml` (`verify`) y `odd-no-rdd.yaml` (`verify`) incluyen `("test_cmd", "lint_cmd", "e2e_cmd")`.
  - `compass-odd.yaml` (`verify`) incluye `("test_cmd", "lint_cmd", "e2e_cmd", "compass check")`.
- **Cuando** un repositorio configura `e2e_cmd` distinto de `"N/A"`, **entonces** la etapa de verificación lo ejecuta y registra su resultado; cuando vale `"N/A"`, se omite limpiamente sin fallo ni sobrecoste.

### `CA-2` — Detector Determinista Anti-Gaming (`core/verification.py`) e Integración en `RiskGate` / RDD
- **Dado** `analyze_test_tampering(diff_details)` sobre `FileDiffDetail` extraído de un worktree Git real (`inspect_diff_details`):
  - Crear un nuevo archivo de test (`status="A"`, sin skips) o solo añadir líneas nuevas (`deleted_lines=0`, sin skips) a un test preexistente devuelve `flagged=False`.
  - Borrar un test preexistente (`status="D"`), modificar eliminando líneas en un test preexistente (`deleted_lines > 0`), introducir marcadores nuevos de skip/xfail en líneas `+` de tests, o modificar/borrar un archivo dedicado de configuración de checks (`pytest.ini`, `ruff.toml`, `.ruff.toml`, `mypy.ini`, `.flake8`, `vitest.config.*`, `jest.config.*`, `playwright.config.*`, `e2e.config.*`) devuelve `flagged=True` con `reasons` detalladas.
- **Dado** un `TamperingReport(flagged=True)`:
  - `evaluate_risk(..., tampering=report)` clasifica siempre como `RiskLevel.HIGH_RISK`, fija `requires_human_approval=True`, `auto_merge_allowed=False` y registra reglas `test_tampering:...` en `triggered_rules` (incluso si el diff es pequeño y está fuera de `protected_paths`).
  - `evaluate_rdd_review_plan(..., tampering=report)` eleva siempre a `RddReviewTier.HIGH` con las 4 lentes `4R` y `skip_reviewer=False`.

### `CA-3` — Grounding del Auditor y Regla *Skeptic* (0 Llamadas LLM Extra)
- **Dado** una ejecución del orquestador donde la etapa `command` (`check`/`verify`) produce `VerificationEvidence` y la etapa siguiente espera veredicto de auditoría (`code_audit` / `review`):
  - El prompt enviado al Auditor incluye el bloque `Verification & Evidence Context` con los comandos deterministas realmente ejecutados (`PASS`/`FAIL`, `exit_code`, duración), cualquier alerta de Anti-Gaming detectada en el diff actual y la regla *Skeptic* de contraste de afirmaciones contra código y evidencia observada.
  - Si la tarea se pausa y reanuda antes de auditar, el orquestador recupera `verification_evidence_json` desde SQLite sin perder el contexto.

### `CA-4` — Persistencia de `VerificationEvidence`, Emisión en `events.jsonl` y Cuerpo de PR
- **Dado** una base de datos SQLite previa a Spec 11 sin columna `verification_evidence_json`, **cuando** `SqliteTaskStore.initialize()` se ejecuta, **entonces** añade la columna de forma idempotente y `save_verification_evidence(task_id, evidence_json)` persiste/recupera el JSON en `TaskRecord.verification_evidence_json`.
- **Cuando** una tarea llega a `risk_gate` (Draft PR en `HIGH_RISK` o PR/Auto-Merge en `COMPLETED`):
  - La evidencia final actualiza `risk_level`, `triggered_risk_rules` y `tampering` en SQLite.
  - El cuerpo del PR entregado a `PrDeliveryPort.deliver_pr(..., body=...)` contiene la sección estructurada `## Verification Evidence` con los checks ejecutados, estado de Anti-Gaming y nivel de riesgo.
  - `NotificationEvent` incluye la evidencia estructurada (`evidence`), serializada como objeto JSON anidado en `events.jsonl` por `JsonlFileNotifier`.

### `CA-5` — *Exception Reports* y Visibilidad en Telegram y CLI
- **Cuando** una tarea falla tras agotar reintentos (`task_failed`) o entra en `AWAITING_APPROVAL` en `risk_gate`:
  - El mensaje emitido en `NotificationEvent` (y renderizado por `TelegramNotifier`) incluye un resumen compacto de evidencia / **Exception Report** (etapa, causa, checks ejecutados y alertas Anti-Gaming si aplica).
- **Cuando** se inspecciona una tarea en `TelegramBotService` (`/status <task-id>`) o en CLI (`factory status <task-id>` y `factory status <task-id> --json`):
  - Se muestra el resumen de evidencia de verificación (`checks`, `tampering`, `risk_level`), y `--json` devuelve JSON válido incluyendo `verification_evidence` estructurado.

---

## 4. Seams Preliminares

1. **Dominio puro**: `src/compass_factory/core/verification.py` (`analyze_test_tampering`, `build_verification_evidence`, `serialize_verification_evidence`, `deserialize_verification_evidence`, `format_auditor_verification_context`, `format_pr_evidence_markdown`, `format_exception_report`), `core/models.py`, `core/risk_gate.py`.
2. **Puertos y Adaptadores Git/SQLite**: `WorktreeManagerPort.inspect_diff_details` + `GitWorktreeManager.inspect_diff_details`; `TaskStorePort.save_verification_evidence` + `SqliteTaskStore`.
3. **Workflows y Orquestador**: `src/compass_factory/workflows/*.yaml` + `SddPipelineOrchestrator` (`_run_command_stage`, `_run_agent_stage_with_decision`, `_run_gate_stage`, `_fail_task`, `_finalize_completed`).
4. **Superficies de Salida**: `JsonlFileNotifier`, `TelegramNotifier`, `TelegramBotService` (`/status`), `GhPrDelivery` (vía `body` en `deliver_pr`), y `cli.py` (`factory status [--json]`).
