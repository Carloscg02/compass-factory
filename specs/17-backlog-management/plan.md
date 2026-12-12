# Plan Técnico — Spec 17: Backlog Integrado, Fases/Specs y Puerta a Discovery/Fábrica (`17-backlog-management`)

**Spec**: [spec.md](spec.md)  
**Estado**: Completado y Auditado (`VERDICT: APPROVED`)

---

## 1. Alineación Arquitectónica y Puertas de Gobernanza

- **Arquitectura Hexagonal (`docs/brain/architecture.md`)**:
  - **Dominio puro (`core/`)**:
    - `core/models.py`: enums `BacklogItemKind`, `BacklogItemStatus`, `BacklogPriority`, dataclasses `BacklogItemRecord`, `BacklogSplitProposal`, y extensión retrocompatible de `DiscoverySessionRecord` (`backlog_item_id`, `latest_split`).
    - `core/backlog_markdown.py`: parser y serializador determinista sin I/O para `docs/brain/backlog.md`.
    - `core/backlog.py`: `BacklogService` orquestando CRUD, validación de jerarquía `phase -> feature` (1 nivel), sincronización de estado con `tasks`, puente a `DiscoveryService` (`start_discovery_from_item`, `save_discovery_to_backlog`, `apply_discovery_split`), lanzamiento a `SddPipelineOrchestrator` (`launch_item`) e import/export Markdown.
    - `core/discovery.py`: soporte de `backlog_item_id` en `start_session`, extracción segura de `---BACKLOG_SPLIT--- ... ---END_BACKLOG_SPLIT---` en `parse_discovery_response`, e instrucción condicional de desglose cuando la sesión versa sobre una Fase.
  - **Puertos (`ports/`)**:
    - `ports/backlog_store.py`: `BacklogStorePort` (`Protocol`).
    - `ports/discovery_store.py`: kwargs opcionales `backlog_item_id` y `latest_split` en creación/actualización de sesiones (100 % retrocompatible).
  - **Adaptadores (`adapters/` y `cli.py`)**:
    - `adapters/sqlite_store.py`: tabla `backlog_items` + migración idempotente de `discovery_sessions` (`backlog_item_id`, `latest_split_json`), `BacklogItemNotFoundError`, implementación de `BacklogStorePort` bajo `BEGIN IMMEDIATE`.
    - `adapters/notifiers.py`: añadir `"backlog_updated"` al filtro de eventos UI en `TelegramNotifier` para no generar ruido en Telegram.
    - `adapters/web_api.py`: endpoints `/api/backlog/*`, `/api/discovery/sessions/{id}/save-backlog`, `/api/discovery/sessions/{id}/apply-split` y serialización de `backlog_item_id`/`latest_split`.
    - `cli.py`: subcomando *thin client* `factory backlog` (`list`, `add`, `show`, `remove`, `import`, `export`).
- **ADR Gate (`docs/brain/decisions/index.md`)**:
  - Revisado contra `0001-initial-architecture.md`, `0002-factory-architecture-and-pipeline.md` y `0003-control-center-pwa-and-multimedia-evidence.md`.
  - Respeta íntegramente la arquitectura hexagonal, SQLite WAL como almacén operativo único (`factory.db`), *fail-closed* auth en `web_api.py` y el principio de no ensuciar worktrees Git desde `factory serve`. No contradice ningún ADR ni requiere ADR nuevo.
- **UI / Frontend Gate (`docs/brain/design.md` + `Agent Eyes`)**:
  - `docs/brain/design.md` existe y es vinculante: se respetan `precision-light` + dark OLED, tokens en `web/src/styles/tokens.css`, Anti-Carditis (lienzo continuo, divisores `1px border-subtle`, cero tarjetas redondeadas flotantes, cero pills pastel), `.num` (`tabular-nums`), `SignalGlyph` y los 4 estados (`Loading`, `Empty`, `Error`, `Populated`) vía `QueryState`.
  - `E2E / Browser UI Tests (Agent Eyes)` ya está activo en `docs/brain/architecture.md` (`npm --prefix web run test:e2e`): se añadirá un spec Playwright dedicado para `Backlog` + integración `Discovery` verificando `ariaSnapshot`, `0` overflow en `375x812` y `1280x800`, y `0` errores de consola.
- **Zero Personal Hardcoding (Regla 4)**:
  - Cero rutas personales, nombres de repos ni modelos fijos en `src/`, `web/` o `tests/`.

---

## 2. Diseño Detallado por Capa

