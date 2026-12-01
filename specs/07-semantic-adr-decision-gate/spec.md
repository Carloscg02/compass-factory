# Especificación (Spec): `07-semantic-adr-decision-gate`

- **ID de Feature**: `07-semantic-adr-decision-gate`
- **Estado**: Aprobado para implementación TDD (Fase 2+ — Puerta Semántica de Decisiones Clave y ADRs en etapa `spec`)
- **Objetivo**: Dotar al flujo SDD de `compass-factory` de una **Puerta Semántica de Alto Umbral (*Semantic / ADR Decision Gate*)** ejecutada dentro de la propia etapa `spec` (**0 turnos LLM extra**) para detectar cuando una tarea corre riesgo real de contradecir un ADR, romper una frontera de arquitectura o tomar una decisión de producto/diseño significativa sin consultar al humano — pausando antes de gastar tokens en `build` y preguntando en lenguaje humano claro por Telegram con botones de 1 toque (`1️⃣`, `2️⃣`, `3️⃣`, `✅ Aprobar recomendada`, `💬 Responder`, `❌ Cancelar`), mientras mantiene el comportamiento autónomo sin interrupciones (*default-PROCEED*) en la gran mayoría de tareas rutinarias y conserva intacto el `Risk Gate` determinista final.

---

## 1. Alcance Funcional (Qué vamos a construir)

1. **Principio Anti-Fatiga (*Default-PROCEED / High-Threshold Escalation*)**:
   - En la mayoría de tareas rutinarias (bugfixes, tests, utilidades, refactors dentro de los patrones existentes o decisiones ya resueltas en `context_brief`/`feedback`), el gate **NO debe saltar**: la etapa `spec` emite `SPEC_DECISION: PROCEED` (o no incluye marcador alguno) y el flujo continúa autónomamente hacia `build` con **0 turnos LLM extra**.
   - Únicamente debe emitir `SPEC_DECISION: NEEDS_HUMAN_DECISION` cuando exista riesgo real de tomar una decisión significativa sin consultar:
     1. Contradice, modifica o exige un nuevo ADR en `docs/brain/decisions/index.md`.
     2. Introduce una dependencia externa nueva, cambia persistencia/protocolos/seguridad o altera fronteras de `docs/brain/architecture.md`.
     3. Presenta ambigüedad relevante de producto/UX o múltiples enfoques con trade-offs irreversibles no resueltos en el `context_brief` ni en feedback humano previo.
   - Si el modelo omite `SPEC_DECISION`, el parser aplica *default-PROCEED* (la red de seguridad determinista de `RiskGate` al final sigue actuando siempre).

