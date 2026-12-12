# Spec 17: Backlog Integrado, Fases/Specs y Puerta a Discovery/Fábrica (`17-backlog-management`)

**Estado**: Completada y Auditada (`VERDICT: APPROVED`)  
**Fase**: Fase 4B — Gestión estructurada de Backlog en `kband` PWA, `Discovery` y `docs/brain/backlog.md`  
**Base de Diseño**: `docs/brain/architecture.md` (Reglas 1–7), `docs/brain/design.md` (`precision-light` + Anti-Carditis), Spec 06 (`prespec-discovery-session`), Spec 10 (`pluggable-workflows-and-remote-models`), Spec 14 (`control-center-api-and-streaming`) y Spec 15 (`control-center-pwa-ui`).

---

## 1. Contexto y Problema Real

Actualmente las ideas futuras del proyecto viven dispersas en texto libre (`docs/brain/deferred.md`) o se introducen al vuelo al abrir una sesión de `Discovery` o al pulsar `+ Nueva` en `Atención`. Esto presenta cuatro fricciones operativas:

1. **Sin memoria operativa persistente en la PWA**: No se pueden anotar ideas/features futuras desde el móvil (`kband`) ni volver a ellas días después para refinarlas o eliminarlas.
2. **Falta de puente bidireccional con `Discovery`**: Si una idea se discute en `Discovery` para madurar sus requisitos en Markdown, hoy solo se puede lanzar inmediatamente a la fábrica o descartarla; no se puede **guardar de vuelta al backlog** con todo el detalle técnico consensuado para ejecutarla más adelante.
3. **Trabajo de alcance amplio (Fases / Épicas)**: Iniciativas grandes (como la Fase 4 de PWA + API + Evidencias) necesitan desglosarse en varias specs ordenadas antes de entrar al pipeline SDD/ODD, manteniendo el contexto compartido de la fase padre y permitiendo encadenar dependencias (`depends_on_task_id`).
4. **Doble mundo (VPS PWA vs IDE local)**: La PWA en la VPS necesita persistencia transaccional y concurrente en `factory.db` sin ensuciar el árbol Git del repositorio; al mismo tiempo, el trabajo local en IDE necesita poder importar/exportar un archivo canónico `docs/brain/backlog.md` bajo demanda.

---

## 2. Fuera de Alcance (Non-Goals)

- Sincronización automática bidireccional con GitHub Projects, Jira o Linear (ya existe trigger desde GitHub Issues en Spec 12; el backlog es propio de la fábrica).
- Commits o `git push` automáticos desde `factory serve` al editar el backlog en la PWA (la PWA nunca ensucia el worktree del repositorio; la exportación a `docs/brain/backlog.md` es explícita vía CLI).
- Jerarquías de profundidad arbitraria (`epic -> feature -> subtask -> sub-subtask`): se limita intencionalmente a **1 nivel** (`phase -> feature`) para mantener la UI móvil limpia y sin complejidad innecesaria.
- Arrastrar y soltar (*drag & drop*) táctil complejo en esta primera iteración (el orden se gestiona con prioridad `P0..P3` y posición explícita editable).

---

## 3. Criterios de Aceptación (`CA-1` a `CA-12`)

### `CA-1` — Modelos de Dominio e Invariantes de Jerarquía (`core/models.py`, `core/backlog.py`)
- **Dado** el dominio puro en `core/models.py`, **entonces** define:
  - `BacklogItemKind(StrEnum)`: `FEATURE = "feature"`, `PHASE = "phase"`.
  - `BacklogItemStatus(StrEnum)`: `OPEN = "OPEN"`, `IN_DISCOVERY = "IN_DISCOVERY"`, `QUEUED = "QUEUED"`, `DONE = "DONE"`, `ARCHIVED = "ARCHIVED"`.
  - `BacklogPriority(StrEnum)`: `P0 = "P0"`, `P1 = "P1"`, `P2 = "P2"`, `P3 = "P3"` (default `P2`).
  - `BacklogItemRecord` (dataclass inmutable) con: `item_id` (`bl-<uuid10>`), `repo_alias`, `repo_path`, `parent_id`, `kind`, `title`, `summary`, `details_md` (texto Markdown completo), `priority`, `status`, `position`, `discovery_session_id`, `task_id`, `source_key`, `created_at`, `updated_at`.
  - `BacklogSplitProposal` (dataclass inmutable): `title`, `summary`, `details_md`, `priority`.
  - Extensión retrocompatible de `DiscoverySessionRecord` con `backlog_item_id: str | None = None` y `latest_split: tuple[BacklogSplitProposal, ...] = ()`.
