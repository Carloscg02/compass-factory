# Flujos de Usuario: Telegram y Pipeline SDD en `compass-factory`

> Referencia operativa de todos los caminos de interacción disponibles desde Telegram (y su espejo CLI), desde que envías una idea hasta que llega el Pull Request a GitHub.

---

## 1. Mapa Completo de Flujos

```mermaid
flowchart TD
    IN(["Mensaje desde Telegram"]) --> SPLIT{"¿Que comando usas?"}

    SPLIT -- "/new alias idea" --> DISC["Discovery Pre-Spec (read-only)\nLee codigo + docs/brain + ADRs"]
    DISC -- "Texto libre (iterar)" --> DISC
    DISC -- "Boton: Descartar o /discard" --> DISC_END(["Sesion DISCARDED"])
    DISC -- "Boton: Lanzar o /confirm" --> Q_AUTO["Cola QUEUED (pause_after_spec=False)"]
    DISC -- "Boton: Lanzar + pausa Spec" --> Q_PAUSE["Cola QUEUED (pause_after_spec=True)"]

    SPLIT -- "/run alias titulo" --> Q_AUTO

    Q_AUTO --> SPEC["Etapa spec (worker)\nInyecta context_brief + ADRs"]
    Q_PAUSE --> SPEC

    SPEC --> SEM_GATE{"Puerta 1: Semantic / ADR Gate\n(en el mismo turno spec)"}
    SEM_GATE -- "NEEDS_HUMAN_DECISION\n(ADR / arq / producto)" --> WAIT_DEC["AWAITING_APPROVAL\nBotones 1/2/3 + Aprobar + Responder + Cancelar"]
    WAIT_DEC -- "Boton 1 / 2 / 3 o Responder" --> SPEC
    WAIT_DEC -- "Cancelar" --> CANCEL(["CANCELLED"])
    WAIT_DEC -- "Aprobar recomendada" --> BUILD["Etapa build (TDD)"]

    SEM_GATE -- "PROCEED (mayoria de tareas)" --> OPT_PAUSE{"¿pause_after_spec\no require_approval?"}
    OPT_PAUSE -- "Si" --> WAIT_CHK["AWAITING_APPROVAL (Checkpoint spec)\nBotones: Aprobar / Feedback / Cancelar"]
    WAIT_CHK -- "Feedback" --> SPEC
    WAIT_CHK -- "Cancelar" --> CANCEL
    OPT_PAUSE -- "No (flujo autonomo)" --> BUILD
    WAIT_CHK -- "Aprobar" --> BUILD

    BUILD --> CHECK["Etapa check\n(pytest + ruff + compass check)"]
    CHECK -- "Fallo" --> BUILD
    CHECK -- "OK" --> AUDIT["Etapa code_audit (read-only)\nVeredicto independiente"]
    AUDIT -- "REQUEST_CHANGES" --> BUILD
    AUDIT -- "ESCALATE_SPEC" --> SPEC
    AUDIT -- "APPROVED" --> CONS["Etapa consolidate\n(actualiza docs/brain/handoff.md)"]

    CONS --> RISK{"Puerta 2: Risk Gate determinista\n(protected_paths / max_diff_lines)"}
    RISK -- "LOW_RISK" --> PR_READY["git push + PR listo\n(auto-merge solo si auto_merge_low_risk=true)"]
    PR_READY --> DONE(["COMPLETED"])

    RISK -- "HIGH_RISK" --> WAIT_PR["Draft PR en GitHub + AWAITING_APPROVAL\nBotones: Aprobar / Feedback / Cancelar"]
    WAIT_PR -- "Feedback" --> BUILD
    WAIT_PR -- "Cancelar" --> CANCEL
    WAIT_PR -- "Aprobar" --> PROMOTE["gh pr ready (sin auto-merge)"] --> DONE
```

---

## 2. Cuándo usar `/new` vs `/run`

| Criterio | `/new <alias> <idea>` *(o `/discover`)* | `/run <alias> <título>` |
| :--- | :--- | :--- |
| **Propósito** | Pensar y acotar juntos 1–2 minutos antes de programar. | Encolar y ejecutar directamente sin charla previa. |
| **Acceso al repo** | `read_only=True` sobre el repo real + snapshot de seguridad. | Crea `git worktree` en rama `factory/<task-id>`. |
| **Cuándo elegirlo** | Features medianas, dudas de API/excepciones/UX o posibles impactos en arquitectura/ADRs. | Tareas 100 % claras, bugfixes evidentes, tests puntuales o casos donde quieres probar directo el flujo SDD. |
| **Autonomía posterior** | Al pulsar `🚀 Lanzar`, corre **autónomo hasta PR** igual que `/run`. | Corre **autónomo hasta PR** (salvo si salta Puerta 1 o Puerta 2). |

