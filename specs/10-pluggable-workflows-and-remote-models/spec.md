# Spec 10: Perfiles de Workflow Enchufables (`SDD`, `ODD`) y Selección Remota de Modelos/Presets (`10-pluggable-workflows-and-remote-models`)

**Estado**: Implementado y Auditado (APPROVED)  
**Fase**: Fase 3 — Multi-Metodología Declarativa, Métricas Comparables y Gobernanza Remota de Modelos (tercer bloque de la Fase 3 según `docs/PRODUCT_INTENT.md`, Decisión 9).  
**Base de Diseño**: `docs/PRODUCT_INTENT.md` (Sección 2.1 — Laboratorio multi-metodología y catálogo abierto; Decisión 9 y 10), `docs/brain/architecture.md` (Reglas 1–7, especialmente Regla 5 y Regla 7) y `specs/09-git-sync-dependencies-and-hygiene/spec.md`.

---

## 1. Alcance Funcional e Investigación `ODD` (Gentle AI)

### Síntesis de Investigación: `ODD` + `RDD` (`Gentleman-Programming/gentle-ai` oficial)
Mientras `SDD` (*Spec-Driven Development*) estructura el trabajo mediante artefactos formales (`spec.md -> plan.md -> tasks.md -> TDD -> code_audit -> consolidate -> risk_gate`), la metodología **`ODD` (*Organic Driven Development*)** acompañada de **`RDD` (*Receipt-Driven Development*)** en el repositorio oficial `Gentleman-Programming/gentle-ai` escala la ceremonia y la revisión al riesgo real del candidato:

- **Protocolo ODD de 7 pasos (`Authorize -> Explore -> Resolve uncertainty -> Classify -> Track before first write -> Implement task by task -> Close`)**:
  1. **`explore` (`agent`, `read_only: true`, `decision_gate: true`, `audit_verdict: false`, `handoff_output: true`)**: exploración proporcional en modo solo lectura; aplica el **resume test** (*Small* si está claro, riesgo acotado y reanudable solo con la petición + `git diff`; *Large* si falla ese test), deriva el mapa de exploración + `## Allowed edit surfaces` exactas para el ejecutor, y activa la Puerta Semántica `SPEC_DECISION` únicamente cuando queda incertidumbre de negocio/ADR real.
  2. **`implement` (`agent`, `read_only: false`, `inject_context_brief: true`)**: implementación estrictamente dentro de `## Allowed edit surfaces`. Las tareas *Small* se implementan directo con TDD (**1 test RED por regla pedida + 1 test de regresión por superficie existente tocada**); las tareas *Large* crean primero un único documento `odd/tasks/<task_id>.md` (`## Specs` con `S#` literales -> `## Tasks` -> `## Log` con `L1` al final) sin dependencia obligatoria de servidor externo `Engram`.
  3. **`verify` (`command`, `commands: [test_cmd, lint_cmd]`, `on_failure_goto: implement`)**: verificación determinista proporcional sin ceremonia documental obligatoria de SDD.
  4. **`review` (`agent`, `read_only: true`, `audit_verdict: true`, `risk_tiered_review: true`, `max_retries: 1`, `on_failure_goto: implement`, `on_escalate_goto: explore`)**: **RDD (*Receipt-Driven Development*)** sobre el candidato congelado en el worktree, con lentes **4R** proporcionales al riesgo (`PASSIVE` = 0 lentes sin invocar revisor; `MEDIUM` = 1 lente `reliability`; `HIGH` = las 4 lentes `risk, resilience, readability, reliability`), solo bloquean hallazgos severos causados por el candidato (`WARNING`/`SUGGESTION` no bloquean) y **máximo 1 corrección acotada** (sin bucles *loop-until-clean* ni autoridad sobre commit/push/PR).
  5. **`risk_gate` (`gate`, `read_only: true`)**: puerta determinista de entrega/política del repositorio separada de RDD.
  6. **Opt-out explícito (`odd-no-rdd`)**: perfil declarativo `odd-no-rdd.yaml` (`explore -> implement -> verify -> risk_gate`) equivalente a desactivar RDD manteniendo la verificación determinista intacta.

### Capacidades de la Spec 10
1. **Perfiles Declarativos de Metodología (`workflows/` y `WorkflowLoaderPort`)**:
   - Empaquetado de perfiles nativos [`sdd.yaml`](../../src/compass_factory/workflows/sdd.yaml) y [`odd.yaml`](../../src/compass_factory/workflows/odd.yaml) más soporte abierto para añadir cualquier nuevo perfil `.yaml` por proyecto o directorio sin tocar el motor (`Regla 7`).
