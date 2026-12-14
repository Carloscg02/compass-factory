# Tasks — Spec 25: Contrato de Criterios en Discovery y Planificador (`25-contrato-criterios-discovery-planificador`)

**Spec**: [spec.md](spec.md) · **Plan**: [plan.md](plan.md)  
**Ciclo obligatorio**: `RED -> GREEN -> REFACTOR` + **Prueba Observada** en consola por tarea.

---

- [x] **T1 — Modelos de dominio y motor puro de criterios (`CA-1`, `CA-2`)**
  - **Seam de Pruebas**: `tests/test_criteria_core.py`
  - **Archivos Objetivo**: `src/compass_factory/core/models.py`, `src/compass_factory/core/criteria.py`
  - **Pasos TDD**:
    1. **RED**: Escribir tests unitarios cubriendo los 5 vehículos cerrados (`existing-test`, `new-seam-test`, `invariant:<id>`, `visual-check`, `manual-only`), rechazo de vehículos inventados o `invariant:<id>` desconocido/malformado, parser de `---DISCOVERY_BRIEF---`, markdown estructurado (`### CA-x:` y `- **CA-x · ...**`), tablas Markdown, `Registro de Cobertura Pendiente` explícito/cualificado y sintetizado para `manual-only`, deduplicación por `id` y aislamiento de `Latest Structured Brief:` frente a conversaciones previas (`extract_criteria_from_context_brief`), tolerancia a briefs legados, `merge_criteria_contracts` Discovery -> Planificador, `extract_criteria_from_worktree`, y formateadores `format_discovery_invariants_context` / `format_criteria_prompt_context`.
    2. **GREEN / REFACTOR**: Añadir `VerificationVehicleKind`, `AcceptanceCriterion`, `CriteriaContract` y `VerificationEvidence.criteria` en `core/models.py`; implementar `core/criteria.py` limpio, tipado y sin dependencias de infraestructura.
  - **Prueba Observada**: `.venv/bin/pytest tests/test_criteria_core.py -v && .venv/bin/ruff check src tests` -> `13 passed in 0.19s`, `All checks passed!`.

- [x] **T2 — Veto `auto_merge` en `RiskGate` y serialización `VerificationEvidence` (`CA-5`)**
  - **Seam de Pruebas**: `tests/test_criteria_risk_and_verification.py`
  - **Archivos Objetivo**: `src/compass_factory/core/risk_gate.py`, `src/compass_factory/core/verification.py`
  - **Pasos TDD**:
    1. **RED**: Escribir tests verificando que `evaluate_risk` con `auto_merge_low_risk=True` veta `auto_merge` (`auto_merge_allowed=False`, `requires_human_approval=True`, reglas `"criteria:essential-manual-only"` / `"criteria:validation-issues"`) sin degradar falsamente a `HIGH_RISK`, permite `auto_merge` cuando el único `manual-only` tiene `essential=False`, y que `verification_evidence_to_dict` / `deserialize_verification_evidence` (incluyendo valores JSON `null` y payloads malformados) / `format_pr_evidence_markdown` / `format_evidence_compact_summary` mantienen 100 % retrocompatibilidad con recibos sin `criteria`.
    2. **GREEN / REFACTOR**: Actualizar `core/risk_gate.py` y `core/verification.py`.
  - **Prueba Observada**: `.venv/bin/pytest tests/test_criteria_risk_and_verification.py tests/test_risk_gate_and_snapshots.py tests/test_verification_core.py -v && .venv/bin/ruff check src tests` -> `23 passed in 0.25s`, `All checks passed!`.

- [x] **T3 — Integración en `DiscoveryService`, `SddPipelineOrchestrator` y `workflows/*.yaml` (`CA-3`, `CA-4`)**
  - **Seam de Pruebas**: `tests/test_criteria_integration.py`
  - **Archivos Objetivo**: `src/compass_factory/core/discovery.py`, `src/compass_factory/core/orchestrator.py`, `src/compass_factory/workflows/sdd.yaml`, `src/compass_factory/workflows/odd.yaml`, `src/compass_factory/workflows/compass-odd.yaml`, `src/compass_factory/workflows/odd-no-rdd.yaml`
  - **Pasos TDD**:
    1. **RED**: Escribir tests de integración verificando inyección de `available_invariants` y plantilla de criterios en `DiscoveryService` (con 0 LLM extra), refinamiento multi-turno sin fugas del turno 1, extracción/fusión en `spec` (`sdd`) y `explore` (`odd`/`compass-odd`/`odd-no-rdd`) desde stdout y `spec.md` en worktree, propagación a `build`/`implement` y Auditor limpio incluso tras `REQUEST_CHANGES` sin revisiones previas ni contaminación de `consolidate`, `runner="criteria_contract"` excluido de `attempt_counts`, preservación/fallback de `evidence.criteria` tras `command` y `risk_gate`, bloqueo real de `auto_merge=False` ante `manual-only` esencial o `validation_issues`, y chequeo de `workflows/*.yaml`.
    2. **GREEN / REFACTOR**: Integrar en `core/discovery.py`, `core/orchestrator.py` y `workflows/*.yaml`.
  - **Prueba Observada**: `.venv/bin/pytest tests/test_criteria_integration.py tests/test_discovery_service.py tests/test_workflow_profiles.py tests/test_rdd_risk_tiered_review.py tests/test_orchestrator_workflows.py tests/test_pr_delivery_and_config.py -v && .venv/bin/ruff check src tests` -> `50 passed in 4.14s`, `All checks passed!`.

- [x] **T4 — Verificación global y puerta de calidad (`CA-6`)**
  - **Seam de Pruebas**: Suite completa `pytest`, `ruff check src tests`, `compass check`
  - **Pasos**: Ejecutar todas las suites nuevas y existentes comprobando 0 regresiones, arquitectura hexagonal limpia y cero hardcoding personal.
  - **Prueba Observada**: `.venv/bin/pytest -q --tb=short && .venv/bin/ruff check src tests && /home/carlos/compass-harness/.venv/bin/compass check --path /home/carlos/compass-factory` -> `608 passed, 1 warning in 58.72s`, `All checks passed!`, `=== COMPASS_CHECK_PASSED ===` (`127 completadas validas`).
