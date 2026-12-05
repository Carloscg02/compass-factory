# Módulo Vertical: `pluggable-workflows-and-remote-models` (`Spec 10`)

> **Spec de referencia**: [`specs/10-pluggable-workflows-and-remote-models/spec.md`](../../../specs/10-pluggable-workflows-and-remote-models/spec.md)  
> **Estado**: Implementado, verificado (`266 passed` totales) y auditado (`VERDICT: APPROVED`).

---

## 1. Capacidad Funcional
Perfiles declarativos de metodología enchufables (**Regla 7** — Extensibilidad Abierta) junto a selección remota/persistente de modelos y alineación fiel con **ODD** + **RDD (*Receipt-Driven Development*)** y el cerebro Compass sobre el motor nativo:

1. **Perfiles Declarativos (`sdd.yaml`, `odd.yaml`, `compass-odd.yaml`, `odd-no-rdd.yaml` y Custom YAML)**:
   - Empaquetado de `sdd`, `odd` (*Organic Driven Development* + *RDD proporcional al riesgo*: `explore -> implement -> verify -> review -> risk_gate`), `compass-odd` (perfil híbrido con alineación explícita de cerebro: `explore -> implement -> verify [test_cmd, lint_cmd, compass check] -> review [4R RDD] -> consolidate [handoff.md <= 30 lines] -> risk_gate`) y `odd-no-rdd` (*opt-out* sin etapa `review`), con precedencia `repo/workflows > workflows_dir > global/workflows > builtin`.
   - Desacoplamiento total del orquestador respecto a nombres fijos de etapa mediante capacidades declarativas (`prompt_instructions`, `decision_gate`, `inject_context_brief`, `audit_verdict`, `handoff_output`, `risk_tiered_review`).
   - En `odd` / `compass-odd`: `explore` (`handoff_output: true`) clasifica *Small* vs *Large* mediante *resume test* y emite `## Allowed edit surfaces` hacia `implement` (incluso tras pausa/reanudación); `implement` sigue TDD (1 RED por regla + 1 regresión por superficie tocada), usa `odd/tasks/<task_id>.md` (`## Specs` `S#` / `## Tasks` / `## Log`) en tareas *Large* y (en `odd`/`odd-no-rdd`) actualiza condicionalmente `docs/brain/handoff.md` (`<= 30` líneas) si existe en el repo; `review` (`risk_tiered_review: true`, `max_retries: 1`) ejecuta RDD proporcional (`PASSIVE` omite llamada LLM y registra `rdd_gate`/`skipped_passive`; `MEDIUM` aplica lente `reliability`; `HIGH` aplica las 4 lentes **4R** `risk, resilience, readability, reliability` con máx. 1 corrección acotada).
2. **Precedencia de Modelos/Presets y Métricas Comparables (`factory.db`)**:
   - Resolución unificada en `resolve_effective_task_config`: `factory.yaml` base < `active_preset` (`factory.yaml` < `runtime_settings` global < `runtime_settings` repo) < `role_overrides` (`global` < `repo`) < `task.model_preset` < `task.role_overrides_json`.
   - Tabla `runtime_settings` + migración de `tasks` + agregación SQL `get_workflow_metrics` para comparar tasa de éxito, costes, tokens, duración y pasos entre metodologías (`sdd` vs `odd` vs `odd-no-rdd`).
3. **Gobernanza Remota en Telegram y Thin CLI**:
   - Bot Telegram: `/workflows`, `/metrics`, `/models` (`set`/`reset`), `/preset` (con botones inline `preset:<name>` / `preset:__clear__`) y flags `--workflow`, `--preset`, `--model role=runner:model` en `/run`.
   - CLI *thin client*: `factory workflows`, `factory metrics`, `factory models`, `factory preset`, `factory run` overrides y soporte `--json`.

---

## 2. Corte Vertical (Dominio → Puertos → Adaptadores → CLI/Telegram)

