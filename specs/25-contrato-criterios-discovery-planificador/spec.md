# Spec 25 — Contrato de Criterios Observables en Discovery y Planificador (`25-contrato-criterios-discovery-planificador`)

> **Estado**: Aprobada en alcance Bloque 2 (ítem `contrato-criterios-discovery-planificador`) · **Sin llamadas LLM adicionales** · **Retrocompatible al 100 % con `factory.db`**.

---

## 1. Problema y Contexto

Hoy Discovery y los planificadores de pipeline (`spec` en `sdd` y `explore` en `odd` / `compass-odd` / `odd-no-rdd`) redactan criterios en texto libre sin un vocabulario cerrado de verificación ni un inventario determinista de los invariantes externos configurados en `config.acceptance.scenarios`. Esto provoca tres lagunas reales:

1. **Criterios sin vehículo verificable**: Discovery o el planificador pueden asumir cobertura donde no existe escenario registrado o dejar huecos sin explicitar qué queda pendiente.
2. **Desconexión entre planificación, construcción, auditoría y entrega**: `build`/`implement`, el Auditor limpio (`code_audit`/`review`) y `RiskGate` no reciben un contrato estructurado de criterios ni saben cuándo un criterio esencial carece de prueba automática (`manual-only`).
3. **Riesgo de `auto_merge` sin respaldo automático**: si un criterio esencial queda únicamente bajo revisión manual (`manual-only`), la entrega no puede promocionar `auto_merge` en silencio.

La guía de `guides/debate-evals/ACUERDO-FINAL.md` y el contrato hermano de `compass-harness` (`specs/09-task-verification-and-criteria/spec.md`) fijan el vocabulario cerrado de 5 vehículos, el `Registro de Cobertura Pendiente`, **cero llamadas LLM extra** y la separación limpia respecto a `Spec 22` (invariantes externos).

---

## 2. Requisitos Funcionales y Alcance

### Vocabulario cerrado de vehículos (`VerificationVehicleKind`)
1. `existing-test`: comportamiento ya cubierto por tests nativos existentes del repositorio (unitarios, integración o E2E).
2. `new-seam-test`: el implementador (`build`/`implement`) creará o ampliará un test nativo del producto en costuras públicas.
3. `invariant:<id>`: invariante externo de `config.acceptance.scenarios` donde `<id>` coincide con un identificador registrado en el proyecto.
4. `visual-check`: comprobación de interfaz/DOM o captura móvil vinculada al build candidato (Spec 23 / Playwright / Agent Eyes).
5. `manual-only`: criterio sin prueba automática determinista posible o disponible en esta entrega; obliga a dejar constancia en `Registro de Cobertura Pendiente`.

### Qué SÍ incluye esta Spec
- Modelos inmutables en `core/models.py` (`VerificationVehicleKind`, `AcceptanceCriterion`, `CriteriaContract`) y campo opcional `VerificationEvidence.criteria`.
- Motor puro en `core/criteria.py` (sin llamadas LLM ni dependencias de red/DB) para validar vehículos cerrados, validar `invariant:<id>` frente a `config.acceptance.scenarios`, parsear criterios y `Registro de Cobertura Pendiente`, fusionar contrato Discovery -> Planificador y formatear contextos de prompt.
- Inyección en `DiscoveryService` (`start_session`, `_execute_reply`, `build_discovery_prompt`) pasando los invariantes registrados sin llamadas LLM extra.
- Inyección, extracción (desde salida de etapa y/o `specs/**/spec.md` modificado en worktree) y propagación determinista en `SddPipelineOrchestrator` (`spec` / `explore` -> `build` / `implement` y Auditor limpio `code_audit` / `review`, excluyendo `consolidate`), registrando `runner="criteria_contract"` sin alterar `attempt_counts` ni contaminar el contexto limpio del Auditor.
- Refuerzo de instrucciones en `workflows/{sdd,odd,compass-odd,odd-no-rdd}.yaml`.
- Integración en `RiskGate` (`core/risk_gate.py`) y `VerificationEvidence` (`core/verification.py`): `manual-only` en criterio esencial (o errores de validación del contrato) impide `auto_merge` (`auto_merge_allowed=False`, `requires_human_approval=True`) sin escalar artificialmente a `HIGH_RISK`.

### Qué NO incluye esta Spec (Fuera de alcance)
- ❌ Llamadas LLM adicionales, modelo juez permanente ni mutantes sintéticos por tarea.
- ❌ Ampliar `Spec 22` (`examples/factory-shadow` / nuevos escenarios de producto) ni añadir comprobación *Base-Red* / evaluación de diff de tests (corresponde a Spec 26).
- ❌ Migraciones destructivas de SQLite (`factory.db` almacena `VerificationEvidence` como JSON retrocompatible).
- ❌ Cambios visuales en la PWA `web/` (no se activa el UI Design Gate).

