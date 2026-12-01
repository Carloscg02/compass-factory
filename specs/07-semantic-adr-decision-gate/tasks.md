# Lista de Tareas TDD: `07-semantic-adr-decision-gate`

> Todas las tareas siguen estrictamente el ciclo `RED -> GREEN -> REFACTOR` y requieren bloque `Prueba Observada:` con salida real de consola al marcarse `[x]`.

---

- [x] **Tarea 1 — Dominio puro `decision_gate.py`, modelos y migración SQLite `pending_decision_json` (Seam 1)**
  - **Objetivo**: Añadir `SpecDecisionOutcome` y `HumanDecisionPrompt` en `core/models.py`, más `pending_decision_json: str | None = None` en `TaskRecord` y `decision_options: tuple[str, ...] = ()` en `NotificationEvent`; implementar `src/compass_factory/core/decision_gate.py` (`parse_spec_decision`, `serialize_human_decision`, `deserialize_human_decision`, `format_decision_for_notification`, `extract_decision_context_from_texts`); ampliar `ports/task_store.py` y `adapters/sqlite_store.py` con migración `PRAGMA table_info(tasks)` para `pending_decision_json`, persistencia en `AWAITING_APPROVAL` y limpieza automática a `NULL` en cualquier otra transición.
  - **Tests TDD (`RED -> GREEN`)**: Crear `tests/test_decision_gate_and_store.py` cubriendo CA-1 y CA-2 sobre SQLite real en `tmp_path`.
  - **Verificación**: `.venv/bin/pytest tests/test_decision_gate_and_store.py` + `.venv/bin/pytest` + `.venv/bin/ruff check`.
  - **Prueba Observada**:
    ```text
    $ .venv/bin/pytest tests/test_decision_gate_and_store.py && .venv/bin/ruff check
    tests/test_decision_gate_and_store.py .......                            [100%]
    7 passed in 0.06s
    All checks passed!
    ```

- [x] **Tarea 2 — Puerta Semántica de alto umbral en `SddPipelineOrchestrator` y `choose_decision_option` (Seam 2)**
  - **Objetivo**: Inyectar contexto de ADRs (`docs/brain/decisions/index.md` y `architecture.md`) y regla anti-fatiga (`PROCEED` por defecto vs `NEEDS_HUMAN_DECISION`) en `build_stage_prompt` para la etapa `spec`; pausar en `AWAITING_APPROVAL` antes de `build` cuando `parse_spec_decision` devuelva `NEEDS_HUMAN_DECISION` emitiendo `NotificationEvent` con `decision_options`; implementar `choose_decision_option(task_id, option_index, *, config=None)` y asegurar limpieza de `pending_decision_json` al avanzar a `build` en `approve_task`.
  - **Tests TDD (`RED -> GREEN`)**: Crear `tests/test_orchestrator_semantic_decision_gate.py` cubriendo CA-3 con `SqliteTaskStore` y `GitWorktreeManager` reales en `tmp_path`.
  - **Verificación**: `.venv/bin/pytest tests/test_orchestrator_semantic_decision_gate.py` + `.venv/bin/pytest` + `.venv/bin/ruff check`.
  - **Prueba Observada**:
    ```text
    $ .venv/bin/pytest tests/test_orchestrator_semantic_decision_gate.py && .venv/bin/ruff check
    tests/test_orchestrator_semantic_decision_gate.py ...                    [100%]
    3 passed in 0.26s
    All checks passed!
    ```

- [x] **Tarea 3 — Botones de 1 toque en `TelegramNotifier` y manejo de `decide:` / `/decide` en `TelegramBotService` (Seam 3)**
  - **Objetivo**: Actualizar `TelegramNotifier` (`adapters/notifiers.py`) para generar fila `1️⃣`/`2️⃣`/`3️⃣` + fila `✅ Aprobar recomendada`/`💬 Responder`/`❌ Cancelar` cuando `decision_options` no está vacío (preservando teclado de 1 fila si está vacío); añadir callback `decide:<num>:<task_id>` y comando `/decide <task_id> <num>` (y `/help`) en `core/telegram_bot.py` manteniendo la seguridad *fail-closed* de `allowed_chat_ids`.
  - **Tests TDD (`RED -> GREEN`)**: Crear `tests/test_telegram_decision_buttons.py` cubriendo CA-4 sobre `SqliteTaskStore` real.
  - **Verificación**: `.venv/bin/pytest tests/test_telegram_decision_buttons.py` + `.venv/bin/pytest` + `.venv/bin/ruff check`.
  - **Prueba Observada**:
    ```text
    $ .venv/bin/pytest tests/test_telegram_decision_buttons.py tests/test_telegram_bot_and_cli.py tests/test_telegram_client_and_notifiers.py && .venv/bin/ruff check
    tests/test_telegram_decision_buttons.py ..                               [ 15%]
    tests/test_telegram_bot_and_cli.py .......                               [ 69%]
    tests/test_telegram_client_and_notifiers.py ....                         [100%]
    13 passed in 2.68s
    All checks passed!
    ```

- [x] **Tarea 4 — Subcomando CLI `factory decide` y detalle en `factory status` (Seam 4)**
  - **Objetivo**: Añadir el subcomando thin-client `factory decide <task_id> <option_num>` en `src/compass_factory/cli.py` delegando en `orchestrator.choose_decision_option`, y renderizar la decisión pendiente (`pending_decision_json`) en `_render_task_detail` (`factory status <task_id>`).
  - **Tests TDD (`RED -> GREEN`)**: Crear `tests/test_cli_decide.py` cubriendo CA-5 con `CliRunner` sobre `factory.db` real en `tmp_path`.
  - **Verificación**: `.venv/bin/pytest` completo + `.venv/bin/ruff check` + `compass check --path .`.
  - **Prueba Observada**:
    ```text
    $ .venv/bin/pytest tests/test_cli_decide.py && .venv/bin/pytest -q && .venv/bin/ruff check && compass check --path .
    tests/test_cli_decide.py .                                               [100%]
    1 passed in 0.21s
    153 passed in 13.27s
    All checks passed!
    === COMPASS_CHECK_PASSED ===
    ```