1. **Dominio puro (`src/compass_factory/core/`)**:
   - [`models.py`](../../../src/compass_factory/core/models.py): `PipelineStageConfig` ampliado (`prompt_instructions`, `decision_gate`, `inject_context_brief`, `audit_verdict`, `risk_tiered_review`, `handoff_output`), `RddReviewTier`, `RddReviewPlan`, `ModelPresetConfig`, `WorkflowProfile`, `WorkflowMetricsSummary`, campos en `FactoryConfig` y `TaskRecord`.
   - [`risk_gate.py`](../../../src/compass_factory/core/risk_gate.py): `CANONICAL_4R_LENSES` y `evaluate_rdd_review_plan` (priorizando `HIGH_RISK` sobre extensiones de documentación para proteger rutas como `AGENTS.md`).
   - [`workflows.py`](../../../src/compass_factory/core/workflows.py): predicados de etapa, `resolve_feedback_target_stage`, `parse_role_override_spec` (`split(":", 1)`), serialización, `describe_effective_roles` y `resolve_effective_task_config`.
   - [`orchestrator.py`](../../../src/compass_factory/core/orchestrator.py) y [`telegram_bot.py`](../../../src/compass_factory/core/telegram_bot.py): inyección limpia vía `WorkflowLoaderPort` (cero imports de `adapters/` en `core/`), handoff de exploración persistido (`_latest_handoff_summary`), skip `PASSIVE` (`rdd_gate`), inyección de lentes **4R** y comandos/callbacks remotos.
2. **Puertos (`src/compass_factory/ports/`)**:
   - [`workflow_loader.py`](../../../src/compass_factory/ports/workflow_loader.py): `WorkflowLoadError` y `WorkflowLoaderPort`.
   - [`task_store.py`](../../../src/compass_factory/ports/task_store.py): `create_task` con overrides, CRUD `runtime_settings` y `get_workflow_metrics`.
3. **Adaptadores, Perfiles y CLI (`src/compass_factory/`)**:
   - [`workflows/sdd.yaml`](../../../src/compass_factory/workflows/sdd.yaml), [`workflows/odd.yaml`](../../../src/compass_factory/workflows/odd.yaml), [`workflows/compass-odd.yaml`](../../../src/compass_factory/workflows/compass-odd.yaml), [`workflows/odd-no-rdd.yaml`](../../../src/compass_factory/workflows/odd-no-rdd.yaml) y [`pyproject.toml`](../../../pyproject.toml).
   - [`workflow_loader.py`](../../../src/compass_factory/adapters/workflow_loader.py) (`FileWorkflowLoader`) y [`config_loader.py`](../../../src/compass_factory/adapters/config_loader.py).
   - [`sqlite_store.py`](../../../src/compass_factory/adapters/sqlite_store.py) y [`cli.py`](../../../src/compass_factory/cli.py).

---

## 3. Suite de Pruebas (`tests/`)
- `tests/test_workflow_profiles.py` (6 casos: perfiles `sdd`/`odd`, precedencia YAML, `stage_overrides` sobre `odd`, validación `presets`/`model_catalog`, predicados y precedencia).
- `tests/test_workflow_metrics_and_overrides_store.py` (3 casos: migración pre-Spec-10, `runtime_settings` CRUD y `get_workflow_metrics` `sdd` vs `odd`).
- `tests/test_orchestrator_workflows.py` (3 casos: ejecución `odd` end-to-end con `explore` read-only + `SPEC_DECISION`, workflow custom, y precedencia runtime/task).
- `tests/test_telegram_workflows_and_models.py` (2 casos: `/workflows`, `/metrics`, `/models`, `/preset` inline y `/run` flags en `/status`/`/logs`).
- `tests/test_cli_workflows_and_models.py` (2 casos: CLI `workflows`, `metrics`, `models`, `preset`, `run --enqueue-only` overrides y `config` `--json`/tablas).
- `tests/test_rdd_risk_tiered_review.py` (7 casos: `evaluate_rdd_review_plan` y docs protegidos, `odd` vs `compass-odd` vs `odd-no-rdd`, handoff `explore -> implement` continuo y tras pausa, skip `PASSIVE` + lentes `MEDIUM`/`HIGH`, tope estricto de 1 corrección acotada y ejecución end-to-end `compass-odd` con `compass check` + `consolidate`).
