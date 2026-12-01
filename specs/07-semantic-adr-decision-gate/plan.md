# Plan Técnico: `07-semantic-adr-decision-gate`

- **Spec de Referencia**: [`specs/07-semantic-adr-decision-gate/spec.md`](spec.md)
- **Alineación Arquitectónica**: [`docs/brain/architecture.md`](../../docs/brain/architecture.md)
- **ADR Gate**: Verificado contra [`docs/brain/decisions/index.md`](../../docs/brain/decisions/index.md) (`ADR-0001` Arquitectura Hexagonal y `ADR-0002` Contrato `compass-harness`, FSM y `Risk Gate`). No requiere ADR nuevo: mantiene `TaskStatus` de 7 estados sin alteraciones y añade una evaluación semántica de alto umbral en el turno existente de `spec` + botones de 1 toque en el `TelegramNotifier`/`TelegramBotService` existentes.
- **UI / Frontend Gate**: `N/A` (sin interfaz web; adaptadores Telegram Bot API y CLI).

---

## 1. Arquitectura de Módulos y Fronteras

```text
src/compass_factory/
├── core/
│   ├── models.py               # + SpecDecisionOutcome, HumanDecisionPrompt,
│   │                           #   pending_decision_json en TaskRecord, decision_options en NotificationEvent
│   ├── decision_gate.py        # NUEVO: parse_spec_decision, serialize/deserialize_human_decision,
│   │                           #   format_decision_for_notification, extract_decision_context_from_texts
│   ├── orchestrator.py         # + decision_context en build_stage_prompt(spec), detección temprana
│   │                           #   en _execute_stage_loop, choose_decision_option, limpieza en approve_task
│   └── telegram_bot.py         # + callback decide:<num>:<task_id>, comando /decide <task_id> <num>, /help
├── ports/
│   └── task_store.py           # + parámetro opcional pending_decision_json en transition_task
├── adapters/
│   ├── sqlite_store.py         # + migración PRAGMA table_info(tasks) para pending_decision_json,
│   │                           #   persistencia en AWAITING_APPROVAL y limpieza NULL en otros estados
│   └── notifiers.py            # + teclado 2 filas en TelegramNotifier cuando decision_options no está vacío
└── cli.py                      # + subcomando `factory decide`, renderizado pending_decision en `_render_task_detail`
```

---

## 2. Decisiones Técnicas Detalladas

### 2.1. Calibración Anti-Fatiga en `build_stage_prompt` (`core/orchestrator.py` + `core/decision_gate.py`)
- Cuando `stage.id == "spec"` y `not stage.read_only`:
  - `_load_worktree_decision_context(worktree_path)` lee `<worktree_path>/docs/brain/decisions/index.md` y `<worktree_path>/docs/brain/architecture.md` (si existen) y llama a `extract_decision_context_from_texts(..., max_chars=2000)`.
  - `build_stage_prompt` añade las instrucciones calibradas para que `SPEC_DECISION: PROCEED` sea la regla general y `SPEC_DECISION: NEEDS_HUMAN_DECISION` se reserve estrictamente para:
    1. Conflicto con o necesidad de crear/modificar un ADR en `docs/brain/decisions/index.md`.
    2. Cambio mayor de arquitectura, dependencia nueva o cambio de dirección de producto/contrato ambiguo.
  - Incluye explícitamente: *"If the task is routine or the choice is already settled in the Discovery Brief or Previous Stage Feedback, emit `SPEC_DECISION: PROCEED`."*

### 2.2. Parser Tolerante y Fallback Seguro (`core/decision_gate.py`)
- `_SPEC_DECISION_RE = re.compile(r"SPEC_DECISION\s*:\s*(NEEDS_HUMAN_DECISION|PROCEED)", re.IGNORECASE)`.
- Solo dispara pausa si el último marcador encontrado es `NEEDS_HUMAN_DECISION` **y** al parsear el bloque (`---HUMAN_DECISION--- ... ---END_HUMAN_DECISION---`, o el texto restante tras el marcador si faltan delimitadores) se obtiene un `summary` no vacío. En caso contrario retorna `(SpecDecisionOutcome.PROCEED, None)`.
- Extrae:
  - Líneas con prefijo `ADRs:` / `Affected ADRs:` separadas por `,` o `;` (ignorando `none` / `-` / `N/A`).
  - Opciones numeradas (`^\s*(?:Opci[oó]n\s+|Option\s+)?([1-3])[).:]\s+(.+)$`), acotadas a un máximo de **3 opciones**.
  - `summary`: párrafos descriptivos en lenguaje humano sin incluir las líneas crudas de `ADRs:` ni la lista duplicada si se formatea aparte (o preservando una redacción limpia para móvil).