- **Dado** `BacklogService`, **cuando** se crea o actualiza un ítem con `parent_id`, **entonces** valida y rechaza con `ValueError`:
  - `title` vacío tras `.strip()`.
  - `parent_id` inexistente o perteneciente a otro `repo_alias`.
  - `parent` cuyo `kind != PHASE` o que ya tenga su propio `parent_id` (límite estricto de 1 nivel `phase -> feature`).
  - Asignar `kind == PHASE` a un ítem con `parent_id` o cambiar a `FEATURE` una fase que ya tiene hijos.

### `CA-2` — Puerto `BacklogStorePort` y Persistencia SQLite WAL (`ports/backlog_store.py`, `adapters/sqlite_store.py`)
- **Dado** `SqliteTaskStore` sobre una base de datos existente de Spec 16 o nueva, **cuando** inicializa el esquema, **entonces**:
  - Crea de forma idempotente la tabla `backlog_items` con `FOREIGN KEY (parent_id) REFERENCES backlog_items(item_id) ON DELETE CASCADE`, índices de listado y un índice único parcial `(repo_alias, source_key) WHERE source_key IS NOT NULL`.
  - Añade de forma idempotente las columnas `backlog_item_id TEXT` y `latest_split_json TEXT` a `discovery_sessions` sin romper registros existentes.
- **Dado** `BacklogStorePort`, **entonces** soporta CRUD transaccional (`BEGIN IMMEDIATE`): `create_backlog_item`, `get_backlog_item` (lanza `BacklogItemNotFoundError`), `list_backlog_items`, `update_backlog_item`, `delete_backlog_item` (borrando en cascada sus hijos si es `phase` y devolviendo el número de ítems eliminados) y `find_backlog_item_by_source_key`.

### `CA-3` — Lanzamiento Directo a la Fábrica desde Backlog (`BacklogService.launch_item`)
- **Dado** un ítem `FEATURE` en estado `OPEN` o `IN_DISCOVERY`, **cuando** se invoca `launch_item(...)` con `workflow_name`, `model_preset`, `role_overrides`, `pause_after_spec` y opcional `depends_on_task_id`, **entonces**:
  - Compone `context_brief` combinando: (a) contexto de la fase padre (`Parent Phase: <title>\n<summary>\n<details_md>`) si tiene `parent_id`, y (b) `summary` + `details_md` del propio ítem.
  - Encola la tarea vía `SddPipelineOrchestrator.enqueue_task(...)` con exactamente los mismos parámetros de workflow/modelos/pausa/dependencias que `Discovery`.
  - Actualiza el ítem a `status = QUEUED`, `task_id = task.task_id` y emite evento `backlog_updated`.
- **Dado** un ítem `kind == PHASE`, **cuando** se intenta lanzar directamente con `launch_item(...)`, **entonces** rechaza con `ValueError` indicando que debe dividirse en specs hijas o lanzarse desde sus specs hijas.
- **Dado** un ítem enlazado a una tarea (`task_id`), **cuando** la tarea vinculada alcanza `COMPLETED` o `CANCELLED`, **entonces** `BacklogService` refleja/sincroniza el estado efectivo (`DONE` si `COMPLETED`, `OPEN` si `CANCELLED`) y expone el `task_status` actual en la API.

