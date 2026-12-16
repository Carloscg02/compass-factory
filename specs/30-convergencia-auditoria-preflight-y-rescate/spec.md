# Spec 30 — Convergencia de Auditoría, Preflight `Spec ↔ Checks`, Fail-Fast, Base-Red y Rescate Humano

> Cierra los cinco fallos sistémicos detectados tras el análisis de los incidentes en producción (`task-3267b81ade` y `task-3e9ce8ec56`) con **0 llamadas LLM adicionales**, **100 % retrocompatibilidad con `factory.db`** y preservación estricta de la arquitectura hexagonal y `Zero Personal Hardcoding`.

---

## Alcance y fronteras

1. **Convergencia de re-auditoría (`attempt >= 2`), Circuit Breaker de tokens, enmiendas humanas y autoridad de evidencia verificada**:
   - En re-auditorías (`attempt >= 2`), inyectar al Auditor la política acotada de convergencia basada en el conteo de rondas previas preservando estrictamente el aislamiento limpio (sin filtrar prosa previa del Auditor) para verificar criterios y regresiones reales sin reabrir alcance ni inventar edge cases teóricos infinitos.
   - Si una tarea reintentada incluye `retry_state.note`, exponerlo explícitamente al Auditor como `Operator Retry Amendment`.
   - Indicar al Auditor cuando existen comprobaciones `[PASS]` vigentes que ya fueron ejecutadas determinísticamente por el verificador (`Verified Checks Authority`).
   - Incorporar `BudgetConfig(max_task_tokens: int = 0)` en cascada (`0` sin límite): al alcanzar el umbral antes de una etapa de agente, pausar en `AWAITING_APPROVAL` (`runner="budget_breaker"`) para conceder más presupuesto al aprobar en el mismo stage sin caer en bucles ni `FAILED`.
2. **Preflight `Spec ↔ Comandos verificables`**:
   - Contrastar en 0 ms al cerrar `spec`/`explore` que los comandos exigidos en criterios esenciales automatizados existen en `VerificationCommands` + `stage.commands`, registrando cualquier hueco en `validation_issues` para bloquear `auto_merge` y avisar antes de construir.
3. **Fail-fast antes de `e2e_cmd`, resumen limpio del Builder y filtro `Base-Red`**:
   - Omitir `e2e_cmd` cuando ya haya fallado `test_cmd`, `lint_cmd` o `extra_checks` en la misma etapa.
   - Limpiar preámbulos transitorios (`Running ...`, `Waiting for ...`, `Esperando a que finalice ...`) antes de `[capture:...]` o del resumen final en `_sanitize_change_summary`.
   - Restringir `build_base_red_test_command` para `pytest` a ficheros reales de test Python (`test_*.py` / `*_test.py`), excluyendo `fixtures/`, `conftest.py` y helpers.
4. **Rescate humano de primera clase (`factory resolve`, API REST y PWA `kband`)**:
   - Permitir transición auditable `FAILED -> COMPLETED` vía `SddPipelineOrchestrator.resolve_task_manually`, validando el commit con `WorktreeManagerPort.resolve_commit_ref`, registrando `step_run` `human_governance`/`resolved_manually`, podando el worktree huérfano si procede y sincronizando `backlog_items` a `DONE`.
   - Exponerlo en CLI (`factory resolve <task_id> --commit <sha>`), API (`POST /api/tasks/{id}/resolve`) y `kband` (`TaskRecoverySection` + `ResolveTaskSheet`, cumpliendo `docs/brain/design.md`).

---

## Criterios observables (`CA-1`..`CA-5`)

### CA-1 · Re-auditoría convergente, autoridad de evidencia, enmienda humana y Circuit Breaker
- **Criterio**: Con 0 llamadas LLM extra, las rondas `attempt >= 2` del Auditor reciben la política acotada de convergencia preservando el aislamiento limpio (sin filtrar prosa previa del Auditor); `format_auditor_verification_context` declara autoridad determinista cuando hay `[PASS]` vigentes; `retry.note` llega al Auditor como `Operator Retry Amendment`; y `BudgetConfig.max_task_tokens` pausa limpiamente en `AWAITING_APPROVAL` al superar el presupuesto y reanuda en el mismo stage tras `approve_task`.
- **Vehículo**: `new-seam-test` (`tests/test_convergence_and_preflight.py`)
- **Esencial**: `sí`

### CA-2 · Preflight determinista `Spec ↔ Comandos` y resumen limpio del Builder
- **Criterio**: `audit_criteria_command_coverage` detecta comandos declarados en criterios esenciales ausentes en `VerificationCommands` y evita falsos positivos sobre prosa o `manual-only`; `_sanitize_change_summary` descarta líneas transitorias iniciales cuando sigue resumen útil y mantiene `change_summary_missing=True` si queda vacío.
- **Vehículo**: `new-seam-test` (`tests/test_convergence_and_preflight.py`)
- **Esencial**: `sí`

### CA-3 · Fail-fast antes de `e2e_cmd` y selección estricta de tests en `Base-Red`
- **Criterio**: `SubprocessChecker` y `DockerChecker` omiten `e2e_cmd` si alguna comprobación previa falló y lo ejecutan cuando todas pasan; `build_base_red_test_command` excluye `fixtures/`, `conftest.py` y utilidades auxiliares en comandos `pytest`.
- **Vehículo**: `new-seam-test` (`tests/test_subprocess_checker.py`, `tests/test_docker_verify_wiring.py`, `tests/test_base_red_audit.py`)
- **Esencial**: `sí`

### CA-4 · Rescate humano en dominio, CLI, REST y PWA `kband`
- **Criterio**: `FAILED -> COMPLETED` valida un commit real del repo, registra auditoría humana, poda worktree/rama si se solicita, sincroniza el backlog a `DONE` en `factory resolve` y `POST /api/tasks/{id}/resolve`, y la PWA `kband` completa el flujo desde `TaskRecoverySection` → `ResolveTaskSheet` respetando `docs/brain/design.md` (único CTA `primary` en vista y `0` violaciones de `check:tokens`).
- **Vehículo**: `new-seam-test` (`tests/test_fsm.py`, `tests/test_manual_resolve.py`, `web/tests/unit/TaskRetry.test.tsx`, `npm --prefix web run check:tokens`)
- **Esencial**: `sí`

### CA-5 · Integridad global del sistema
- **Criterio**: Finalizan con código `0` `.venv/bin/pytest -q --tb=short`, `.venv/bin/ruff check src tests`, `npm --prefix web run check:tokens`, `typecheck`, `lint`, `npm --prefix web run test`, `npm --prefix web run test:e2e -- --workers=4` y `compass check`.
- **Vehículo**: `existing-test` (`pytest`, `ruff`, suites web y `compass check`)
- **Esencial**: `sí`