2. **Modelos, Dominio Puro de Decisión y Persistencia (`core/models.py`, `core/decision_gate.py`, `ports/task_store.py`, `adapters/sqlite_store.py`)**:
   - **Nuevos modelos en `core/models.py`**:
     - `SpecDecisionOutcome(StrEnum)`: `PROCEED = "PROCEED"`, `NEEDS_HUMAN_DECISION = "NEEDS_HUMAN_DECISION"`.
     - `HumanDecisionPrompt(frozen=True, slots=True)`: `summary: str`, `affected_adrs: tuple[str, ...] = ()`, `options: tuple[str, ...] = ()`, `raw_block: str = ""`.
     - `TaskRecord`: añadir `pending_decision_json: str | None = None` al final (preservando compatibilidad posicional).
     - `NotificationEvent`: añadir `decision_options: tuple[str, ...] = ()` al final.
   - **Módulo de dominio puro `core/decision_gate.py` (sin I/O)**:
     - `parse_spec_decision(output: str) -> tuple[SpecDecisionOutcome, HumanDecisionPrompt | None]`:
       - Busca la última aparición explícita de `SPEC_DECISION: (NEEDS_HUMAN_DECISION|PROCEED)` (insensible a mayúsculas).
       - Si es `PROCEED` o no aparece marcador → retorna `(SpecDecisionOutcome.PROCEED, None)`.
       - Si es `NEEDS_HUMAN_DECISION` → extrae el contenido entre `---HUMAN_DECISION---` y `---END_HUMAN_DECISION---` (o el texto posterior si faltan los delimitadores), parseando `ADRs:` / `Affected ADRs:`, el resumen en lenguaje humano (`summary`) y hasta **3 opciones numeradas** (`1. ...`, `2. ...`, `3. ...`). Si tras `NEEDS_HUMAN_DECISION` no existe texto útil alguno, hace fallback seguro a `PROCEED` para no bloquear con un prompt vacío.
     - `serialize_human_decision(decision: HumanDecisionPrompt) -> str` y `deserialize_human_decision(raw_json: str) -> HumanDecisionPrompt`.
     - `format_decision_for_notification(decision: HumanDecisionPrompt) -> str`: genera un mensaje claro para móvil en lenguaje humano (ADRs afectados si existen, resumen y lista numerada de opciones).
     - `extract_decision_context_from_texts(decisions_index_md: str | None, architecture_md: str | None = None, *, max_chars: int = 2000) -> str | None`: construye un extracto compacto con los ADRs y reglas clave de arquitectura respetando `max_chars`.
   - **Migración SQLite y Limpieza Automática (`ports/task_store.py`, `adapters/sqlite_store.py`)**:
     - `TaskStorePort.transition_task` acepta argumento opcional `pending_decision_json: str | None = None`.
     - `SqliteTaskStore.initialize()` añade `pending_decision_json TEXT` en `_SCHEMA_SQL` y realiza migración idempotente vía `PRAGMA table_info(tasks)` para bases de datos previas de Specs 01–06.
     - **Invariante de limpieza automática en `transition_task`**:
       - Si `target_status == TaskStatus.AWAITING_APPROVAL` y se recibe `pending_decision_json`, lo persiste (o preserva el existente si es `None`).
       - En cualquier transición hacia otro estado (`QUEUED`, `RUNNING`, `PAUSED_COOLDOWN`, `COMPLETED`, `FAILED`, `CANCELLED`), **limpia automáticamente `pending_decision_json = NULL`** para evitar decisiones fantasma en etapas posteriores.

3. **Integración en `SddPipelineOrchestrator` (`core/orchestrator.py`)**:
   - **Lectura de contexto de decisiones en el worktree (`_load_worktree_decision_context`)**:
     - Al preparar el prompt para `stage.id == "spec"`, lee de forma segura (best-effort) `<worktree_path>/docs/brain/decisions/index.md` y `<worktree_path>/docs/brain/architecture.md` pasándolos por `extract_decision_context_from_texts`.
   - **Prompt de `spec` (`build_stage_prompt(..., decision_context: str | None = None)`)**:
     - Cuando `stage.id == "spec"` y `not stage.read_only`, instruye explícitamente la regla de alto umbral (`SPEC_DECISION: PROCEED` por defecto en tareas rutinarias; `SPEC_DECISION: NEEDS_HUMAN_DECISION` + bloque `---HUMAN_DECISION---` **únicamente** ante decisiones clave de arquitectura/ADRs/producto no resueltas todavía en `context_brief` o `feedback`) e incluye `decision_context` si existe.
   - **Pausa temprana tras `spec` (`_execute_stage_loop`)**:
     - Cuando `stage.id == "spec"` (`not stage.read_only`) completa con `RunStatus.SUCCESS` y `next_stage is not None`, evalúa `parse_spec_decision(result.output)`:
       - Si es `NEEDS_HUMAN_DECISION` con `HumanDecisionPrompt`:
         - Registra `step_run(stage_id="spec", runner="semantic_decision_gate", status="awaiting_decision", summary=...)`.
         - Realiza `commit_changes` (si `auto_commit`).
         - Transiciona a `TaskStatus.AWAITING_APPROVAL` (`current_stage="spec"`, `pending_decision_json=serialize_human_decision(decision)`).
         - Emite `NotificationEvent("task_awaiting_approval", ..., message=format_decision_for_notification(decision), decision_options=decision.options)` y pausa **antes** de entrar a `build`.
   - **Resolución humana (`choose_decision_option` y `approve_task`)**:
     - **`choose_decision_option(task_id: str, option_index: int, *, config: FactoryConfig | None = None) -> TaskRecord`**:
       - Valida que la tarea exista, esté en `TaskStatus.AWAITING_APPROVAL`, tenga `pending_decision_json` válido y que `1 <= option_index <= len(decision.options)` (si falta decisión pendiente o el índice está fuera de rango, lanza `ValueError`).
       - Delega en `feedback_task(task_id, f"Human decision selected (Option {option_index}): {chosen_text}", target_stage=task.current_stage, config=config)` — lo cual registra el `step_run` humano, limpia automáticamente `pending_decision_json`, reencola en `spec` (`QUEUED`) e inyecta la decisión elegida al re-ejecutar `spec`.
     - **`approve_task`**:
       - Cuando una tarea en `AWAITING_APPROVAL` tras `spec` (con o sin `pending_decision_json`) se aprueba sin elegir otra opción, `next_stage` avanza a `build` en `QUEUED` (aceptando la opción recomendada de la spec sin repetir `spec`) y `transition_task` limpia `pending_decision_json = NULL`.