### `CA-4` — Integración Bidireccional con `Discovery` (Discutir y Guardar de Vuelta)
- **Dado** un ítem de backlog (`FEATURE` o `PHASE`), **cuando** el usuario pulsa "Discutir en Discovery" (`start_discovery_from_item`), **entonces**:
  - Si ya existe una sesión `ACTIVE` vinculada (`discovery_session_id`), la reutiliza sin crear duplicados.
  - En caso contrario, inicia una nueva sesión en `DiscoveryService` con `backlog_item_id=item.item_id`, inyectando en el contexto inicial el título, tipo (`feature`/`phase`), resumen, `details_md` y contexto de fase padre (si aplica).
  - Marca el ítem como `IN_DISCOVERY` y guarda `discovery_session_id`.
- **Dado** una sesión de `Discovery` en estado `ACTIVE` (ya sea iniciada desde el backlog o creada libremente desde `Discovery`), **cuando** se invoca `save_discovery_to_backlog(session_id, ...)`, **entonces**:
  - Si la sesión está vinculada a un `backlog_item_id`, actualiza `details_md` con `session.latest_brief` (o resumen de los turnos si aún no hay brief), actualiza `title`/`summary` si se indican y deja el ítem en `OPEN` listo para retomar o lanzar en el futuro.
  - Si la sesión **no** está vinculada a ningún ítem de backlog, crea un nuevo `BacklogItemRecord` en el mismo `repo_alias` con el `latest_brief` en `details_md` y vincula `session.backlog_item_id = item.item_id`.

### `CA-5` — Desglose Asistido de Fases en `Discovery` (`---BACKLOG_SPLIT---`)
- **Dado** una sesión de `Discovery` sobre un ítem `kind == PHASE` (o cualquier conversación donde el usuario pida dividir una iniciativa grande en varias specs), **cuando** el prompt de Discovery se construye, **entonces** instruye al agente para que, cuando proponga dividir en varias specs, pueda emitir un bloque estructurado delimitado:
  ```text
  ---BACKLOG_SPLIT---
  - title: <título conciso de la spec>
    priority: P1
    summary: <resumen breve>
    details_md: |
      <requisitos y criterios iniciales en Markdown>
  ---END_BACKLOG_SPLIT---
  ```
- **Dado** `parse_discovery_response`, **cuando** detecta un bloque `---BACKLOG_SPLIT--- ... ---END_BACKLOG_SPLIT---` válido (YAML lista de objetos con `title`), **entonces** lo extrae a `latest_split` y lo separa del texto visible del turno (si el YAML es inválido, degrada de forma segura sin romper el turno).
- **Dado** `BacklogService.apply_discovery_split(session_id, proposals=None, phase_item_id=None)`, **cuando** el usuario acepta la propuesta (con o sin edición previa desde la UI), **entonces** crea las specs hijas (`kind=FEATURE`, `parent_id=phase.item_id`, `position` incremental) bajo la fase padre en `factory.db` y devuelve los ítems creados.

### `CA-6` — Híbrido con `docs/brain/backlog.md` (Import Read-Only y Export CLI Explícito)
- **Dado** el módulo puro `core/backlog_markdown.py`, **entonces** provee:
  - `parse_backlog_markdown(text: str)` capaz de leer un archivo `docs/brain/backlog.md` con fases (`## ...`) y specs hijas (`### ...` o ítems numerados) así como features sueltas, preservando prioridad (`[P0]`..`[P3]`), estado (`[x]` -> `DONE`, `[ ]` -> `OPEN`) y cuerpo completo en `details_md`.
  - `render_backlog_markdown(items, repo_alias)` que serializa de forma determinista y legible para humanos y agentes el backlog del repositorio en `docs/brain/backlog.md` (round-trip estable: exportar y re-importar no crea duplicados).
- **Dado** `BacklogService.import_from_markdown(repo_alias, repo_path, file_path=None)`:
  - Lee por defecto `<repo_path>/docs/brain/backlog.md` en modo estrictamente solo lectura.
  - Usa `source_key` determinista para importar de forma **idempotente** (omite ítems ya importados sin sobrescribir ediciones posteriores en `factory.db`).
  - Rechaza cualquier ruta fuera del repositorio (protección *anti-path-traversal*).
