# Tasks — Spec 24: Contexto Operativo Bajo Demanda (`24-contexto-operativo-bajo-demanda`)

**Spec**: [spec.md](spec.md) · **Plan**: [plan.md](plan.md)  
**Ciclo obligatorio**: `RED -> GREEN -> REFACTOR` + **Prueba Observada** en consola por tarea.

---

- [x] **T1 — Modelos de dominio y motor puro de contexto operativo (`CA-1`, `CA-3`, `CA-4`)**
  - **Seam de Pruebas**: `tests/test_operational_context_core.py`
  - **Archivos Objetivo**: `src/compass_factory/core/models.py`, `src/compass_factory/core/operational_context.py`
  - **Pasos TDD**:
    1. **RED**: Escribir tests para `parse_operations_index`, `parse_operation_sheet`, selección por entorno/tema, rechazo negativo de tarea UI con términos `«estado del servicio»`/`health`, anti-traversal y bloqueo `PRIVATE_LOCAL.md`, `sanitize_operational_text`, vigencia/caducidad con reloj inyectado, `EXAMPLE_MISMATCH`, `MISSING`, `CONTRADICTORY`, aislamiento entre 2 proyectos × 2 entornos, recorte por `max_chars` con reporte de omisiones, y serialización/delta de trace de Discovery.
    2. **GREEN / REFACTOR**: Añadir modelos en `core/models.py` e implementar `core/operational_context.py` sin llamadas LLM ni I/O fuera de `docs/brain/operations/`.
  - **Prueba Observada**: `.venv/bin/pytest tests/test_operational_context_core.py -v && .venv/bin/ruff check src/compass_factory/core/models.py src/compass_factory/core/operational_context.py tests/test_operational_context_core.py` -> `10 passed in 0.10s`, `All checks passed!`.

- [x] **T2 — Puerto `OperationalProbePort`, `SubprocessOperationalProbe` y barrera `CascadeConfigLoader` (`CA-2`, `CA-4`)**
  - **Seam de Pruebas**: `tests/test_operational_probe_and_config.py`
  - **Archivos Objetivo**: `src/compass_factory/ports/operational_context.py`, `src/compass_factory/adapters/operational_probe.py`, `src/compass_factory/adapters/config_loader.py`
  - **Pasos TDD**:
    1. **RED**: Escribir tests verificando entorno saneado sin `SECRET_ENV_DENYLIST` ni credenciales, `cwd` neutro fuera del worktree, `HOME`/`TMPDIR` neutralizados, `max_timeout_sec <= 10` en Discovery, recorte/redacción de salida y degradación ante fallos/timeout; más validación de `CascadeConfigLoader` (aceptando `projects`/`facts`/`probes` en capa global y rechazando con `ConfigLoadError` cualquier fuente/sonda/clave privilegiada en `repo/factory.yaml`, wrappers de shell `sh -c`/`bash -c`, y retrocompatibilidad sin `operational_context`).
    2. **GREEN / REFACTOR**: Implementar `OperationalProbePort`, `SubprocessOperationalProbe` y `_parse_operational_context` en `config_loader.py`.
  - **Prueba Observada**: `.venv/bin/pytest tests/test_operational_probe_and_config.py tests/test_config_loader.py -v && .venv/bin/ruff check src/compass_factory/ports/operational_context.py src/compass_factory/adapters/operational_probe.py src/compass_factory/adapters/config_loader.py tests/test_operational_probe_and_config.py` -> `11 passed in 1.15s`, `All checks passed!`.

- [x] **T3 — Integración en `VerificationEvidence`, `DiscoveryService`, `SddPipelineOrchestrator` y `cli.py` (`CA-5`)**
  - **Seam de Pruebas**: `tests/test_operational_context_integration.py`
  - **Archivos Objetivo**: `src/compass_factory/core/verification.py`, `src/compass_factory/core/discovery.py`, `src/compass_factory/core/orchestrator.py`, `src/compass_factory/cli.py`
  - **Pasos TDD**:
    1. **RED**: Escribir tests de integración para Discovery (inyección selectiva, timeout `<= 10 s`, negativo UI, trace en `context_brief`), SDD (`spec`/`build`/`code_audit`, `default-PROCEED`, Auditor limpio sin informes previos, `consolidate` limpio, preservación de `operational_context` tras `check` y `risk_gate`, `attempt_counts` sin alteración), ODD (`explore`/`implement`/`verify`/`review`/`risk_gate` preservando `handoff_output`), `PRIVATE_LOCAL.md` nunca leído, y retrocompatibilidad con repos sin fichas y recibos históricos.
    2. **GREEN / REFACTOR**: Integrar serialización en `verification.py`, resolución/trace en `discovery.py`, resolución por rol/etapa en `orchestrator.py` y cableado `SubprocessOperationalProbe` en `cli.py`.
  - **Prueba Observada**: `.venv/bin/pytest tests/test_operational_context_integration.py tests/test_discovery_service.py tests/test_orchestrator_context_and_pause.py tests/test_orchestrator_workflows.py tests/test_verification_core.py -v && .venv/bin/ruff check src tests` -> `28 passed in 2.12s`, `All checks passed!`.

- [x] **T4 — Verificación global y puerta de calidad (`CA-6`)**
  - **Seam de Pruebas**: Suite completa `pytest`, `ruff check src tests`, `compass check`
  - **Pasos**: Ejecutar todas las suites existentes y nuevas sin regresiones ni hardcoding personal.
  - **Prueba Observada**: `.venv/bin/pytest -q --tb=short && .venv/bin/ruff check src tests && /home/carlos/compass-harness/.venv/bin/compass check --path /home/carlos/compass-factory` -> `583 passed in 48.45s`, `All checks passed!`, `=== COMPASS_CHECK_PASSED ===`.
