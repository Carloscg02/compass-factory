# Tasks — Spec 10: Perfiles de Workflow Enchufables y Modelos Remotos (`10-pluggable-workflows-and-remote-models`)

**Estado**: Implementado y Auditado (APPROVED)  
**Spec**: [spec.md](spec.md) · **Plan**: [plan.md](plan.md)

---

## Reglas de Ejecución para el Builder Subagent
- Seguir estrictamente el ciclo **RED -> GREEN -> REFACTOR** para cada tarea en orden secuencial.
- No dar una tarea por terminada hasta observar el fallo inicial en RED y el verde completo en GREEN/REFACTOR, registrando el resultado real en `Prueba Observada:`.
- Respetar pureza hexagonal (`core/` NO debe importar `adapters/`), `Regla 4` (*Zero Personal Hardcoding*), `Regla 6` (*Thin Client CLI*) y `Regla 7` (*Extensibilidad Abierta*).

---

### [x] Tarea 1 — Perfiles YAML (`sdd.yaml`, `odd.yaml`), `WorkflowLoader` y `CascadeConfigLoader` (`CA-1`)
- **Estado**: `[x]` Completada
- **Seam de Pruebas**: `tests/test_workflow_profiles.py`
- **Archivos Objetivo**:
  - `pyproject.toml` (`package-data` para `workflows/*.yaml`)
  - `src/compass_factory/workflows/sdd.yaml`, `src/compass_factory/workflows/odd.yaml` *(nuevos)*
  - `src/compass_factory/ports/workflow_loader.py` *(nuevo)* (`WorkflowLoadError`, `WorkflowLoaderPort`)
  - `src/compass_factory/core/models.py` (`PipelineStageConfig`, `ModelPresetConfig`, `WorkflowProfile`, `WorkflowMetricsSummary`, `FactoryConfig`)
  - `src/compass_factory/core/workflows.py` *(nuevo)* (predicados de capacidades, parseo/serialización de overrides y `resolve_effective_task_config`)
  - `src/compass_factory/adapters/workflow_loader.py` *(nuevo)* (`FileWorkflowLoader`, `load_workflow_profile`, `list_workflow_profiles`)
  - `src/compass_factory/adapters/config_loader.py` (`workflow`, `workflows_dir`, `presets`, `active_preset`, `model_catalog` y resolución de etapas + `stage_overrides`)
- **Pasos TDD**:
  1. **RED**: Crear `tests/test_workflow_profiles.py` cubriendo carga de `sdd` y `odd`, precedencia (`repo > workflows_dir > global > builtin`), perfiles custom, `stage_overrides` sobre `odd` (`implement`, `verify`), `presets`/`active_preset`/`model_catalog`, y rechazos con `ConfigLoadError` / `WorkflowLoadError`. Ejecutar `.venv/bin/pytest tests/test_workflow_profiles.py` y confirmar FAIL.
  2. **GREEN**: Implementar modelos, puerto, `sdd.yaml`, `odd.yaml`, `core/workflows.py`, `workflow_loader.py` y `config_loader.py`. Confirmar PASS en `tests/test_workflow_profiles.py` y suite completa.
  3. **REFACTOR**: Revisar validaciones comunes y ejecutar `pytest` + `ruff check`.
- **Prueba Observada:**
  - RED: `.venv/bin/pytest tests/test_workflow_profiles.py` -> `ModuleNotFoundError: No module named 'compass_factory.adapters.workflow_loader'` (`ERROR tests/test_workflow_profiles.py`, `1 error in 0.14s`).
  - GREEN/REFACTOR: `.venv/bin/pytest tests/test_workflow_profiles.py && .venv/bin/ruff check src tests` -> `6 passed in 0.15s`, `All checks passed!`; `.venv/bin/pytest -q` -> `249 passed in 15.77s`.

---

### [x] Tarea 2 — Persistencia SQLite (`runtime_settings`, Overrides de Tarea) y Métricas Comparables (`CA-3`)
- **Estado**: `[x]` Completada
- **Seam de Pruebas**: `tests/test_workflow_metrics_and_overrides_store.py`
- **Archivos Objetivo**:
  - `src/compass_factory/core/models.py` (`TaskRecord.workflow_name`, `model_preset`, `role_overrides_json`)
  - `src/compass_factory/ports/task_store.py` (`create_task` con overrides, `get/set/delete/list_runtime_setting`, `get_workflow_metrics`)
  - `src/compass_factory/adapters/sqlite_store.py` (migración idempotente + índice `idx_tasks_workflow_status`, tabla `runtime_settings` y `get_workflow_metrics`)