- **Dado** `factory backlog export --repo <alias>` en CLI:
  - Escribe el snapshot actualizado en `<repo_path>/docs/brain/backlog.md` (o `--file` explícito) **solo bajo comando explícito del usuario**; la Web API (`factory serve`) **nunca** escribe archivos en el repositorio Git.

### `CA-7` — CLI `factory backlog` (*Thin Client*)
- **Dado** `src/compass_factory/cli.py`, **entonces** añade el subgrupo `factory backlog` delegando íntegramente en `BacklogService` (Regla 6):
  - `factory backlog list [--repo <alias>] [--status ...] [--json]`
  - `factory backlog add --repo <alias> --title <t> [--kind feature|phase] [--parent <id>] [--priority P0..P3] [--summary <s>] [--details-file <path>]`
  - `factory backlog show <item_id> [--json]`
  - `factory backlog remove <item_id>`
  - `factory backlog import --repo <alias> [--file <path>]`
  - `factory backlog export --repo <alias> [--file <path>]`

### `CA-8` — Endpoints REST y Eventos SSE en Control Center API (`adapters/web_api.py`)
- **Dado** `create_web_app`, **entonces** expone bajo autenticación *fail-closed* (`_authenticate`):
  - `GET /api/backlog` (filtros `repo`, `status`, `kind`, `include_archived`).
  - `POST /api/backlog` (`201 Created`).
  - `GET /api/backlog/{item_id}` (con hijos si es fase, `task_status` y `discovery_status` enlazados).
  - `PATCH /api/backlog/{item_id}`.
  - `DELETE /api/backlog/{item_id}`.
  - `POST /api/backlog/{item_id}/discuss` (inicia o retoma sesión Discovery vinculada; protegido con `_InFlightGuard`).
  - `POST /api/backlog/{item_id}/launch` (lanza a la fábrica con `workflow_name`, `model_preset`, `role_overrides`, `pause_after_spec`, `depends_on_task_id`).
  - `POST /api/backlog/import` (importación read-only desde `docs/brain/backlog.md` del repo indicado).
  - `POST /api/discovery/sessions/{session_id}/save-backlog` (guarda brief de Discovery al backlog).
  - `POST /api/discovery/sessions/{session_id}/apply-split` (crea specs hijas bajo una fase a partir del desglose propuesto).
- Las mutaciones de backlog emiten el evento `backlog_updated` en `events.jsonl` (filtrado en `TelegramNotifier` para no generar ruido) y `web/src/realtime/events.ts` lo escucha para invalidar `queryKeys.backlog`.

### `CA-9` — Espacio `Backlog` en PWA `kband` (`web/src/features/backlog/*`)
- **Dado** `web/src/shell/spaces.ts` y `web/src/router.tsx`, **entonces** añade el 4.º espacio **`Backlog`** (`Atención · Backlog · Discovery · Fábrica`) en `/backlog` y `/backlog/:itemId`.
- **Dado** `BacklogView`, **entonces** cumple estrictamente `docs/brain/design.md` (`precision-light`, modo oscuro OLED, cero tarjetas flotantes/Anti-Carditis, 0 hex/px hardcodeados en `check:tokens`, 4 estados `Loading`/`Empty`/`Error`/`Populated` vía `QueryState`):
  - Filtros por repositorio y estado (`Abiertas` / `En curso` / `Hechas` / `Todas`).
  - Lista agrupada mostrando Fases con sus specs hijas indentadas + progreso `.num` (`n/N`) y Features independientes, con prioridad mono (`P0..P3`), `SignalGlyph` de estado y repo.
  - Creación (`+ Nueva idea`) de Feature o Fase (o spec hija dentro de una Fase), edición de título/resumen/prioridad/`details_md`, y eliminación con confirmación (`Sheet`).
  - Botón `Importar backlog.md` cuando el repo está seleccionado.

