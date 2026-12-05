# Módulo Vertical: `semantic-adr-decision-gate` (`Spec 07`)

> **Spec de referencia**: [`specs/07-semantic-adr-decision-gate/spec.md`](../../../specs/07-semantic-adr-decision-gate/spec.md)  
> **Estado**: Implementado, verificado (`153 passed` totales) y auditado (`VERDICT: APPROVED`).

---

## 1. Capacidad Funcional
Puerta Semántica de Alto Umbral (*Semantic / ADR Decision Gate*) integrada en la etapa `spec` (0 turnos LLM extra): inyecta un extracto compacto de `docs/brain/decisions/index.md` y `docs/brain/architecture.md` con política anti-fatiga *default-PROCEED* para que las tareas rutinarias avancen directamente a `build`, pausando en `AWAITING_APPROVAL` únicamente cuando existe riesgo real de contradecir un ADR, alterar fronteras arquitectónicas o tomar una decisión estratégica/producto significativa sin consultar — presentando la duda en lenguaje humano con botones de 1 toque en Telegram (`1️⃣`, `2️⃣`, `3️⃣`, `✅ Aprobar recomendada`, `💬 Responder`, `❌ Cancelar`) y comando espejo `factory decide`.

---

## 2. Corte Vertical (Dominio → Puertos → Adaptadores → CLI)

1. **Dominio puro (`src/compass_factory/core/`)**:
   - [`models.py`](../../../src/compass_factory/core/models.py): añade `SpecDecisionOutcome` (`PROCEED`, `NEEDS_HUMAN_DECISION`), `HumanDecisionPrompt`, `pending_decision_json: str | None = None` en `TaskRecord` y `decision_options: tuple[str, ...] = ()` en `NotificationEvent`.
   - [`decision_gate.py`](../../../src/compass_factory/core/decision_gate.py): lógica pura sin I/O con `parse_spec_decision` (*default-PROCEED* y extracción tolerante de ADRs + resumen + hasta 3 opciones), `serialize_human_decision`, `deserialize_human_decision`, `format_decision_for_notification` y `extract_decision_context_from_texts`.
   - [`orchestrator.py`](../../../src/compass_factory/core/orchestrator.py): añade `_load_worktree_decision_context`, inyección calibrada en `build_stage_prompt` para `spec`, pausa temprana en `_execute_stage_loop` con `step_run(runner="semantic_decision_gate", status="awaiting_decision")`, `choose_decision_option(task_id, option_index)` y limpieza de `pending_decision_json` al aprobar/avanzar a `build`.
   - [`telegram_bot.py`](../../../src/compass_factory/core/telegram_bot.py): añade callback `decide:<num>:<task_id>` y comando `/decide <task_id> <num>` (y `/help`) bajo la whitelist *fail-closed* `allowed_chat_ids`.
2. **Puertos (`src/compass_factory/ports/`)**:
   - [`task_store.py`](../../../src/compass_factory/ports/task_store.py): parámetro opcional `pending_decision_json: str | None = None` en `transition_task`.
3. **Adaptadores (`src/compass_factory/adapters/`)**:
   - [`sqlite_store.py`](../../../src/compass_factory/adapters/sqlite_store.py): migración idempotente `PRAGMA table_info(tasks)` para `pending_decision_json TEXT`, persistencia en `AWAITING_APPROVAL` y limpieza automática a `NULL` al salir hacia cualquier otro estado.
   - [`notifiers.py`](../../../src/compass_factory/adapters/notifiers.py): `TelegramNotifier` construye teclado inline de 2 filas (`1️⃣`/`2️⃣`/`3️⃣` + `✅ Aprobar recomendada`/`💬 Responder`/`❌ Cancelar`) cuando `decision_options` tiene opciones, conservando el teclado de 1 fila cuando está vacío.
4. **Adaptador de entrada CLI (`src/compass_factory/cli.py`)**:
   - [`cli.py`](../../../src/compass_factory/cli.py): añade subcomando thin-client `factory decide <task_id> <option_num>` y muestra la decisión pendiente (`pending_decision`) en `_render_task_detail` (`factory status <task_id>`).

---

## 3. Suite de Pruebas (`tests/`)
- `tests/test_decision_gate_and_store.py` (dominio puro `decision_gate.py`, *default-PROCEED*, migración `pending_decision_json` desde Spec 06 y limpieza automática a `NULL`).
- `tests/test_orchestrator_semantic_decision_gate.py` (inyección de contexto ADR en `spec`, flujo directo `PROCEED -> build`, pausa `NEEDS_HUMAN_DECISION`, `choose_decision_option` y `approve_task -> build`).
- `tests/test_telegram_decision_buttons.py` (`TelegramNotifier` 2 filas vs 1 fila legacy, `TelegramBotService` `decide:` y `/decide` con whitelist *fail-closed*).
- `tests/test_cli_decide.py` (`factory decide` exit 0/1 y `factory status` renderizando decisión pendiente).
