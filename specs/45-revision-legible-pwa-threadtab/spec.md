# 45 · Revisión legible en la PWA (`ThreadTab`)

**Backlog Item**: `bl-997ca7b1ee` (`revision-legible-pwa-threadtab`)  
**Resultado esperado**: Ver de forma legible todas las salidas de cualquier etapa de la fábrica en la PWA (`ThreadTab`), sin que se corten.

---

## 1. Contexto y Problema

Actualmente, `SddPipelineOrchestrator` y `ThreadTab.tsx` acoplan tres responsabilidades distintas en un único campo `step_runs.summary`:

1. **Resumen móvil / vista de hilo (`summary`)**: texto mostrado en cada fila de `ThreadTab` (y reutilizado en Telegram, `approval_summary` y Q&A `/ask`).
2. **Instrucciones de relevo para el Builder (`handoff_output`)**: el orquestador usa `summary_limit = 3000 if stage.handoff_output else 400` y `_latest_handoff_summary()` lee `step.summary` para inyectarlo en `build_stage_prompt`.
3. **Detalle completo consultable**: hoy se descarta tras truncar a 400 o 3.000 caracteres (o al sustituirlo por `review_summary(report)` en auditorías estructuradas y `Executed N command(s)` en etapas de comandos).

Además, `ThreadTab.tsx` renderiza `run.summary` y `task.context_brief` como texto plano (`<p>` / `whitespace-pre-wrap`), sin formato Markdown, mientras `web/src/features/chat/Prose.tsx` ya dispone de renderizado Markdown seguro (`react-markdown`) conforme a los tokens de `docs/brain/design.md`.

---

## 2. Diseño Funcional y Separación de Responsabilidades

1. **Tres capas diferenciadas por etapa**:
   - **Resumen móvil (`step_runs.summary`)**: compacto y escaneable en móvil (`<= 400` caracteres en salidas de agente no estructuradas, resumen estructurado en auditorías, o línea breve en etapas de comandos).
   - **Instrucciones para el Builder (`step_runs.handoff_text`)**: columna dedicada en `step_runs` (migración idempotente `ALTER TABLE`), poblada únicamente en etapas con `handoff_output=true` y acotada al presupuesto existente (`<= 3.000` caracteres). `_latest_handoff_summary()` lee `step.handoff_text or step.summary` para mantener compatibilidad con tareas históricas sin ampliar el contexto del Builder.
   - **Detalle completo consultable (`step_run_outputs`)**: tabla dedicada `step_run_outputs(step_id INTEGER PRIMARY KEY REFERENCES step_runs(id) ON DELETE CASCADE, output_text TEXT NOT NULL, char_count INTEGER NOT NULL)` en `SqliteTaskStore` que almacena la salida íntegra sin recortes a 400/3.000 caracteres para cualquier etapa con salida (agente —incluido `spec`, `explore`, `build`, `audit`, `consolidate` y fallos— y comandos `check`). **Nunca** se inyecta en `build_stage_prompt` ni en `ask_task_question`.
2. **Carga bajo demanda y 0 tokens adicionales**:
   - `GET /api/tasks/{task_id}` mantiene su payload ligero: cada `StepRunRecord` serializa metadatos `has_full_output: bool`, `output_char_count: int | null` y `summary_truncated: bool` (sin incrustar el cuerpo completo en la lista).
   - `GET /api/tasks/{task_id}/steps/{step_id}/output` (solo lectura, protegido por `_authenticate`) devuelve el texto completo (`{ step_id, stage_id, output, char_count }`) únicamente cuando el operador abre el detalle.
   - Abrir o leer el detalle nunca muta la tarea ni modifica `handoff_text`, `feedback`, `context_brief` ni el prompt del siguiente turno.
3. **Detección e indicación de recortes históricos**:
   - Para filas creadas antes de esta spec (sin entrada en `step_run_outputs`) cuyo `summary` termina en `"..."` con longitud en los umbrales históricos de truncado (`403` o `3003` caracteres, es decir `400 + "..."` o `3000 + "..."`), el backend marca `has_full_output: false` y `summary_truncated: true`.
   - `ThreadTab` muestra un aviso discreto (usando tokens del sistema, sin tarjetas ni pills SaaS) explicando que se trata de un registro histórico recortado sin salida completa conservada.
   - Los pasos cortos cuya salida cabe entera en `summary` (`has_full_output: false`, `summary_truncated: false`) no muestran aviso histórico ni botón redundante.
4. **Renderizado Markdown legible en móvil (`ThreadTab`)**:
   - Reutilizar un componente Markdown compartido (`Prose` del chat, sin cambiar su aspecto allí) basado en `react-markdown` (sin añadir dependencias nuevas).
   - Renderizar con formato seguro (encabezados, listas, énfasis, citas, código inline, bloques `<pre>` con `overflow-x-auto`, enlaces internos/externos seguros y bloqueo de imágenes externas) en `run.summary`, `task.context_brief`, `review` en discrepancias de aceptación y el detalle completo bajo demanda.
   - Mantener `wrap-anywhere` / `break-words` para que cadenas largas sin espacios (p. ej. `revision=a1b2c3d4...`) no produzcan overflow horizontal en `375px`.
   - El detalle completo se consulta bajo demanda desde cada fila de etapa (con estados `Loading`, `Error` + `Reintentar`, `Empty` y `Populated`), respetando el contrato Anti-Carditis y tokens de `docs/brain/design.md`.