2. **Desacoplamiento Completo del Orquestador (`core/workflows.py` + `orchestrator.py`)**:
   - Eliminación de acoplamientos a nombres de etapa fijos (`"spec"`, `"build"`, `"consolidate"`) mediante capacidades declarativas en `PipelineStageConfig` (`prompt_instructions`, `decision_gate`, `inject_context_brief`, `audit_verdict`), manteniendo retrocompatibilidad total con definiciones inline previas.
3. **Presets, Catálogo de Modelos y Persistencia de Métricas Comparables (`factory.db`)**:
   - Presets con nombre (`cheap`, `balanced`, `frontier`, etc.), `model_catalog`, overrides persistentes en tabla `runtime_settings` y overrides por tarea (`workflow_name`, `model_preset`, `role_overrides_json`), con `get_workflow_metrics` para comparar rendimiento, tasa de éxito, tokens, duración y coste entre metodologías (`sdd` vs `odd`).
4. **Control Remoto desde Telegram y Thin CLI**:
   - Comandos Telegram `/workflows`, `/metrics`, `/models` (`set`/`reset`), `/preset` (con botones inline), y flags en `/run` (`--workflow`, `--preset`, `--model`).
   - Comandos CLI *thin client* `factory workflows`, `factory metrics`, `factory models`, `factory preset` y flags equivalentes en `factory run`, todos con soporte `--json`.

---

## 2. Fuera de Alcance (Non-Goals)

Queda explícitamente fuera de esta Spec 10:

- Loops de validación visual con Playwright / *Agent Eyes* y envío multimedia en Telegram (corresponden a **Spec 11**).
- Adaptadores extra (`ClaudeCliRunner`, `CodexCliRunner`) y triggers de GitHub Issues (corresponden a **Spec 12**).
- Integración de servidor externo `Engram` como dependencia obligatoria en tiempo de ejecución (las notas ligeras `odd/tasks/` funcionan sobre el propio *worktree* Git).

---

## 3. Criterios de Aceptación (`CA-1` a `CA-7`)

### `CA-1` — Perfiles Declarativos (`sdd`, `odd`, custom YAML), Presets y Validación en Carga
- **Dado** `src/compass_factory/workflows/sdd.yaml` y `odd.yaml` empaquetados en `compass_factory`, **cuando** `FileWorkflowLoader.load(name, ...)` resuelve un perfil, **entonces** aplica precedencia `<repo>/workflows/<name>.yaml` > `<workflows_dir>/<name>.yaml` > `<global_config_dir>/workflows/<name>.yaml` > built-in `workflows/<name>.yaml`.
- **Dado** un `factory.yaml` con `workflow`, `workflows_dir`, `presets`, `active_preset` y `model_catalog`:
  - Si `workflow` no existe o es inválido, si `active_preset` no existe en `presets`, si algún preset referencia un rol sin `runner` o un nombre vacío, o si `model_catalog` contiene entradas inválidas/no mapeadas, **entonces** `CascadeConfigLoader` lanza `ConfigLoadError`.
  - Si no se define `stages:` explícito, las etapas efectivas provienen del perfil `workflow` seleccionado y permiten aplicar `stage_overrides:` encima (incluso sobre etapas específicas de `odd` como `implement` o `verify`).

### `CA-2` — Orquestador Desacoplado de Etapas Fijas (`sdd`, `odd`, custom)
- **Dado** una tarea enlazada al workflow `odd` o a un workflow custom (p. ej. `analyze -> patch -> verify -> gate`), **cuando** `SddPipelineOrchestrator` encola y ejecuta la tarea:
  - Resuelve la etapa inicial automáticamente al primer stage habilitado (`explore` para `odd`, `spec` para `sdd`).
  - Una etapa `read_only=True` con `decision_gate=True` y `audit_verdict=False` (como `explore` en `odd`) protege el árbol con snapshot read-only, inyecta contexto ADR/arquitectura, evalúa `SPEC_DECISION: PROCEED | NEEDS_HUMAN_DECISION`, respeta `pause_after_spec` y **no** falla esperando `VERDICT: APPROVED`.
  - `feedback_task` resuelve la etapa de re-ejecución de forma declarativa (permanece en etapa con `decision_gate` o retrocede a la primera etapa de implementación no `read_only` sin `decision_gate`) sin hardcodear `"spec"`/`"build"`.
  - Las etapas legacy definidas inline en código (`id="spec"|"build"|"consolidate"`) siguen funcionando sin cambios gracias a los predicados compatibles en `core/workflows.py`.

