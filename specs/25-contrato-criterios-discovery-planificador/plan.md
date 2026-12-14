# Plan Técnico — Spec 25 (`25-contrato-criterios-discovery-planificador`)

> **Arquitectura**: Hexagonal pura (`core/` sin adaptadores concretos) · **Coste LLM extra**: `0` · **Auditoría**: `Model="pro"` (Neon), estrictamente read-only y contexto limpio.

---

## Seam 1 — Modelos de dominio y motor puro (`core/models.py`, `core/criteria.py`)
1. Añadir en `src/compass_factory/core/models.py`:
   - `VerificationVehicleKind(StrEnum)`: `EXISTING_TEST = "existing-test"`, `NEW_SEAM_TEST = "new-seam-test"`, `INVARIANT = "invariant"`, `VISUAL_CHECK = "visual-check"`, `MANUAL_ONLY = "manual-only"`.
   - `AcceptanceCriterion`: `id`, `criterion`, `vehicle_kind`, `vehicle_raw`, `invariant_id`, `target`, `essential`, `pending_coverage`, `source_stage`.
   - `CriteriaContract`: `criteria`, `pending_coverage`, `validation_issues`, `source_stage`; propiedades `has_content`, `has_essential_manual_only`, `auto_merge_veto_reason`.
   - Campo opcional `criteria: CriteriaContract | None = None` al final de `VerificationEvidence`.
2. Implementar `src/compass_factory/core/criteria.py`:
   - `CriteriaContractError(ValueError)` para validación estricta de vehículos.
   - `parse_verification_vehicle(raw, *, available_invariants=None)` que normaliza y valida el vocabulario cerrado de 5 tipos y el identificador `<id>` de `invariant:<id>` contra `available_invariants` cuando se suministra.
   - `parse_criteria_markdown(text, *, source_stage="", available_invariants=None, strict=False)` que extrae criterios desde bloques estructurados (`- Criterio (CA-x): ...` / subclaves / formato compacto pipe / listas con badges / tablas Markdown) y la sección `Registro de Cobertura Pendiente`, sintetizando cobertura pendiente para criterios `manual-only` y acumulando `validation_issues` si aparece un vehículo fuera del vocabulario o un `invariant:<id>` desconocido (sin alucinar cobertura automática).
   - `extract_criteria_from_worktree(worktree_path, changed_files, *, stage_id="", available_invariants=None)` que lee únicamente archivos `specs/**/spec.md` relevantes presentes en `changed_files` sin recorrido ciego de todo el repositorio.
   - `merge_criteria_contracts(base, incoming)` para refinar criterios Discovery -> Planificador (`spec`/`explore`) por `id` preservando trazabilidad sin perder criterios ni incidencias.
   - `format_discovery_invariants_context(scenarios)` y `format_criteria_prompt_context(contract, *, auditor=False, stage_role="planner")`.

---

## Seam 2 — `RiskGate` y `VerificationEvidence` (`core/risk_gate.py`, `core/verification.py`)
1. Ampliar `evaluate_risk(..., criteria: CriteriaContract | None = None)` en `src/compass_factory/core/risk_gate.py`:
   - Si `criteria` tiene `has_essential_manual_only`, añadir regla `"criteria:essential-manual-only"`.
   - Si `criteria` tiene `validation_issues`, añadir regla `"criteria:validation-issues"`.
   - Ante cualquiera de esas reglas en `criteria`, garantizar `auto_merge_allowed=False` y `requires_human_approval=True` incluso si `policy.auto_merge_low_risk=True`, **sin** cambiar `level` a `HIGH_RISK` salvo que concurran reglas de riesgo de fichero, diff o tampering.
   - Si únicamente hay criterios `manual-only` con `essential=False` (y cero `validation_issues`), no vetar `auto_merge`.
