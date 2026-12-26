# Plan Técnico · 45 · Revisión legible en la PWA (`ThreadTab`)

## 1. Alineación con Arquitectura y ADRs
- **Arquitectura Hexagonal (`docs/brain/architecture.md`)**:
  - `core/models.py`: modelos puros (`StepRunInput`, `StepRunRecord`, `StepRunOutput` opcional) y helper puro de detección de recorte histórico (`is_legacy_truncated_summary`).
  - `ports/task_store.py`: contrato `get_step_run_output(task_id: str, step_id: int) -> StepRunOutput | None`.
  - `adapters/sqlite_store.py`: tabla `step_run_outputs` con `ON DELETE CASCADE`, migración idempotente de columna `handoff_text TEXT` en `step_runs`, inserción atómica en `record_step_run`, metadatos ligeros en `list_step_runs` (`LEFT JOIN` o subquery por `step_id` leyendo solo `char_count`, nunca `output_text`) y lectura puntual en `get_step_run_output`.
  - `core/orchestrator.py`: separación explícita entre `summary` (<= 400 o resumen de auditoría), `handoff_text` (<= 3.000 solo en `handoff_output=True`) y `full_output` (íntegro para etapas de agente y de comandos); `_latest_handoff_summary` lee `step.handoff_text or step.summary`.
  - `adapters/web_api.py`: endpoint `GET /api/tasks/{task_id}/steps/{step_id}/output` (solo lectura, autenticado, `404` si no existe) y serialización de `has_full_output`, `output_char_count`, `summary_truncated` en `step_runs` (ocultando `handoff_text` o manteniéndolo fuera de la vista si no se necesita en UI).
- **ADR Gate**: Compatible con ADRs `0001`, `0002`, `0003` y `0004`. Cero dependencias nuevas.
- **UI / Frontend Gate (`docs/brain/design.md`)**:
  - `e2e_cmd` (`npm --prefix web run test:e2e`) y `check:tokens` ya están configurados en `docs/brain/architecture.md`.
  - Cumplimiento estricto de `precision-light`/dark, tokens CSS (`tokens.css`), Anti-Carditis (sin tarjetas anidadas ni pills pastel) y targets táctiles `>= 44px`.

## 2. Diseño Frontend (`web/`)
1. **Markdown**: `ThreadTab` usa el `Prose` del chat sin cambiarlo y añade `wrap-anywhere` alrededor. La salida de comandos se muestra en un bloque de consola.
2. **API y Hook bajo demanda**:
   - `web/src/api/types.ts`: añadir `has_full_output?: boolean`, `output_char_count?: number | null`, `summary_truncated?: boolean` en `StepRunRecord`, e interfaz `StepRunOutputResponse`.
   - `web/src/api/endpoints.ts` + `keys.ts`: `getStepRunOutput(taskId, stepId)` -> `GET /api/tasks/${taskId}/steps/${stepId}/output`.
   - `web/src/hooks/useTaskDetail.ts`: hook `useStepRunOutput(taskId, stepId, enabled)` con `enabled` controlado para no pedir el detalle hasta que el usuario lo abra.
3. **Interacción en `ThreadTab.tsx`**:
   - Cada fila muestra `run.summary` renderizado con `<Prose>` (compacto y legible en móvil).
   - `task.context_brief` y `review` (en discrepancia de aceptación) también se renderizan con `<Prose>`.
   - Si `run.has_full_output`: mostrar un control discreto (`Disclosure` `"Ver detalle completo"` o apertura en `Sheet` / región expandible con target `>= 44px`) que dispara `useStepRunOutput` solo al abrirse, cubriendo los 4 estados (`Loading`, `Empty`, `Error` con botón `Reintentar` y `Populated` renderizado con `<Prose>`).
   - Si `!run.has_full_output && run.summary_truncated`: mostrar una línea de aviso discreta (`text-meta text-signal-attention` o `text-text-muted` con `SignalGlyph` / texto claro) indicando que es un registro histórico recortado cuya salida completa no se conservó.

## 3. Estrategia de Verificación
- Backend: `pytest tests/test_step_output_detail.py` + suite completa `pytest` + `ruff check`.
- Frontend unit/integration: `npm --prefix web run test` (`web/tests/unit/ThreadTab.test.tsx`).
- Frontend static + tokens: `npm --prefix web run typecheck && npm --prefix web run lint && npm --prefix web run check:tokens`.
- E2E / Visual Check (*Agent Eyes*): `npm --prefix web run test:e2e` (`web/tests/e2e/thread-summary.spec.ts` en `375x812` y `1280x800`).
- Harness: `compass check`.
