# Módulo Vertical: `pluggable-workflows-and-remote-models` (`Spec 10`)

> **Spec de referencia**: [`specs/10-pluggable-workflows-and-remote-models/spec.md`](../../../specs/10-pluggable-workflows-and-remote-models/spec.md)  
> **Estado**: Implementado y consolidado a 2 metodologías visibles (`sdd` y `odd`) con roles propios, refutador adversarial opcional y Compass Brain condicional.

---

## 1. Capacidad Funcional
Perfiles declarativos de metodología enchufables (**Regla 7** — Extensibilidad Abierta) junto a selección remota/persistente de modelos y alineación fiel con **ODD** + **RDD (*Receipt-Driven Development*)** de `gentle-ai` y el cerebro Compass sobre el motor nativo:

1. **Perfiles Declarativos (`sdd.yaml`, `odd.yaml` y Custom YAML)**:
   - Listado visible reducido a **`sdd`** (`spec_writer`, `builder`, `auditor`) y un único **`odd`** (`explore -> implement -> verify -> review -> consolidate -> risk_gate`), con precedencia `repo/workflows > workflows_dir > global/workflows > builtin`.
   - Compatibilidad silenciosa: `FileWorkflowLoader.load()` resuelve `compass-odd` y `odd-no-rdd` como alias (`source="builtin:alias"`; `odd-no-rdd` deshabilita `review`) sin exponerlos en `list_workflows()`. La API separa sus etapas en `legacy_workflows` para recuperar tareas incluso cuando el repositorio tiene su propio `odd.yaml`.
   - Roles propios de **`odd`**: `explorer` (`explore`, read-only, `decision_gate`, `handoff_output`), `worker` (`implement`, TDD estricto, `odd/tasks/<task_id>.md` en tareas *Large*, cierre `Risk: item <1-6> (reason)` / `Risk: none`), `reviewer` (`review`, RDD 4R proporcional + rigor `verify-method.md`, máx. 1 corrección acotada), `consolidator` (`consolidate`, sin `sdd-workflow`) y `refuter` opcional (`refuter_role: refuter`, activable por tarea vía `enable_refuter` / `--refuter`).
   - **Cerebro condicional**. Con `docs/brain/` se ejecuta `consolidate`. Sin ese directorio queda un paso `brain_gate` con estado `skipped_no_brain`, sin consumir llamadas. Para ejecutar `compass check`, el candidato o la base debe tener los cinco ficheros que exige Compass Harness, `AGENTS.md` y `docs/brain/{index.md,architecture.md,handoff.md,decisions/index.md}`. Así se admiten notas operativas parciales y borrar un fichero obligatorio no evita el control. El mismo filtro se aplica tras resolver conflictos. Los demás comandos siguen activos.
   - **Refutación adversarial opcional (`core/rdd_refuter.py`)**: desactivada por defecto (`enable_refuter=False`). Cuando está activa y `reviewer` devuelve `REQUEST_CHANGES` con bloqueadores estructurados, `refuter` (`read_only=True`) evalúa el lote completo con formato estricto `REFUTE_V1:` de forma *fail-closed* antes de grabar el veredicto final del `reviewer`. Una respuesta ambigua, incompleta o con identificadores repetidos deja el lote abierto. Un informe con filas descartadas no se refuta ([auditoría](audit-findings.md)). Los fallos deterministas y los hallazgos sin verificar requieren evidencia de corrección. Si se interrumpe la refutación, la revisión queda registrada como pendiente.
   - **Escalado por riesgo ODD (`Risk: item <1-6>`)**: `parse_odd_risk_signal` captura declaraciones de los 6 ítems *High Risk* de `gentle-ai` en `explore`/`implement` y `evaluate_rdd_review_plan` escala la revisión a `HIGH` (4 lentes **4R**) aunque el diff sea pequeño o no toque rutas protegidas. La señal se mantiene tras las correcciones y exige auditoría completa y aprobación humana en la entrega.
2. **Precedencia de Modelos/Presets y Herencia Legacy (`factory.db`)**:
   - Resolución unificada en `resolve_effective_task_config`: `factory.yaml` base < `active_preset` (`factory.yaml` < `runtime_settings` global < `runtime_settings` repo) < `role_overrides` (`global` < `repo`) < `task.model_preset` < `task.role_overrides_json`.
   - `ROLE_LEGACY_FALLBACKS` (`explorer/consolidator -> spec_writer`, `worker -> builder`, `reviewer/refuter -> auditor`) mantiene compatibles `factory.yaml` y presets previos y ajustes persistidos de tareas y de ejecución. En cada capa gana el rol ODD explícito.
   - Tabla `runtime_settings`, migración serializada de `tasks.enable_refuter` con valor inicial 0 y agregación SQL `get_workflow_metrics`.