2. Ampliar `src/compass_factory/core/verification.py`:
   - Parámetro opcional `criteria: CriteriaContract | None = None` en `build_verification_evidence`.
   - Serialización bajo `"criteria"` en `verification_evidence_to_dict` solo cuando `evidence.criteria is not None` (0 cambios en recibos históricos cuando es `None`).
   - Deserialización tolerante en `deserialize_verification_evidence` (incluyendo manejo seguro de valores legados o incompletos).
   - Secciones informativas en `format_pr_evidence_markdown` y resumen acotado en `format_evidence_compact_summary` cuando `evidence.criteria` tiene contenido.

---

## Seam 3 — Integración en `DiscoveryService`, `SddPipelineOrchestrator` y `workflows/*.yaml`
1. `src/compass_factory/core/discovery.py`:
   - Añadir `available_invariants: str | None = None` a `build_discovery_prompt` enseñando los 5 vehículos cerrados, el formato de brief esperado y `Registro de Cobertura Pendiente`.
   - En `DiscoveryService.start_session` y `_execute_reply`, generar `format_discovery_invariants_context(config.acceptance.scenarios)` (0 LLM extra) e inyectarlo en `build_discovery_prompt`.
2. `src/compass_factory/core/orchestrator.py`:
   - Helper `_resolve_stage_criteria_role(stage)` -> `"planner"` (`is_decision_gate_stage`), `"auditor"` (`expects_audit_verdict`), `"builder"` (`not read_only and stage.id != "consolidate"`), `None` para `consolidate` u otros.
   - Parámetro `criteria_context: str | None = None` en `build_stage_prompt` tras `operational_context`.
   - Antes de ejecutar `spec`/`explore`, inyectar catálogo de invariantes registrados + contrato extraído de `task.context_brief` o `latest_evidence.criteria`.
   - Al completar con `StageOutcome.SUCCESS` una etapa `planner` (`spec`/`explore`), extraer criterios de `result.output` y de los `specs/**/spec.md` cambiados en el worktree (`inspect_diff`), fusionar con el contrato inicial de Discovery, persistir `VerificationEvidence.criteria` y registrar un `StepRunInput` con `runner="criteria_contract"` (excluido de `attempt_counts` en `_fail_task` y `_execute_stage_loop`, al igual que `"human_governance"` y `"operational_context"`).
   - En `builder` (`build`/`implement`) y Auditor limpio (`code_audit`/`review`), inyectar `format_criteria_prompt_context(contract, auditor=audit_mode)` sin incluir informes ni veredictos previos.
   - En `_run_command_stage` y `_run_gate_stage`: preservar `prior_evidence.criteria` en el recibo actualizado (y si todavía es `None`, intentar derivarlo de `task.context_brief`), y pasar `criteria` a `evaluate_risk`.
3. `src/compass_factory/workflows/{sdd,odd,compass-odd,odd-no-rdd}.yaml`:
   - Añadir un recordatorio conciso en `spec` (`sdd`) y `explore` (`odd`, `compass-odd`, `odd-no-rdd`) sobre emitir cada criterio observable con uno de los 5 vehículos cerrados y `Registro de Cobertura Pendiente` cuando proceda, preservando intactas las instrucciones de RDD/TDD/surfaces existentes.

---

## Riesgos y Mitigación
- **Desalineación con briefs o specs libres sin bloque estructurado**: `parse_criteria_markdown` devuelve un `CriteriaContract` vacío (`has_content=False`) cuando no existe sección o patrón de criterios reconocible, evitando falsos positivos en `RiskGate` sobre repositorios/tests antiguos.
- **Preservación de `VerificationEvidence.criteria` entre etapas**: igual que `operational_context`, cualquier reconstitución del recibo en `_run_command_stage` o `_run_gate_stage` arrastra `prior_evidence.criteria`.
- **Re-plan if**: aparecen conflictos en tests existentes de `test_workflow_profiles.py`, `test_rdd_risk_tiered_review.py` o `test_orchestrator_workflows.py` por formato de prompts/recibos.