---

## 3. Contrato de Criterios Observables

| ID | Criterio | Vehículo | Objetivo | Esencial |
|---|---|---|---|---|
| CA-1 | Cualquier etapa con salida larga (> 3.000 caracteres, incluidos `spec`, `explore`, `build`, auditorías estructuradas, fallos de agente y etapas de comandos) persiste su salida completa en `step_run_outputs` y `GET /api/tasks/{task_id}/steps/{step_id}/output` devuelve íntegro un criterio situado al final de dicha salida sin recorte. | `new-seam-test` | `tests/test_step_output_detail.py` | sí |
| CA-2 | El orquestador separa el resumen móvil compacto (`summary <= 400` caracteres o resumen estructurado), las instrucciones de relevo al Builder (`handoff_text <= 3.000` caracteres solo en etapas `handoff_output` con fallback histórico) y el detalle completo consultable (`step_run_outputs`). | `new-seam-test` | `tests/test_step_output_detail.py` | sí |
| CA-3 | Consultar el detalle completo vía `GET /api/tasks/{task_id}/steps/{step_id}/output` es de solo lectura y no añade ningún carácter ni token al prompt del siguiente turno del Builder, del Auditor ni de `/ask`. | `new-seam-test` | `tests/test_step_output_detail.py` | sí |
| CA-4 | Los registros históricos sin salida completa cuyo `summary` termina en recorte histórico (400 o 3.000 caracteres + `"..."`) se marcan con `summary_truncated=true` y `has_full_output=false` en `GET /api/tasks/{task_id}`, y `ThreadTab` muestra un aviso legible de recorte histórico; los registros cortos no recortados omiten aviso y botón redundante. | `new-seam-test` | `web/tests/unit/ThreadTab.test.tsx` | sí |
| CA-5 | `ThreadTab` renderiza Markdown seguro en resúmenes de etapa, `context_brief` y detalle completo bajo demanda (separando el resumen visible en la fila del detalle desplegable/consultable con estados `Loading`, `Empty`, `Error` con `Reintentar` y `Populated`) sin desbordar palabras largas sin espacios. | `new-seam-test` | `web/tests/unit/ThreadTab.test.tsx` | sí |
| CA-6 | En móvil (`375x812`) y escritorio (`1280x800`), `ThreadTab` con Markdown, detalle completo de una salida larga con criterio al final y aviso de recorte histórico cumple `0` overflow horizontal, `0` errores de consola, targets táctiles `>= 44px` y tokens estrictos sin colores hardcodeados. | `visual-check` | `web/tests/e2e/thread-summary.spec.ts` | sí |
| CA-7 | La comprobación E2E existente de resumen sin espacios en Hilo sigue pasando sin regresión tras activar el renderizado Markdown. | `existing-test` | `web/tests/e2e/thread-summary.spec.ts` | no |