### `CA-10` — Acciones `Discutir`, `Lanzar` (con Workflow/Modelos) y `Guardar en Backlog` en la PWA
- **Dado** el detalle de una `Feature` en `BacklogDetail`:
  - Botón **Discutir en Discovery** que abre/retoma la sesión de Discovery y navega a `/discovery/:sessionId`.
  - Botón **Lanzar a fábrica** que abre un `Sheet` reutilizando el mismo selector de **Workflow (`sdd`/`odd`/etc.), Preset de modelo, Overrides por rol y Pausa tras spec** que `LaunchSheet` de Discovery, más un selector opcional `Depende de` (preseleccionando la tarea hermana anterior si existe en una Fase), y navega a `/tasks/:taskId/thread` al confirmar.
- **Dado** el detalle de una `Phase` en `BacklogDetail`:
  - Botón **Discutir y dividir en Discovery** + **+ Añadir spec** manual + lista de specs hijas con accesos directos a detalle/discusión/lanzamiento.
- **Dado** `SessionChat` en `Discovery`:
  - Botón **Guardar en Backlog** disponible en sesiones activas para guardar el brief refinado al backlog (actualizando el ítem vinculado o creando uno nuevo) y mostrar confirmación/enlace al ítem.
  - Cuando `session.latest_split` contiene propuestas de desglose, muestra la sección `// PROPUESTA DE DESGLOSE` con botón de 1 toque **Crear N specs en Backlog**.

### `CA-11` — Renombrado Documental Canónico (`docs/brain/backlog.md`)
- **Dado** el proyecto `compass-factory`, **entonces** en la fase de consolidación se creará `docs/brain/backlog.md` migrando el contenido del Backlog Comprometido de `docs/brain/deferred.md` al formato canónico soportado por `parse_backlog_markdown` (manteniendo `deferred.md` solo para ideas verdaderamente pospuestas como *Holdout Scenarios* y `high_risk_checks`, o enlazando claramente a `backlog.md`).

### `CA-12` — Verificación Integral (Backend + Frontend + *Agent Eyes* E2E)
- Todos los comandos oficiales de `docs/brain/architecture.md` pasan con exit code `0`:
  - `pytest` (nuevos tests unitarios/integración en `tests/` + toda la suite existente sin regresiones).
  - `ruff check`.
  - `npm --prefix web run typecheck && npm --prefix web run lint && npm --prefix web run check:tokens`.
  - `npm --prefix web run test` (nuevos tests Vitest + Testing Library + MSW para `BacklogView`, `BacklogDetail`, `BacklogLaunchSheet` y `SessionChat` save-to-backlog / apply-split).
  - `npm --prefix web run test:e2e` (nuevo spec Playwright *Agent Eyes* verificando `ariaSnapshot`, 0 overflow horizontal en `375x812` y `1280x800`, y 0 errores de consola).
  - `compass check` y build limpio `npm --prefix web run build`.

---

## 4. Seams Preliminares

1. **Dominio puro**: `core/models.py`, `core/backlog.py` (`BacklogService`), `core/backlog_markdown.py` (`parse_backlog_markdown` / `render_backlog_markdown`), `core/discovery.py` (`parse_discovery_response` + `backlog_item_id` + `---BACKLOG_SPLIT---`).
2. **Puertos**: `ports/backlog_store.py` (`BacklogStorePort`), extensión menor de `ports/discovery_store.py`.
3. **Adaptadores backend**: `adapters/sqlite_store.py`, `adapters/web_api.py`, `adapters/notifiers.py`, `cli.py`.
4. **Frontend PWA (`web/`)**: `src/shell/spaces.ts`, `src/router.tsx`, `src/api/{types,endpoints,keys}.ts`, `src/realtime/events.ts`, `src/hooks/useBacklog.ts`, `src/features/discovery/{LaunchConfigFields,LaunchSheet,SessionChat}.tsx`, `src/features/backlog/*`.