### 2.1. Esquema SQLite (`adapters/sqlite_store.py`)
```sql
CREATE TABLE IF NOT EXISTS backlog_items (
    item_id TEXT PRIMARY KEY,
    repo_alias TEXT NOT NULL,
    repo_path TEXT NOT NULL,
    parent_id TEXT REFERENCES backlog_items(item_id) ON DELETE CASCADE,
    kind TEXT NOT NULL DEFAULT 'feature',
    title TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    details_md TEXT NOT NULL DEFAULT '',
    priority TEXT NOT NULL DEFAULT 'P2',
    status TEXT NOT NULL DEFAULT 'OPEN',
    position INTEGER NOT NULL DEFAULT 0,
    discovery_session_id TEXT,
    task_id TEXT,
    source_key TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_backlog_repo_status
ON backlog_items (repo_alias, status, priority, position, created_at);

CREATE INDEX IF NOT EXISTS idx_backlog_parent_pos
ON backlog_items (parent_id, position, created_at);

CREATE UNIQUE INDEX IF NOT EXISTS idx_backlog_repo_source_key
ON backlog_items (repo_alias, source_key)
WHERE source_key IS NOT NULL;
```
- Migración idempotente en `_migrate_schema`:
  - `ALTER TABLE discovery_sessions ADD COLUMN backlog_item_id TEXT` si falta.
  - `ALTER TABLE discovery_sessions ADD COLUMN latest_split_json TEXT` si falta.

### 2.2. Formato Canónico `docs/brain/backlog.md` (`core/backlog_markdown.py`)
Formato limpio, legible tanto para humanos como para agentes IDE, con round-trip determinista:

```markdown
# Backlog — <repo_alias>

## Phase: Fase 4 — Control Center PWA [P1] [OPEN]
<!-- key: phase-fase-4-control-center-pwa -->
Resumen de la fase.

### Spec 13: Almacén Multimedia [P1] [DONE]
<!-- key: spec-13-almacen-multimedia -->
Detalles en Markdown...

## Standalone Features

### [P0] Reintento de tareas FAILED desde la etapa fallida [OPEN]
<!-- key: reintento-de-tareas-failed -->
Descripción y requisitos en Markdown...
```
- **Reglas del parser**:
  - Si un bloque `## ...` empieza por `Phase:` o `Fase:` (case-insensitive), o contiene subheadings `### ...` y no es `## Standalone Features` / `## Features` / `## Backlog`, se interpreta como `kind=PHASE` y sus `### ...` hijos como `kind=FEATURE` con `parent_id`.
  - Si un documento usa listas numeradas bajo una sección (p. ej. el formato actual de `deferred.md` si el usuario importa un archivo manualmente con `--file`), el parser también extrae cada ítem numerado como `FEATURE`.
  - Extrae prioridad opcional `[P0]`..`[P3]` (default `P2`), estado opcional `[OPEN]`/`[DONE]`/`[x]`/`[ ]`, y comentario opcional `<!-- key: ... -->` (si falta, genera un `source_key` determinista normalizando el título en ASCII lowercase kebab-case).

### 2.3. Integración con `Discovery` y `SddPipelineOrchestrator`
1. **Discutir desde Backlog (`start_discovery_from_item`)**:
   - Reutiliza la sesión `ACTIVE` existente si `item.discovery_session_id` apunta a una sesión aún `ACTIVE`.
   - Si no, llama a `DiscoveryService.start_session(...)` pasando `backlog_item_id=item.item_id` y `extra_prompt_instructions` cuando `item.kind == PHASE` para explicar el bloque `---BACKLOG_SPLIT---`.
   - `parse_discovery_response` extrae tanto `---DISCOVERY_BRIEF---` como `---BACKLOG_SPLIT---` (parseado con `yaml.safe_load`; si falla o no es lista válida, ignora el bloque sin fallar el turno).
2. **Guardar de vuelta al Backlog (`save_discovery_to_backlog`)**:
   - Toma `session.latest_brief` (o fallback formateado desde el último turno del asistente / `initial_idea`).
   - Extrae título sugerido (reutilizando `extract_title_from_brief`) solo si es un ítem nuevo o si el usuario pasó `title` explícito.
   - Si `session.backlog_item_id` existe: actualiza `details_md` del ítem existente y lo deja en `status = OPEN` (preservando `discovery_session_id` para poder volver al hilo).
   - Si `session.backlog_item_id` es `None`: crea un nuevo `BacklogItemRecord` y actualiza `session.backlog_item_id`.
3. **Aplicar desglose de Fase (`apply_discovery_split`)**:
   - Acepta una lista explícita `proposals` (si el usuario quitó/editó alguna desde la UI) o usa `session.latest_split`.
   - Resuelve la fase destino (`phase_item_id` o `session.backlog_item_id`). Valida que sea `kind == PHASE`.
   - Crea los hijos en orden (`position` empezando en `max_existing_position + 1`) y devuelve la tupla de hijos creados.
4. **Lanzar a la Fábrica (`launch_item`)**:
   - Compone `context_brief` con el contexto de la fase padre (si existe) + `summary` + `details_md`.
   - Delega en `SddPipelineOrchestrator.enqueue_task(...)` con `workflow_name`, `model_preset`, `role_overrides`, `pause_after_spec`, `depends_on_task_id`.
   - Marca `status = QUEUED`, `task_id = task.task_id`.