```contrato
version: 2
resultado: Veré de forma legible todas las salidas de cualquier etapa de la fabrica, sin que se corten.
criterios:
  - id: CA-1
    texto: Cualquier etapa con salida larga (> 3.000 caracteres, incluidos spec, explore, build, auditorías estructuradas, fallos de agente y etapas de comandos) persiste su salida completa en step_run_outputs y GET /api/tasks/{task_id}/steps/{step_id}/output devuelve íntegro un criterio situado al final de dicha salida sin recorte.
    prueba: new-seam-test
    objetivo: tests/test_step_output_detail.py
    esencial: sí
  - id: CA-2
    texto: El orquestador separa el resumen móvil compacto (summary <= 400 caracteres o resumen estructurado), las instrucciones de relevo al Builder (handoff_text <= 3.000 caracteres solo en etapas handoff_output con fallback histórico) y el detalle completo consultable (step_run_outputs).
    prueba: new-seam-test
    objetivo: tests/test_step_output_detail.py
    esencial: sí
  - id: CA-3
    texto: Consultar el detalle completo vía GET /api/tasks/{task_id}/steps/{step_id}/output es de solo lectura y no añade ningún carácter ni token al prompt del siguiente turno del Builder, del Auditor ni de /ask.
    prueba: new-seam-test
    objetivo: tests/test_step_output_detail.py
    esencial: sí
  - id: CA-4
    texto: Los registros históricos sin salida completa cuyo summary termina en recorte histórico (400 o 3.000 caracteres + "...") se marcan con summary_truncated=true y has_full_output=false en GET /api/tasks/{task_id}, y ThreadTab muestra un aviso legible de recorte histórico; los registros cortos no recortados omiten aviso y botón redundante.
    prueba: new-seam-test
    objetivo: web/tests/unit/ThreadTab.test.tsx
    esencial: sí
  - id: CA-5
    texto: ThreadTab renderiza Markdown seguro en resúmenes de etapa, context_brief y detalle completo bajo demanda (separando el resumen visible en la fila del detalle desplegable/consultable con estados Loading, Empty, Error con Reintentar y Populated) sin desbordar palabras largas sin espacios.
    prueba: new-seam-test
    objetivo: web/tests/unit/ThreadTab.test.tsx
    esencial: sí
  - id: CA-6
    texto: En móvil (375x812) y escritorio (1280x800), ThreadTab con Markdown, detalle completo de una salida larga con criterio al final y aviso de recorte histórico cumple 0 overflow horizontal, 0 errores de consola, targets táctiles >= 44px y tokens estrictos sin colores hardcodeados.
    prueba: visual-check
    objetivo: web/tests/e2e/thread-summary.spec.ts
    esencial: sí
  - id: CA-7
    texto: La comprobación E2E existente de resumen sin espacios en Hilo sigue pasando sin regresión tras activar el renderizado Markdown.
    prueba: existing-test
    objetivo: web/tests/e2e/thread-summary.spec.ts
    esencial: no
decisiones:
  - pregunta: Qué formato Markdown soportar en ThreadTab sin añadir dependencias nuevas
    respuesta: CommonMark seguro mediante react-markdown ya instalado, reutilizando la lógica de Prose
  - pregunta: Dónde almacenar el detalle completo de cada etapa sin engordar GET /api/tasks/{task_id} ni el siguiente turno
    respuesta: Tabla dedicada step_run_outputs en SQLite con carga bajo demanda por GET /api/tasks/{task_id}/steps/{step_id}/output
alcance:
  permitir:
    - src/compass_factory/core/models.py
    - src/compass_factory/core/orchestrator.py
    - src/compass_factory/ports/task_store.py
    - src/compass_factory/adapters/sqlite_store.py
    - src/compass_factory/adapters/web_api.py
    - web/src/api/types.ts
    - web/src/api/endpoints.ts
    - web/src/api/keys.ts
    - web/src/hooks/useTaskDetail.ts
    - web/src/features/chat/Prose.tsx
    - web/src/features/task/ThreadTab.tsx
    - tests/
    - web/tests/
    - specs/45-revision-legible-pwa-threadtab/
  prohibir: []
dependencias: []
```

---

## 4. Seams Identificados

1. **Dominio y persistencia (`core/models.py`, `ports/task_store.py`, `adapters/sqlite_store.py`)**:
   - `StepRunInput` admite `handoff_text: str | None = None` y `full_output: str | None = None`.
   - `StepRunRecord` expone `handoff_text: str | None = None`, `has_full_output: bool = False`, `output_char_count: int | None = None`, `summary_truncated: bool = False`.
   - `TaskStorePort.get_step_run_output(task_id: str, step_id: int) -> StepRunOutput | None` (o `str | None`).
2. **Orquestador (`core/orchestrator.py`)**:
   - `_summarize_text(text, limit=400)` produce el resumen móvil.
   - `_build_handoff_text(text, limit=3000)` produce el relevo acotado solo cuando `stage.handoff_output` es `True`.
   - `_format_command_stage_output(report)` formatea la salida completa de etapas de comandos (`stdout`/`stderr`/`exit_code`) para persistirla en `step_run_outputs`.
   - `_latest_handoff_summary()` usa `step.handoff_text or step.summary` y nunca consulta `step_run_outputs`.
3. **API Web (`adapters/web_api.py`)**:
   - `GET /api/tasks/{task_id}` incluye los flags ligeros de cada `step_run` (`has_full_output`, `output_char_count`, `summary_truncated`).
   - `GET /api/tasks/{task_id}/steps/{step_id}/output` devuelve el detalle completo (404 si no existe tarea, paso o salida completa).
4. **Frontend PWA (`web/src/features/chat/Prose.tsx`, `web/src/features/task/ThreadTab.tsx`)**:
   - Componente compartido `Prose` con `wrap-anywhere` y estilos basados estrictamente en tokens de `docs/brain/design.md`.
   - Consulta perezosa con TanStack Query (`useStepRunOutput(taskId, stepId, enabled)`) activada solo al expandir/abrir el detalle.

---

## 5. Registro de Cobertura Pendiente

- Todos los criterios de aceptación (`CA-1` a `CA-7`) quedan cubiertos por pruebas automatizadas (`new-seam-test`, `visual-check` con Playwright *Agent Eyes* y `existing-test`), sin criterios `manual-only`.
- Tapar credenciales es de mejor esfuerzo: reconoce formatos conocidos, no cualquier secreto. También tapa rutas personales y algún valor inocente.
- **Nota de alcance explícito**: Las salidas de tareas ya ejecutadas antes de esta versión que fueron truncadas en `step_runs.summary` no pueden reconstruirse retroactivamente; la cobertura verifica su detección determinista y el aviso claro en `ThreadTab` (`CA-4`, `CA-6`). Tampoco se añade soporte de tablas GFM (`remark-gfm`) para evitar introducir nuevas dependencias externas en `web/package.json`.