3. **UI por Metodología (`kband`), Telegram y Thin CLI**:
   - `/api/meta` usa la misma configuración de etapas que el lanzamiento. `repo_workflows` contiene solo los alias de repositorio que difieren del perfil predeterminado. Al cambiar de repositorio se reinicia la selección. Los reintentos muestran los ajustes heredados con el nombre del rol activo y permiten sustituir un runner retirado.
   - En `kband` (`LaunchConfigFields`, `NewTaskSheet`, `RetryTaskSheet`, `PresetPanel`), los roles visibles se derivan dinámicamente de `workflow.stages` mediante `workflowRoles.ts`: solo se muestran los roles de la metodología seleccionada, se limpian overrides inválidos al cambiar de workflow o desactivar `refuter`, el toggle `Refutación adversarial (refuter)` solo aparece en workflows con `refuter_role`, y la pausa adapta su etiqueta (`Pausar tras la spec` vs `Pausar tras explore`).
   - Bot Telegram: `/workflows`, `/metrics`, `/models`, `/preset` y flags `--workflow`, `--preset`, `--model`, `--refuter` en `/run`.
   - CLI *thin client*: `factory workflows`, `factory metrics`, `factory models`, `factory preset`, `factory run --workflow/--preset/--model/--refuter` y `--json`.

---

## 2. Corte Vertical (Dominio → Puertos → Adaptadores → CLI/Telegram/Web)

1. **Dominio puro (`src/compass_factory/core/`)**:
   - [`models.py`](../../../src/compass_factory/core/models.py): `require_compass_brain`, `refuter_role` en `PipelineStageConfig` y `enable_refuter` en `TaskRecord`.
   - [`risk_gate.py`](../../../src/compass_factory/core/risk_gate.py): `CANONICAL_4R_LENSES`, `parse_odd_risk_signal` y `declared_high_risk` en `evaluate_rdd_review_plan`.
   - [`rdd_refuter.py`](../../../src/compass_factory/core/rdd_refuter.py): `REFUTER_CONTRACT`, `build_refuter_prompt` y `apply_refutation` (*fail-closed*).
   - [`workflows.py`](../../../src/compass_factory/core/workflows.py): `AUDIT_ROLES`, `BUILD_ROLES`, `ROLE_LEGACY_FALLBACKS`, herencia de presets y predicados de etapa.
   - [`orchestrator.py`](../../../src/compass_factory/core/orchestrator.py), [`verification.py`](../../../src/compass_factory/core/verification.py), [`delivery_usage.py`](../../../src/compass_factory/core/delivery_usage.py), [`merge_governance.py`](../../../src/compass_factory/core/merge_governance.py), [`retry.py`](../../../src/compass_factory/core/retry.py), [`discovery.py`](../../../src/compass_factory/core/discovery.py), [`backlog.py`](../../../src/compass_factory/core/backlog.py) y [`telegram_bot.py`](../../../src/compass_factory/core/telegram_bot.py).
2. **Puertos y Adaptadores (`src/compass_factory/`)**:
   - [`workflows/sdd.yaml`](../../../src/compass_factory/workflows/sdd.yaml) y [`workflows/odd.yaml`](../../../src/compass_factory/workflows/odd.yaml).
   - [`workflow_loader.py`](../../../src/compass_factory/adapters/workflow_loader.py), [`config_loader.py`](../../../src/compass_factory/adapters/config_loader.py), [`sqlite_store.py`](../../../src/compass_factory/adapters/sqlite_store.py), [`web_api.py`](../../../src/compass_factory/adapters/web_api.py) y [`cli.py`](../../../src/compass_factory/cli.py).
3. **Frontend PWA (`web/src/`)**:
   - [`workflowRoles.ts`](../../../web/src/features/factory/workflowRoles.ts), [`LaunchConfigFields.tsx`](../../../web/src/features/discovery/LaunchConfigFields.tsx), [`NewTaskSheet.tsx`](../../../web/src/features/task/NewTaskSheet.tsx), [`RetryTaskSheet.tsx`](../../../web/src/features/task/RetryTaskSheet.tsx) y [`PresetPanel.tsx`](../../../web/src/features/factory/PresetPanel.tsx).

---

## 3. Suite de Pruebas (`tests/` y `web/tests/`)
- `tests/test_odd_consolidation_and_refuter.py`: listado `["sdd", "odd"]` y alias silenciosos, herencia de presets/config, Compass Brain condicional (`docs/brain/`), escalado `Risk: item N`, `refuter` (all-refuted, partial, malformed, read-only violation, disabled), `approval_summary` para `reviewer`/`worker`, migración SQLite, CLI, Telegram y Web API.
- `tests/test_workflow_profiles.py`, `tests/test_orchestrator_workflows.py`, `tests/test_rdd_risk_tiered_review.py`, `tests/test_verification_adapters.py`, `tests/test_acceptance_pipeline.py` y `tests/test_criteria_integration.py`.
- `web/tests/unit/LaunchSheet.test.tsx`, `web/tests/unit/PresetPanel.test.tsx`, `web/tests/unit/TaskRetry.test.tsx`, `web/tests/unit/backlog.test.tsx` y E2E Playwright (`backlog.spec.ts`, `discovery.spec.ts`, `factory.spec.ts`).
