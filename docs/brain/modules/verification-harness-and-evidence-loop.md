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

## Pruebas ausentes ([spec 65](../../../specs/65-auditoria-y-vacio/spec.md))

`check_outcome` distingue `pending` (aún no se ha verificado, por ejemplo al guardar criterios en explore), `absent` (la verificación terminó sin nada que ejecutar), `failed` y `passed`. `all_checks_passed` solo es cierto con comprobaciones ejecutadas y superadas. Un recibo antiguo que lo afirme con cero comprobaciones se lee como falso.

`evidence_gap` añade `evidence:pending|absent|failed|stale` a las reglas de `risk_gate`. Como los demás vetos de bajo riesgo, quita la fusión automática y deja la PR abierta, sin pausar la tarea. Se repite antes de entregar, también al reintentar solo la entrega.

**Lo que otros fusionan.** Traer la rama principal cambia el contenido comprobado. La fusión automática solo sigue adelante si una auditoría habilitada vio el mismo candidato que se comprobó y todavía lo cubre, y la puerta no había marcado ya el recibo como caducado. Consolidar solo documentación mueve `candidate_digest`, así que `checked_digest` conserva lo que se comprobó. Si la entrega falla después de sincronizar, `stale_by_sync` permite que el reintento distinga esa caducidad de cualquier otra. La combinación con lo ajeno no se prueba aquí. Queda para 3.7. En un repositorio sin comandos la aceptación en modo `enforce` permite entregar, no fusionar sin intervención.

## 4. Auditoría de tests y Base-Red

La [Spec 27](../../../odd/tasks/task-d2625d329a.md) amplía la verificación en SDD y ODD. En las etapas con `expects_audit_verdict`, el Auditor limpio recibe el [contrato de criterios](criteria-contract.md), el diff de tests y la señal Base-Red disponible. Debe comprobar que las aserciones observan el comportamiento solicitado en interfaces públicas. El orquestador limita la captura a 32 KiB y el fragmento de diff del prompt a 8 000 caracteres. Reutiliza la llamada al Auditor y deja `consolidate` fuera de esta inyección.

### Ejecución en modo shadow

Cuando una etapa con `test_cmd` supera sus comprobaciones, [el orquestador](../../../src/compass_factory/core/orchestrator.py) selecciona los tests cambiados que siguen presentes. [GitWorktreeManager](../../../src/compass_factory/adapters/git_worktree.py) crea un worktree temporal en `base_ref` con HEAD separado, copia solo esos archivos del candidato y gestiona la limpieza al terminar. Se reutiliza el verificador local o Docker. Para pytest se añaden las rutas Python salvo `conftest.py` y `__init__.py`. Los demás comandos se conservan tal cual.

[La clasificación](../../../src/compass_factory/core/base_red.py) combina el resultado en la base con el éxito de las comprobaciones ordinarias del candidato. La señal es informativa y no modifica `all_checks_passed` ni bloquea la entrega.

| Estado | Interpretación |
| --- | --- |
| `fail_then_pass` | La ejecución en la base falló con código 1 sin indicios reconocidos de problemas de entorno. |
| `pass_then_pass` | Las pruebas también pasaron en la base. Puede tratarse de una refactorización o de cobertura adicional. |
| `inconclusive` | Un problema de preparación, dependencias, colección, tiempo de ejecución u otro resultado ambiguo impide concluir. |
| `skipped` | Falta un comando utilizable o no hay archivos aptos para el comando configurado. |

Sin tests cambiados elegibles o si fallan las comprobaciones ordinarias, el orquestador omite el recibo. `VerificationEvidence.base_red` es opcional en el JSON existente de SQLite y en la API. Los recibos históricos siguen siendo válidos. La PR y la pestaña **Evidencias** de [kband](../../../web/src/features/evidence/BaseRedReceipt.tsx) muestran Base-Red en una sección independiente cuando existe.

Las pruebas de referencia son `test_base_red_audit.py`, `test_criteria_integration.py`, `test_verification_core.py` y `test_web_api.py`, junto con Vitest para `BaseRedReceipt` y `EvidenceTab` y la captura móvil `base-red-movil` en `smoke-real.spec.ts`.

## 5. Contexto de verificación en `consolidate`

Ampliado en [`task-3267b81ade`](../../../odd/tasks/task-3267b81ade.md) para mantener alineado el cierre documental sin añadir llamadas LLM ni exponer el bloque *Skeptic* ni `test_diff` propios del Auditor:

- `format_consolidate_verification_context` (`core/verification.py`) genera un bloque compacto con el resumen y resultado real de los checks ejecutados en `verify`/`check` más la regla de cierre de `docs/brain/handoff.md` (`<= 30` líneas, redactado como entregado sin afirmaciones pre-merge obsoletas ni contradicciones con checks en verde).
- `_resolve_consolidate_backlog_link_for_task` (`core/orchestrator.py`) resuelve el `source_key` vinculado a la tarea (desde `backlog_items` o sesiones Discovery `CONFIRMED` por `created_task_id`) y lo añade a las instrucciones de `consolidate` en `compass-odd.yaml` y `sdd.yaml` para marcar el ítem `[DONE]` en `docs/brain/backlog.md` preservando su comentario `<!-- key: ... -->`.
- La edición exclusiva de Markdown bajo `docs/brain/` (salvo `architecture.md` y `decisions/`) u `odd/` preserva `evidence_stale=false` y las capturas vigentes (`is_docs_only_consolidation_paths`). Cobertura en `tests/test_consolidate_and_discovery_context.py`.