### 2.3. Invariante de Limpieza de `pending_decision_json` en SQLite (`adapters/sqlite_store.py`)
- En `SqliteTaskStore.initialize()`, añade `pending_decision_json TEXT` en `_SCHEMA_SQL` y migración idempotente vía `PRAGMA table_info(tasks)`.
- En `transition_task(..., pending_decision_json: str | None = None)`:
  ```python
  if target_status == TaskStatus.AWAITING_APPROVAL:
      next_pending = (
          pending_decision_json
          if pending_decision_json is not None
          else existing.pending_decision_json
      )
  else:
      next_pending = None
  ```
  Esto garantiza que ninguna transición de salida (`QUEUED` tras `choose_decision_option`/`approve_task`/`feedback_task`, o `COMPLETED`/`CANCELLED`/`FAILED`) pueda dejar una decisión pendiente colgada.

### 2.4. Interacción Orquestador + Telegram + CLI
- **En `SddPipelineOrchestrator._run_agent_stage` / `_execute_stage_loop`**:
  - `_run_agent_stage` devuelve `(outcome, next_feedback, paused_task, pending_decision)` o expone un helper limpio para evitar romper firmas de tests externos; mejor aún: mantener `_run_agent_stage` compatible y pasar una variable local `pending_decision: HumanDecisionPrompt | None` devuelta solo por un helper interno o extraída limpiamente en el bucle cuando `stage.id == "spec" and not stage.read_only`. Así cualquier caller/test previo que invoque `_run_agent_stage` directamente conserva la tupla de 3 elementos sin romperse.
- **Límite de 64 bytes en Telegram `callback_data`**:
  - Formato `decide:<1|2|3>:<task_id>` -> con `task-<10 hex>` ocupa `8 + 15 = 23` bytes UTF-8 (muy por debajo de 64 bytes).
- **Retrocompatibilidad con Spec 05 (`TelegramNotifier`)**:
  - `NotificationEvent` mantiene `decision_options: tuple[str, ...] = ()` como último campo opcional.
  - Solo cuando `event.decision_options` no está vacío se genera la fila 1 (`1️⃣ Opción 1`, etc.) + fila 2 (`✅ Aprobar recomendada`, `💬 Responder`, `❌ Cancelar`). Cuando `decision_options` es `()`, el teclado es idéntico al de Spec 05.
- **Dependencias**: `pyproject.toml` permanece intacto (**0 nuevas dependencias externas**).

---

## 3. Seams Bajo Prueba (Estrategia TDD)

1. **`tests/test_decision_gate_and_store.py`** (Seam 1):
   - Parsing `PROCEED`, sin marcador, `NEEDS_HUMAN_DECISION` con bloque completo, fallback sin delimitadores, `NEEDS_HUMAN_DECISION` vacío -> `PROCEED`, extracción de `ADRs` y máximo 3 opciones, serialización/deserialización, formato de notificación y recorte `extract_decision_context_from_texts`.
   - Migración SQLite desde esquema Spec 06 sin `pending_decision_json`, persistencia en `AWAITING_APPROVAL` y limpieza automática a `NULL` al salir hacia `QUEUED`/`COMPLETED`/`CANCELLED`.
2. **`tests/test_orchestrator_semantic_decision_gate.py`** (Seam 2):
   - `SqliteTaskStore` y `GitWorktreeManager` reales en `tmp_path`:
     - `spec` con `PROCEED` (o sin marcador) pasa a `build` sin pausar (comprueba además que `decision_context` con ADRs se inyectó en el prompt de `spec`).
     - `spec` con `NEEDS_HUMAN_DECISION` pausa en `AWAITING_APPROVAL` antes de `build` con `pending_decision_json`, `step_run` `"semantic_decision_gate"` y `NotificationEvent.decision_options`.
     - `choose_decision_option(task_id, 2)` reencola en `spec` con el texto de la opción 2 inyectado, limpia `pending_decision_json` y completa tras `spec` -> `PROCEED` -> `build`.
     - `approve_task` sobre una tarea en decisión pendiente avanza directo a `build`, limpia `pending_decision_json` y completa.
3. **`tests/test_telegram_decision_buttons.py`** (Seam 3):
   - `TelegramNotifier`: valida botones de 2 filas cuando `decision_options` tiene 2/3 opciones y teclado clásico de 1 fila cuando `decision_options == ()`.
   - `TelegramBotService` con `SqliteTaskStore` real: callback `decide:2:<task_id>`, comando `/decide <task_id> 1`, rechazo ante opción fuera de rango o `chat_id` no autorizado, y `/help`.
4. **`tests/test_cli_decide.py`** (Seam 4):
   - `CliRunner` sobre `factory.db` real en `tmp_path`: `factory decide <task_id> 2 --json` (exit 0), error ante índice inválido (exit 1), y `factory status <task_id>` renderizando la decisión pendiente.