4. **Notificaciones con Botones de 1 Toque, Bot Telegram y CLI (`adapters/notifiers.py`, `core/telegram_bot.py`, `cli.py`)**:
   - **`TelegramNotifier` (`adapters/notifiers.py`)**:
     - Cuando `event.event_type == "task_awaiting_approval"`:
       - Si `event.decision_options` tiene opciones (hasta 3), construye teclado de **2 filas**:
         - Fila 1: `1️⃣ Opción 1` (`decide:1:<task_id>`), `2️⃣ Opción 2` (`decide:2:<task_id>`), `3️⃣ Opción 3` (`decide:3:<task_id>`) (tantos botones como opciones tenga `event.decision_options`, cada `callback_data` <= 24 bytes << 64 bytes límite).
         - Fila 2: `✅ Aprobar recomendada` (`approve:<task_id>`), `💬 Responder` (`feedback:<task_id>`), `❌ Cancelar` (`cancel:<task_id>`).
       - Si `event.decision_options` está vacío, mantiene intacto el teclado de 1 fila existente (`✅ Aprobar`, `💬 Feedback`, `❌ Cancelar`).
   - **`TelegramBotService` (`core/telegram_bot.py`)**:
     - Soporta callback `decide:<num>:<task_id>`: parsea `<num>` entero, invoca `orchestrator.choose_decision_option(task_id, num, config=cfg)`, responde `answer_callback_query` y confirma en el chat.
     - Soporta comando `/decide <task_id> <num>` y lo documenta en `/help`.
   - **CLI (`cli.py` — Thin Client)**:
     - Nuevo subcomando `factory decide <task_id> <option_num> [--repo <path>] [--global-config <path>] [--db <path>] [--events-file <path>] [--json]` que delega en `orchestrator.choose_decision_option`.
     - `_render_task_detail` (`factory status <task_id>`) muestra un resumen legible de `pending_decision` cuando `task.pending_decision_json` está presente.

---

## 2. Fuera de Alcance (Qué NO entra en esta Spec)

- Segundo turno de LLM auditor separado por cada `spec` (esta Spec usa coste 0 extra dentro del turno existente de `spec`).
- Contenedores Docker efímeros por tarea (`DockerAgentRunner`, `Fase 3`).

---

## 3. Criterios de Aceptación (Requisitos para TDD)