### 2.4. Arquitectura Frontend (`web/src/features/backlog/*` & refactor `LaunchConfigFields`)
- **Refactor compartido (`web/src/features/discovery/LaunchConfigFields.tsx`)**:
  - Extrae los campos de `Workflow`, `Preset de modelo`, `Overrides por rol` y `Pausar tras la spec` de `LaunchSheet.tsx` a un componente puro reutilizado tanto por `LaunchSheet` (Discovery) como por `BacklogLaunchSheet` (Backlog).
  - En `BacklogLaunchSheet`, añade el selector opcional `Depende de (tarea)` (mostrando tareas recientes/hermanas del mismo repo, y preseleccionando automáticamente la tarea hermana previa en orden cuando el ítem pertenece a una Fase).
- **Navegación (`web/src/shell/spaces.ts` + `web/src/router.tsx`)**:
  - `SPACES`: `Atención` (`/`), `Backlog` (`/backlog`, icono `ListTodo`), `Discovery` (`/discovery`), `Fábrica` (`/factory`).
  - Rutas `/backlog` y `/backlog/:itemId` con layout maestro-detalle idéntico al de `DiscoveryView` (`16.25rem` / `1fr` en `lg:`, navegación drill-down en móvil).
- **Componentes nuevos (`web/src/features/backlog/`)**:
  - `BacklogView.tsx`: cabecera `ViewHeader`, filtros de repo/estado, master-detail y sheets de creación/importación.
  - `BacklogList.tsx`: filas sobre lienzo continuo `surface` con divisores `1px border-subtle`, fases con contador `.num` (`done/total`) y specs hijas indentadas, prioridad mono (`P0..P3`), `SignalGlyph` de estado.
  - `BacklogDetail.tsx`: metadatos, render Markdown seguro (`react-markdown`) de `details_md`, lista de specs hijas (si es `phase`), barra de acciones (`Discutir en Discovery`, `Lanzar a fábrica`, `Editar`, `Eliminar`) y enlaces a sesión Discovery / tarea vinculada.
  - `BacklogItemSheet.tsx`: `Sheet` unificado para crear o editar `Feature` / `Phase` (título, tipo, fase padre opcional, prioridad, resumen, textarea Markdown `details_md`).
  - `BacklogLaunchSheet.tsx`: `Sheet` de lanzamiento a fábrica usando `LaunchConfigFields` + `Depende de`.
- **Extensión de `SessionChat.tsx` (Discovery)**:
  - Botón `Guardar en Backlog` en sesiones `ACTIVE` (con feedback inline y enlace al ítem guardado).
  - Bloque `// PROPUESTA DE DESGLOSE` cuando `session.latest_split.length > 0` con botón `Crear N specs en Backlog` (permitiendo desmarcar ítems antes de aceptar).

---

## 3. Seams Bajo Prueba (Estrategia TDD)

| Capa | Suite de Tests | Seam Público Verificado |
|---|---|---|
| Dominio + SQLite | `tests/test_backlog_store_and_service.py` | Migración idempotente desde Spec 16, CRUD `BacklogStorePort`, invariantes 1-nivel `phase -> feature`, cascada `DELETE`, `launch_item` (inyección de contexto padre + hijo + workflow/models/depends_on), sincronización de estado con `TaskStatus`. |
| Discovery + Split | `tests/test_backlog_discovery_integration.py` | `start_discovery_from_item` (reutilización sesión `ACTIVE`, prompt de Fase), `parse_discovery_response` con `---BACKLOG_SPLIT---` válido e inválido, `save_discovery_to_backlog` (update vinculado y creación desde sesión libre), `apply_discovery_split`. |
| Markdown + CLI | `tests/test_backlog_markdown_and_cli.py` | `parse_backlog_markdown` / `render_backlog_markdown` round-trip idempotente, protección anti-path-traversal, CLI `factory backlog list/add/show/remove/import/export`. |
| Web API + SSE | `tests/test_web_api_backlog.py` | Auth fail-closed `401`, CRUD `/api/backlog`, `/discuss`, `/launch`, `/import`, `/save-backlog`, `/apply-split`, emisión de evento `backlog_updated` en SSE y filtrado en `TelegramNotifier`. |
| Frontend Unit | `web/tests/unit/backlog.test.tsx` + `web/tests/unit/discovery.test.tsx` | `BacklogView` (4 estados `QueryState`, crear/editar/borrar, lanzar con workflow/modelos, discutir), `SessionChat` (`Guardar en Backlog` + `Crear N specs en Backlog`), MSW handlers reales. |
| Frontend E2E (*Agent Eyes*) | `web/tests/e2e/backlog.spec.ts` | Flujo completo en navegador real: `ariaSnapshot`, crear fase/feature, abrir en Discovery, guardar en backlog, lanzar a fábrica, `0` overflow horizontal en `375x812` y `1280x800`, `0` errores de consola. |