### `CA-3` — Persistencia SQLite, Precedencia de Overrides y Métricas Comparables
- **Dado** una DB SQLite previa a Spec 10 sin columnas `workflow_name`, `model_preset`, `role_overrides_json` ni tabla `runtime_settings`, **cuando** `SqliteTaskStore.initialize()` se ejecuta, **entonces** migra de forma idempotente añadiendo las columnas antes de crear `idx_tasks_workflow_status` y crea `runtime_settings`.
- **Dado** overrides en `factory.yaml` (`active_preset`), `runtime_settings` (`global` y por `repo_path`) y a nivel de tarea (`TaskRecord.model_preset`, `role_overrides_json`), **cuando** `resolve_effective_task_config(...)` resuelve la configuración efectiva, **entonces** respeta exactamente la precedencia: `factory.yaml` base < `active_preset` resuelto (`factory.yaml` < `runtime_settings` global < `runtime_settings` repo) < `role_overrides` persistidos (global < repo) < `task.model_preset` < `task.role_overrides_json`.
- **Dado** múltiples tareas ejecutadas bajo `sdd` y `odd`, **cuando** se invoca `store.get_workflow_metrics(...)`, **entonces** devuelve `WorkflowMetricsSummary` comparable por workflow con `total_tasks`, `completed_tasks`, `failed_tasks`, `cancelled_tasks`, `active_tasks`, `success_rate`, `total_cost_usd`, `avg_cost_usd`, totales de tokens (`input`/`output`/`cached`), `avg_duration_sec` y `avg_step_runs`.

### `CA-4` — Control Remoto de Workflows, Modelos y Presets en Telegram
- **Dado** `TelegramBotService` en modo *fail-closed*, **cuando** un chat autorizado envía:
  - `/workflows` -> lista los perfiles disponibles (`sdd`, `odd`, custom) con origen y etapas.
  - `/metrics [workflow]` -> muestra métricas comparativas desde `factory.db`.
  - `/models` -> lista runners registrados, `model_catalog`, `active_preset` y routing efectivo por rol.
  - `/models set <role> <runner> <model>` (o `<role>=<runner>:<model>`) -> valida runner registrado y persiste override en `runtime_settings`; `/models reset [role]` elimina overrides persistidos.
  - `/preset` -> lista presets con botones inline (`preset:<name>`, `preset:__clear__`); `/preset <name>` valida existencia y persiste; `/preset reset` limpia override; callback `preset:<name>` actualiza y confirma.
  - `/run <alias> [--workflow <name>] [--preset <name>] [--model <role=runner:model>] [--depends-on <id>] <title>` -> valida workflow/preset/runner y encola tarea con sus overrides, mostrando workflow/preset en `/status`, `/logs` y `/help`.

### `CA-5` — Comandos CLI *Thin Client* (`workflows`, `metrics`, `models`, `preset`, `run` y `config`)
- **Dado** los nuevos subcomandos en `src/compass_factory/cli.py`:
  - `factory workflows [--repo] [--global-config] [--json]`
  - `factory metrics [--db] [--repo] [--workflow] [--json]`
  - `factory models [--repo] [--global-config] [--db] [--set ROLE=RUNNER:MODEL ...] [--reset] [--json]`
  - `factory preset [NAME] [--repo] [--global-config] [--db] [--reset] [--json]`
  - `factory run ... [--workflow] [--preset] [--model ROLE=RUNNER:MODEL ...]`
  - `factory config` y `factory status <id>` / `logs <id>` mostrando `workflow`, `active_preset`, `presets` y `role_overrides`.
- **Entonces** todos delegan en puertos/servicios de dominio sin alojar SQL ni reglas de orquestación en `cli.py` (`Regla 6`), y emiten salida estructurada válida bajo `--json`.