- **CA-1 (Dominio Puro `decision_gate.py`: *Default-PROCEED*, Parsing y Contexto)**:
  - `parse_spec_decision` retorna `(PROCEED, None)` cuando el texto dice `SPEC_DECISION: PROCEED`, no contiene marcador, o contiene `NEEDS_HUMAN_DECISION` sin contenido útil.
  - Cuando contiene `SPEC_DECISION: NEEDS_HUMAN_DECISION` con bloque `---HUMAN_DECISION--- ... ---END_HUMAN_DECISION---` (y también sin delimitadores), extrae `summary`, `affected_adrs` y hasta 3 `options`.
  - `serialize_human_decision`/`deserialize_human_decision`, `format_decision_for_notification` y `extract_decision_context_from_texts` (acotando por `max_chars`) funcionan sin I/O.
- **CA-2 (Migración SQLite y Limpieza Automática de `pending_decision_json`)**:
  - `SqliteTaskStore.initialize()` migra bases de datos previas añadiendo `pending_decision_json TEXT`.
  - `transition_task` persiste `pending_decision_json` en `AWAITING_APPROVAL` y lo limpia automáticamente a `NULL` en transiciones posteriores (`QUEUED`, `RUNNING`, `COMPLETED`, `FAILED`, `CANCELLED`).
- **CA-3 (Orquestador: Alto Umbral, Pausa Temprana, `choose_decision_option` y `approve_task`)**:
  - `spec` con `SPEC_DECISION: PROCEED` o sin marcador continúa directamente hacia `build` sin pausar.
  - `spec` con `SPEC_DECISION: NEEDS_HUMAN_DECISION` pausa en `AWAITING_APPROVAL` antes de `build` guardando `pending_decision_json`, registrando `step_run(runner="semantic_decision_gate")` y emitiendo `NotificationEvent` con `decision_options`.
  - `choose_decision_option(task_id, 2)` valida rango, reencola en `spec` inyectando la opción elegida y limpia `pending_decision_json`; al re-ejecutar `spec` con `PROCEED`, la tarea avanza y completa.
  - `approve_task` sobre una tarea con `pending_decision_json` avanza directamente a `build` y limpia `pending_decision_json`.
- **CA-4 (`TelegramNotifier` y `TelegramBotService` para Decisiones de 1 Toque)**:
  - `TelegramNotifier` genera 2 filas de botones (`1️⃣`/`2️⃣`/`3️⃣` + `✅ Aprobar recomendada`/`💬 Responder`/`❌ Cancelar`) cuando `decision_options` no está vacío, y conserva el teclado simple de 1 fila cuando está vacío.
  - `TelegramBotService` procesa callbacks `decide:<num>:<task_id>` y comando `/decide <task_id> <num>` respetando `allowed_chat_ids`, informando errores claros si `<num>` es inválido o no hay decisión pendiente.
- **CA-5 (CLI `factory decide` y `factory status`)**:
  - `factory decide <task_id> <option_num> --json` reencola con código `0` y devuelve código `1` ante opciones fuera de rango o tareas sin decisión pendiente.
  - `factory status <task_id>` muestra la decisión pendiente cuando `pending_decision_json` está presente.

---

## 4. Identificación Preliminar de Seams

1. **Seam 1 (Dominio puro `decision_gate.py` + Migración SQLite `pending_decision_json`)**: `tests/test_decision_gate_and_store.py` sobre dominio puro + `SqliteTaskStore` real en `tmp_path` (incluyendo migración desde esquema Spec 06).
2. **Seam 2 (`SddPipelineOrchestrator`: Alto Umbral, Pausa Temprana, `choose_decision_option` y `approve_task`)**: `tests/test_orchestrator_semantic_decision_gate.py` con `SqliteTaskStore` y `GitWorktreeManager` reales en `tmp_path`.
3. **Seam 3 (`TelegramNotifier` + `TelegramBotService`: botones `1️⃣/2️⃣/3️⃣`, `decide:` y `/decide`)**: `tests/test_telegram_decision_buttons.py` con `SqliteTaskStore` real y `FakeTelegramClient`.
4. **Seam 4 (CLI `factory decide` y `factory status`)**: `tests/test_cli_decide.py` invocando `CliRunner` sobre `factory.db` real en `tmp_path`.