- **Pasos TDD**:
  1. **RED**: Crear `tests/test_workflow_metrics_and_overrides_store.py` cubriendo migración desde DB pre-Spec-10, CRUD de `runtime_settings` (`global` y por `repo_path`), persistencia de `workflow_name`/`model_preset`/`role_overrides_json` en `create_task`, y `get_workflow_metrics` comparando `sdd` vs `odd` (tasa de éxito, coste total/medio, tokens, duración media y pasos medios). Confirmar FAIL.
  2. **GREEN**: Implementar migraciones, tabla `runtime_settings`, métodos CRUD y `get_workflow_metrics`. Confirmar PASS.
  3. **REFACTOR**: Verificar transacciones `BEGIN IMMEDIATE` y ejecutar `pytest` + `ruff check`.
- **Prueba Observada:**
  - RED: `.venv/bin/pytest tests/test_workflow_metrics_and_overrides_store.py` -> `3 failed in 0.06s` (`AttributeError: 'TaskRecord' object has no attribute 'workflow_name'`, `AttributeError: 'SqliteTaskStore' object has no attribute 'get_runtime_setting'`, `TypeError: SqliteTaskStore.create_task() got an unexpected keyword argument 'workflow_name'`).
  - GREEN/REFACTOR: `.venv/bin/pytest tests/test_workflow_metrics_and_overrides_store.py && .venv/bin/ruff check src tests && .venv/bin/pytest -q` -> `3 passed in 0.10s`, `All checks passed!`, `252 passed in 15.58s`.

---

### [x] Tarea 3 — Desacoplamiento del Orquestador hacia Workflows Declarativos (`CA-2`)
- **Estado**: `[x]` Completada
- **Seam de Pruebas**: `tests/test_orchestrator_workflows.py`
- **Archivos Objetivo**:
  - `src/compass_factory/core/orchestrator.py` (`workflow_loader`, `list_registered_runners`, `build_stage_prompt`, `feedback_task`, `_run_agent_stage_with_decision`, `_execute_stage_loop`, `enqueue_task`, `run_task`, lectura de `runtime_settings` al resolver config efectiva)
  - `src/compass_factory/cli.py` (inyectar `FileWorkflowLoader()` en `_build_orchestrator` y actualizar `_with_spec_checkpoint`)
- **Pasos TDD**:
  1. **RED**: Crear `tests/test_orchestrator_workflows.py` cubriendo:
     - Ejecución end-to-end de `odd` (`explore` read-only con protección snapshot + `SPEC_DECISION: NEEDS_HUMAN_DECISION` y `pause_after_spec`, sin exigir `VERDICT: APPROVED`, pasando por `implement -> verify -> review -> risk_gate`).
     - Ejecución de workflow custom (`analyze -> patch -> verify -> gate`) sin etapas `"spec"`/`"build"`/`"consolidate"`.
     - `feedback_task` determinando etapa objetivo de forma declarativa.
     - Encolado/ejecución con overrides por tarea (`workflow_name`, `model_preset`, `role_overrides`) respetando precedencia (`factory.yaml < runtime global < runtime repo < task`).
     - Confirmar FAIL esperado en `.venv/bin/pytest tests/test_orchestrator_workflows.py`.
  2. **GREEN**: Refactorizar `orchestrator.py` y `_with_spec_checkpoint` apoyándose en `core/workflows.py` y `WorkflowLoaderPort`. Confirmar PASS y regresión cero en suite completa.
  3. **REFACTOR**: Confirmar ausencia de imports de `adapters/` en `core/` y ejecutar `pytest` + `ruff check`.
- **Prueba Observada:**
  - RED: `.venv/bin/pytest tests/test_orchestrator_workflows.py` -> `3 failed in 0.20s` (`TypeError: SddPipelineOrchestrator.__init__() got an unexpected keyword argument 'workflow_loader'`).
  - GREEN/REFACTOR: `! grep -rn "compass_factory\.adapters" src/compass_factory/core/ && .venv/bin/pytest tests/test_orchestrator_workflows.py && .venv/bin/ruff check src tests && .venv/bin/pytest -q` -> sin imports de `adapters/` en `core/`, `3 passed in 0.36s`, `All checks passed!`, `255 passed in 15.85s`.

---