### `CA-6` — Alineación Fiel ODD + RDD Proporcional al Riesgo (`risk_tiered_review`, `handoff_output`, 4R y `odd-no-rdd`)
- **Dado** `evaluate_rdd_review_plan(changed_files, added_lines, deleted_lines, policy)` en `core/risk_gate.py`:
  - Diff vacío o únicamente de documentación no protegida (`.md`, `.txt`, `.rst`, `.adoc`) -> `RddReviewTier.PASSIVE`, `lenses=()`, `skip_reviewer=True`.
  - Diff que toca cualquier `protected_paths` (incluso un `.md` protegido como `AGENTS.md`) o supera `max_diff_lines` -> `RddReviewTier.HIGH`, `lenses=("risk", "resilience", "readability", "reliability")`, `skip_reviewer=False`.
  - Diff de código acotado fuera de `protected_paths` -> `RddReviewTier.MEDIUM`, `lenses=("reliability",)`, `skip_reviewer=False`.
- **Dado** `odd.yaml` y `odd-no-rdd.yaml` empaquetados en `src/compass_factory/workflows/`:
  - `odd.yaml` configura `explore` con `handoff_output: true` (*resume test* `Small`/`Large` + `## Allowed edit surfaces`), `implement` con formato `odd/tasks/<task_id>.md` (`## Specs` `S#`, `## Tasks`, `## Log`) + regla TDD (1 test RED por regla + 1 test de regresión por superficie tocada), y `review` con `risk_tiered_review: true` y `max_retries: 1` (máximo 1 corrección acotada).
  - `odd-no-rdd.yaml` ejecuta `explore -> implement -> verify -> risk_gate` sin etapa `review`.
- **Dado** una etapa con `handoff_output=True` en `SddPipelineOrchestrator`, **cuando** concluye con éxito (con o sin pausa intermedia), **entonces** persiste su salida acotada (hasta 3000 caracteres) en `step_runs.summary` y se inyecta como `handoff_context` en etapas posteriores (llevando el mapa de exploración y `## Allowed edit surfaces` a `implement`).
- **Dado** una etapa con `risk_tiered_review=True`, **cuando** llega su turno en el orquestador:
  - En tier `PASSIVE`, omite la llamada al agente revisor, registra `step_run(runner="rdd_gate", status="skipped_passive")` y avanza.
  - En tier `MEDIUM` o `HIGH`, inyecta el tier (`medium`/`high`), las lentes 4R seleccionadas (`reliability` vs `risk, resilience, readability, reliability`) y las reglas RDD (solo bloquean hallazgos severos causados por el candidato; `WARNING`/`SUGGESTION` no bloquean; tope `max_retries=1`).

### `CA-7` — Alineación del Cerebro Compass entre Metodologías (`compass-odd` y Notas Condicionales en ODD)
- **Dado** `src/compass_factory/workflows/compass-odd.yaml` empaquetado en `compass_factory`, **cuando** `FileWorkflowLoader().list_workflows()` lista los perfiles built-in, **entonces** aparece `compass-odd` tras `sdd` y `odd` (`sdd`, `odd`, `compass-odd`, `odd-no-rdd`), con 6 etapas: `explore` (`handoff_output: true`, mapeando `docs/brain/` si existe) -> `implement` -> `verify` (`[test_cmd, lint_cmd, compass check]`) -> `review` (`risk_tiered_review: true`, `max_retries: 1`) -> `consolidate` (actualizar `docs/brain/handoff.md` `<= 30` líneas y módulo/índice afectado) -> `risk_gate`.
- **Dado** los perfiles `odd.yaml` y `odd-no-rdd.yaml`, **entonces** sus etapas `implement` instruyen condicionalmente a actualizar `docs/brain/handoff.md` (`<= 30` líneas) cuando dicho fichero exista en el repositorio, manteniendo sus listas de etapas y comandos previas sin cambios.

---

## 4. Identificación Preliminar de Seams

1. **Seam 1 — Perfiles YAML, `WorkflowLoader` y Carga en Cascada (`tests/test_workflow_profiles.py`)**.
2. **Seam 2 — Ejecución Desacoplada en `SddPipelineOrchestrator` (`tests/test_orchestrator_workflows.py`)**.
3. **Seam 3 — Migración SQLite, `runtime_settings` y Métricas Comparables (`tests/test_workflow_metrics_and_overrides_store.py`)**.
4. **Seam 4 — Bot Telegram `/models`, `/preset`, `/workflows`, `/metrics`, `/run` (`tests/test_telegram_workflows_and_models.py`)**.
5. **Seam 5 — CLI *Thin Client* `--json` y Tablas (`tests/test_cli_workflows_and_models.py`)**.
6. **Seam 6 — ODD + RDD Proporcional al Riesgo y Handoff (`tests/test_rdd_risk_tiered_review.py`)**.