---

## 3. Criterios de Aceptación Observables

- **CA-1 · Vocabulario cerrado y validación pura de vehículos**
  - **Criterio**: `parse_verification_vehicle` acepta únicamente `existing-test`, `new-seam-test`, `invariant:<id>`, `visual-check` y `manual-only`; rechaza vehículos inventados, `invariant:` vacío o con sintaxis inválida, e `invariant:<id>` inexistente cuando se suministran los invariantes configurados del proyecto.
  - **Vehículo**: `new-seam-test` (`tests/test_criteria_core.py`)
  - **Esencial**: `sí`

- **CA-2 · Parser estructurado, `Registro de Cobertura Pendiente` y fusión Discovery → Planificador (0 LLM extra)**
  - **Criterio**: `parse_criteria_markdown` y `merge_criteria_contracts` extraen criterios observables, `esencial` (`sí`/`no`), `objetivo`, y `Registro de Cobertura Pendiente` desde formato lista/clave-valor (`---DISCOVERY_BRIEF---`, `spec.md`, `explore`) o tabla Markdown, sintetizando avisos de cobertura pendiente para criterios `manual-only` sin nota explícita y tolerando briefs legados sin sección de criterios.
  - **Vehículo**: `new-seam-test` (`tests/test_criteria_core.py`)
  - **Esencial**: `sí`

- **CA-3 · Inyección de invariantes y contrato de criterios en `DiscoveryService` (0 LLM extra)**
  - **Criterio**: `DiscoveryService.start_session` y `_execute_reply` invocan una única vez al runner read-only por turno inyectando el catálogo real de `config.acceptance.scenarios` (`invariant:<id>`) —o indicando explícitamente que no hay invariantes registrados— junto con la plantilla de criterios y el vocabulario cerrado en `build_discovery_prompt`.
  - **Vehículo**: `new-seam-test` (`tests/test_criteria_integration.py`, `tests/test_discovery_service.py`)
  - **Esencial**: `sí`

- **CA-4 · Flujo SDD/ODD completo en `SddPipelineOrchestrator` y plantillas `workflows/*.yaml`**
  - **Criterio**: `SddPipelineOrchestrator` inyecta invariantes y criterios heredados en `spec` (`sdd`) y `explore` (`odd`, `compass-odd`, `odd-no-rdd`), extrae el contrato resultante desde stdout y/o `spec.md` modificado, persiste `VerificationEvidence.criteria` + traza `runner="criteria_contract"` (excluida de `attempt_counts`), lo inyecta en `build`/`implement` y en el Auditor limpio (`code_audit`/`review`) sin revisiones previas ni inyección en `consolidate`, y preserva `evidence.criteria` tras etapas `command` y `risk_gate`.
  - **Vehículo**: `new-seam-test` (`tests/test_criteria_integration.py`, `tests/test_orchestrator_workflows.py`, `tests/test_rdd_risk_tiered_review.py`, `tests/test_workflow_profiles.py`)
  - **Esencial**: `sí`

- **CA-5 · Veto de `auto_merge` por `manual-only` esencial en `RiskGate` y retrocompatibilidad de `VerificationEvidence`**
  - **Criterio**: `evaluate_risk` con `policy.auto_merge_low_risk=True` pone `auto_merge_allowed=False`, `requires_human_approval=True` y añade `"criteria:essential-manual-only"` a `triggered_rules` cuando hay al menos un criterio esencial con vehículo `manual-only` (o `"criteria:validation-issues"` si el contrato tiene incidencias de validación), manteniendo `RiskLevel.LOW_RISK` si no hay disparadores de fichero/diff/tampering, y permitiendo `auto_merge_allowed=True` cuando el único criterio `manual-only` tiene `essential=False`. `verification_evidence_to_dict` y `deserialize_verification_evidence` preservan 100 % de compatibilidad con recibos históricos sin `criteria`.
  - **Vehículo**: `new-seam-test` (`tests/test_criteria_risk_and_verification.py`, `tests/test_risk_gate_and_snapshots.py`, `tests/test_verification_core.py`)
  - **Esencial**: `sí`

- **CA-6 · Integridad hexagonal, cero regresiones y `compass check`**
  - **Criterio**: Toda la suite `pytest`, `ruff check src tests` y `compass check --path /home/carlos/compass-factory` pasan sin errores, sin dependencias de adaptadores desde `core/` ni datos personales (`Zero Personal Hardcoding`).
  - **Vehículo**: `existing-test` (`pytest -q`, `ruff check src tests`, `compass check`)
  - **Esencial**: `sí`

### Registro de Cobertura Pendiente
- Ninguna en el alcance de Spec 25: todos los criterios CA-1..CA-6 quedan cubiertos por pruebas automatizadas deterministas en costuras públicas y chequeos estáticos.