### [x] Tarea 4 — Control Remoto en Telegram (`/models`, `/preset`, `/workflows`, `/metrics`, `/run` Flags) (`CA-4`)
- **Estado**: `[x]` Completada
- **Seam de Pruebas**: `tests/test_telegram_workflows_and_models.py`
- **Archivos Objetivo**:
  - `src/compass_factory/core/telegram_bot.py` (`workflow_loader`, `/workflows`, `/metrics`, `/models`, `/preset`, callback `preset:<name>`, flags en `/run`, `/status`, `/logs`, `/help`)
  - `src/compass_factory/cli.py` (pasar `workflow_loader=FileWorkflowLoader()` en `telegram_command`)
- **Pasos TDD**:
  1. **RED**: Crear `tests/test_telegram_workflows_and_models.py` cubriendo autorización *fail-closed*, `/workflows`, `/metrics`, `/models` (`set` válido + rechazo de runner inválido + `reset`), `/preset` listado + botón inline `preset:<name>` + `/preset reset`, y `/run demo --workflow odd --preset cheap --model builder=opencode:deepseek:v4 Fix` reflejado en `/status` y `/logs`. Confirmar FAIL.
  2. **GREEN**: Implementar comandos y callbacks en `telegram_bot.py` y cablear en `cli.py`. Confirmar PASS.
  3. **REFACTOR**: Revisar limpieza de parseo de flags y formato móvil; ejecutar `pytest` + `ruff check`.
- **Prueba Observada:**
  - RED: `.venv/bin/pytest tests/test_telegram_workflows_and_models.py` -> `2 failed in 0.12s` (`TypeError: TelegramBotService.__init__() got an unexpected keyword argument 'workflow_loader'`).
  - GREEN/REFACTOR: `.venv/bin/pytest tests/test_telegram_workflows_and_models.py && .venv/bin/ruff check src tests && .venv/bin/pytest -q` -> `2 passed in 0.14s`, `All checks passed!`, `257 passed in 16.14s`.

---

### [x] Tarea 5 — Comandos CLI *Thin Client* (`workflows`, `metrics`, `models`, `preset`, `run` Overrides) (`CA-5`)
- **Estado**: `[x]` Completada
- **Seam de Pruebas**: `tests/test_cli_workflows_and_models.py`
- **Archivos Objetivo**:
  - `src/compass_factory/cli.py` (`workflows_command`, `metrics_command`, `models_command`, `preset_command`, flags `--workflow`/`--preset`/`--model` en `run_command`, `_render_config_tables`, `_render_task_detail`)
- **Pasos TDD**:
  1. **RED**: Crear `tests/test_cli_workflows_and_models.py` verificando `factory workflows`, `factory metrics`, `factory models` (`--set`, `--reset`, `--json`), `factory preset` (`--reset`, `--json`), `factory run --enqueue-only --workflow odd --preset ... --model ... --json`, y `factory config` / `status` / `logs`. Confirmar FAIL.
  2. **GREEN**: Implementar subcomandos CLI delgados y renderizado. Confirmar PASS.
  3. **REFACTOR**: Ejecutar verificación integral de la spec (`.venv/bin/pytest`, `.venv/bin/ruff check src tests`, `compass check --path .`).
- **Prueba Observada:**
  - RED: `.venv/bin/pytest tests/test_cli_workflows_and_models.py` -> `2 failed in 0.20s` (`No such command 'workflows'`, `AssertionError: assert 'workflow' in ...`).
  - GREEN/REFACTOR: `.venv/bin/pytest tests/test_cli_workflows_and_models.py` -> `2 passed in 0.52s`; `.venv/bin/pytest` -> `259 passed in 16.39s`; `.venv/bin/ruff check src tests` -> `All checks passed!`; `compass check --path .` -> `=== COMPASS_CHECK_PASSED ===`.

---

### [x] Tarea 6 — Alineación Fiel ODD + RDD Proporcional al Riesgo (`risk_tiered_review`, `handoff_output`, 4R y `odd-no-rdd`) (`CA-6`)
- **Estado**: `[x]` Completada
- **Seam de Pruebas**: `tests/test_rdd_risk_tiered_review.py` (+ ajustes en `tests/test_workflow_profiles.py` y `tests/test_orchestrator_workflows.py`)
- **Archivos Objetivo**:
  - `src/compass_factory/core/models.py` (`RddReviewTier`, `RddReviewPlan`, `PipelineStageConfig.risk_tiered_review`, `PipelineStageConfig.handoff_output`)
  - `src/compass_factory/core/risk_gate.py` (`CANONICAL_4R_LENSES`, `evaluate_rdd_review_plan`)
  - `src/compass_factory/adapters/workflow_loader.py` y `src/compass_factory/adapters/config_loader.py` (parseo de `risk_tiered_review` y `handoff_output`, prioridad `odd-no-rdd`)
  - `src/compass_factory/workflows/odd.yaml` y `src/compass_factory/workflows/odd-no-rdd.yaml` *(nuevo)*
  - `src/compass_factory/core/orchestrator.py` (`handoff_context`, `rdd_review_plan`, salto `PASSIVE` con `rdd_gate`, tope de 1 corrección acotada)