---

## 3. Flujo 1 — Discovery Pre-Spec (`/new` o `/discover`)

1. **Inicio**: envías `/new sandbox Quiero añadir power y sqrt a calculator` (si tienes `default_repo` configurado y solo usas un repo, puedes omitir el alias si la primera palabra no coincide con un alias; rutas locales como `/`, `./`, `../`, `~` siempre se bloquean).
2. **Turno del agente (`discovery` con fallback a `spec_writer`)**:
   - Inspecciona el código, `docs/brain/architecture.md` y `docs/brain/decisions/index.md` en modo solo lectura.
   - Si falta definición, hace **2–4 preguntas concretas**. Si detecta conflicto con un ADR o frontera arquitectónica, te avisa en lenguaje humano y te sugiere `⏸️ Lanzar + pausa Spec`.
   - Cuando está claro, presenta un mini-resumen de 2–3 bullets listo para lanzar.
3. **Iteración por texto libre**: cualquier mensaje normal sin `/` responde en la sesión activa (mientras no estés respondiendo a un botón `💬 Feedback`/`💬 Responder` previo).
4. **Botones inline al pie de cada respuesta**:
   - **`🚀 Lanzar`** *(equivale a `/confirm`)*: extrae el título limpio del brief, inyecta el `context_brief` completo en `spec` y `build`, y lanza la tarea **totalmente autónoma** (`pause_after_spec=False`).
   - **`⏸️ Lanzar + pausa Spec`** *(equivale a `/confirm --pause-after-spec`)*: igual que el anterior, pero fuerza una pausa tras terminar `spec` para que revises la especificación antes de que el Builder empiece a programar.
   - **`🗑️ Descartar`** *(equivale a `/discard`)*: cierra la sesión sin encolar nada ni gastar `worktree`.
5. **Higiene automática**: cada vez que inicias un `/new`, el sistema poda automáticamente sesiones cerradas (`CONFIRMED` / `DISCARDED`) de más de `30` días en SQLite sin tocar sesiones `ACTIVE`.

---

## 4. Flujo 2 — Puerta 1: *Semantic / ADR Decision Gate* (en `spec`)

Se evalúa **dentro del mismo turno de `spec`** (coste extra `0` turnos) usando el índice de ADRs (`docs/brain/decisions/index.md`) y `docs/brain/architecture.md`.

### Cuándo NO salta vs cuándo SÍ salta
- **Por defecto (`SPEC_DECISION: PROCEED`)**: en la mayoría de tareas rutinarias (añadir funciones claras, tests, refactors locales o decisiones ya cerradas en Discovery `/new` o feedback), **no molesta** y avanza directo a `build`.
- **Solo salta (`SPEC_DECISION: NEEDS_HUMAN_DECISION`)** cuando existe riesgo real de tomar una decisión importante sin consultar: contradecir o crear un ADR, cambiar almacenamiento/protocolos, añadir una dependencia externa o resolver una ambigüedad fuerte de producto/arquitectura.

### Qué hace cada botón cuando salta
Telegram muestra una tarjeta **`⏸️ Decisión requerida`** en lenguaje humano con hasta 3 opciones numeradas y dos filas de botones:

| Botón (o comando) | Qué ocurre en el pipeline |
| :--- | :--- |
| **`1️⃣ Opción 1` / `2️⃣ Opción 2` / `3️⃣ Opción 3`** *(o `/decide <task_id> <n>`)* | Inyecta la opción elegida y **re-ejecuta `spec`** para concretar la especificación con esa decisión (que ya emite `PROCEED` y sigue hacia `build`). |
| **`✅ Aprobar recomendada`** *(o `/approve <task_id>`)* | Acepta la opción recomendada en la spec y **salta directamente a `build`** sin repetir `spec`. |
| **`💬 Responder`** *(o `/feedback <task_id> <texto>`)* | Pide tu respuesta en texto libre (usa `/abort` si cambias de idea) y **re-ejecuta `spec`** con tus instrucciones personalizadas. |
| **`❌ Cancelar`** *(o `/cancel <task_id>`)* | Cancela la tarea (`CANCELLED`) sin construir código ni abrir PR. |

---

## 5. Flujo 3 — Checkpoint opcional tras `spec`

Solo aparece si elegiste **`⏸️ Lanzar + pausa Spec`** en Discovery, ejecutaste `factory run --pause-after-spec`, o configuraste `require_approval: true` en `factory.yaml`:
- La tarea pausa con **`⏸️ Checkpoint tras spec`** antes de empezar `build`.
- **`✅ Aprobar`** → continúa a `build` hasta el final.
- **`💬 Feedback`** → te pide correcciones en texto libre y re-ejecuta `spec` sobre el mismo worktree.
- **`❌ Cancelar`** → cancela la tarea.

---

## 6. Flujo 4 — Puerta 2: *Risk Gate* Determinista y Entrega PR

Tras superar `build`, `check` (`pytest`, `ruff`, `compass check`), `code_audit` (*read-only* de familia cruzada) y `consolidate`, la etapa `risk_gate` inspecciona determinísticamente los archivos modificados y las líneas del diff:

| Clasificación | Condición | Qué hace la fábrica |
| :--- | :--- | :--- |
| **`LOW_RISK`** | Ninguna ruta en `protected_paths` y `added + deleted <= max_diff_lines` | `git push` seguro (rama `factory/*`, nunca `--force`) + PR listo en GitHub. Si `auto_merge_low_risk: true`, ejecuta `gh pr merge`; si es `false` (default), te envía **`✅ Completada`** con el enlace al PR abierto. |
| **`HIGH_RISK`** | Toca una ruta protegida (`AGENTS.md`, `pyproject.toml`, `.github/`, etc.) **o** supera `max_diff_lines` | Crea/actualiza un **Draft PR** en GitHub y pausa con **`⏸️ Revisión requerida (PR en borrador)`** + enlace al PR para que inspecciones el diff desde el móvil. |

Acciones sobre un **Draft PR `HIGH_RISK`**:
- **`✅ Aprobar`**: ejecuta `gh pr ready` (nunca auto-mergea un cambio `HIGH_RISK`) y marca la tarea `COMPLETED`.
- **`💬 Feedback`**: pide instrucciones y devuelve la tarea directamente a **`build`** sobre el mismo `git worktree` para ajustar el código y actualizar el Draft PR.
- **`❌ Cancelar`**: marca `CANCELLED` (conservando la rama/PR cerrada o pendiente de borrar manualmente).

---

## 7. Referencia Rápida y Prioridad de Mensajes en Telegram

### Prioridad cuando envías un mensaje de texto normal (sin `/`)
1. **Comandos `/...`** → siempre tienen prioridad máxima (puedes usar `/logs <task_id>` o `/status` en mitad de un Discovery o antes de escribir feedback).
2. **`_pending_feedback`** → si acabas de pulsar `💬 Feedback` o `💬 Responder` sobre una tarea, tu siguiente texto libre va a esa tarea (cancela con `/abort`).
3. **Sesión `ACTIVE` de Discovery** → si no hay feedback pendiente y tienes un `/new` abierto, tu texto continúa la conversación Pre-Spec.

### Tabla de Comandos Telegram y Espejo CLI

| Acción | Telegram | Espejo CLI |
| :--- | :--- | :--- |
| Iniciar Discovery Pre-Spec | `/new <alias> <idea>` (o `/discover`) | — *(uso interactivo móvil)* |
| Confirmar / descartar Discovery | Botones inline · `/confirm [--pause-after-spec]` · `/discard` | — |
| Encolar tarea directa | `/run <alias> <título>` | `factory run --repo <dir> "<título>"` |
| Ver cola / detalle de tarea | `/status [limit]` · `/logs <task_id>` | `factory status [<task_id>]` · `factory logs <task_id>` |
| Elegir opción en Gate Semántico | Botones `1️⃣` / `2️⃣` / `3️⃣` · `/decide <task_id> <n>` | `factory decide <task_id> <n>` |
| Aprobar / feedback / cancelar | Botones inline · `/approve` · `/feedback` · `/cancel` | `factory approve` · `factory feedback` · `factory cancel` |
| Abortar escritura de feedback | `/abort` | — |