- **Pasos TDD**:
  1. **RED**: Crear `tests/test_rdd_risk_tiered_review.py` cubriendo `evaluate_rdd_review_plan` (`PASSIVE` doc-only no protegido, `HIGH` en `.md` protegido como `AGENTS.md`, `MEDIUM` código acotado -> `reliability`, `HIGH` > `max_diff_lines` -> 4R), contratos de `odd.yaml` (`handoff_output=True`, `risk_tiered_review=True`, `max_retries=1`) y `odd-no-rdd.yaml`, handoff `explore -> implement` (continuo y tras pausa), skip en `PASSIVE`, lentes `MEDIUM`/`HIGH` en `review`, tope estricto de 1 corrección acotada (fallo en segundo rechazo sin loop infinito) y ejecución de `odd-no-rdd`. Confirmar FAIL en `.venv/bin/pytest tests/test_rdd_risk_tiered_review.py`.
  2. **GREEN**: Implementar modelos, `evaluate_rdd_review_plan`, `odd.yaml`, `odd-no-rdd.yaml`, loaders y `orchestrator.py`; asegurar que `tests/test_orchestrator_workflows.py:344-368` genere diff `.py` en `implement` para ejercitar el tier `MEDIUM`. Confirmar PASS en toda la suite.
  3. **REFACTOR**: Confirmar pureza hexagonal (`0` imports de `adapters/` en `core/`), `ruff check src tests` y `compass check --path .`.
- **Prueba Observada:**
  - RED: `.venv/bin/pytest tests/test_rdd_risk_tiered_review.py` -> `ImportError: cannot import name 'RddReviewTier' from 'compass_factory.core.models'` (`ERROR tests/test_rdd_risk_tiered_review.py`, `1 error in 0.21s`).
  - GREEN/REFACTOR: `! grep -rn "compass_factory\.adapters" src/compass_factory/core/` -> exit 0; `.venv/bin/pytest tests/test_rdd_risk_tiered_review.py` -> `5 passed in 1.19s`; `.venv/bin/pytest` -> `264 passed in 21.18s`; `.venv/bin/ruff check src tests` -> `All checks passed!`; `compass check --path .` -> `=== COMPASS_CHECK_PASSED ===`.

---

### [x] Tarea 7 — Perfil Híbrido `compass-odd` y Alineación Condicional de Cerebro en ODD (`CA-7`)
- **Estado**: `[x]` Completada
- **Seam de Pruebas**: `tests/test_rdd_risk_tiered_review.py`
- **Archivos Objetivo**:
  - `src/compass_factory/workflows/compass-odd.yaml` *(nuevo)* (`explore -> implement -> verify [test_cmd, lint_cmd, compass check] -> review [RDD 4R, max_retries: 1] -> consolidate -> risk_gate`)
  - `src/compass_factory/workflows/odd.yaml` y `src/compass_factory/workflows/odd-no-rdd.yaml` (nota condicional en `implement` sobre `docs/brain/handoff.md <= 30 lines`)
  - `src/compass_factory/adapters/workflow_loader.py` (prioridad `sdd`, `odd`, `compass-odd`, `odd-no-rdd`)
- **Pasos TDD**:
  1. **RED/GREEN**: Ampliar `tests/test_rdd_risk_tiered_review.py` verificando el perfil `compass-odd`, el orden en `list_workflows()`, las instrucciones de alineación de `docs/brain/handoff.md` en `odd`/`odd-no-rdd` y la ejecución end-to-end de `compass-odd` (`verify` con `compass check` + `review` RDD + `consolidate` -> `COMPLETED`).
  2. **REFACTOR**: Ejecutar `.venv/bin/pytest`, `.venv/bin/ruff check src tests` y `compass check --path .`.
- **Prueba Observada:**
  - `.venv/bin/pytest tests/test_rdd_risk_tiered_review.py -v` -> `7 passed in 1.65s`; `.venv/bin/pytest -q` -> `266 passed in 19.37s`; `.venv/bin/ruff check src tests` -> `All checks passed!`; `compass check --path .` -> `=== COMPASS_CHECK_PASSED ===`.
