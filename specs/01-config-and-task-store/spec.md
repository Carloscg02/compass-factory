# Especificación (Spec): `01-config-and-task-store`

- **ID de Feature**: `01-config-and-task-store`
- **Estado**: Aprobado para implementación TDD
- **Objetivo**: Establecer el paquete Python instalable `compass-factory` (`src/compass_factory/`, CLI `factory`), el modelo de **Pipeline Enchufable en 2 Niveles** (`TaskStatus` fijo de 7 estados + `stages` declarativos configurables para incluir/excluir fases futuras como ciberseguridad sin tocar código ni SQLite), el cargador de configuración en cascada (`load_factory_config`: defaults -> `factory.yaml` global -> `docs/brain/architecture.md` de `compass-harness` -> `factory.yaml` por repositorio) más `factory.example.yaml`, y el almacén transaccional en SQLite WAL (`SqliteTaskStore` sobre `factory.db`) orientado a cola.

---

## 1. Alcance Funcional (Qué vamos a construir)

1. **Empaquetado, SDK Queue-First, CLI Thin Client y Plantilla Open-Source (`pyproject.toml`, `factory.example.yaml`, `cli.py`)**:
   - Paquete `compass-factory` (`0.1.0`, Python `>=3.12`) con layout `src/compass_factory/`, diseñado como SDK Python orientado a cola (*Queue-First*) donde `cli.py` es un *thin client* sin lógica de negocio (reutilizable por un futuro `factory worker`, Telegram, Webhooks o MCP).
   - *Entry point* `factory = "compass_factory.cli:app"` (`typer`, `rich`, `pyyaml`).
   - Flags globales `--version` / `-v` (`compass-factory v0.1.0`) y `--help`.
   - Archivo `factory.example.yaml` en la raíz del repositorio con configuración estándar genérica (sin rutas ni proyectos personales), documentando cómo activar, desactivar o añadir fases declarativas en `stages`.

2. **Modelo de 2 Niveles: `TaskStatus` (Ciclo de Vida) + `PipelineStageConfig` (Fases Enchufables)**:
   - **Nivel 1 — `TaskStatus` (7 estados invariantes en SQLite)**: `QUEUED`, `RUNNING`, `PAUSED_COOLDOWN`, `AWAITING_APPROVAL`, `COMPLETED`, `FAILED`, `CANCELLED`.
     - `validate_status_transition(current: TaskStatus, target: TaskStatus) -> None` permite el ciclo de vida válido (`QUEUED -> RUNNING | CANCELLED | FAILED`, `RUNNING -> PAUSED_COOLDOWN | AWAITING_APPROVAL | COMPLETED | FAILED | CANCELLED`, `PAUSED_COOLDOWN -> RUNNING | FAILED | CANCELLED`, `AWAITING_APPROVAL -> RUNNING | COMPLETED | FAILED | CANCELLED`) y lanza `InvalidStateTransitionError` ante saltos ilegales (p. ej. `QUEUED -> COMPLETED` o salir de un estado terminal `COMPLETED`, `FAILED`, `CANCELLED`).
   - **Nivel 2 — `StageKind` y `PipelineStageConfig` (`core/models.py`, `core/fsm.py`)**:
     - `StageKind`: `AGENT` (`"agent"`), `COMMAND` (`"command"`), `GATE` (`"gate"`).
     - `PipelineStageConfig`: `id: str`, `kind: StageKind`, `enabled: bool = True`, `role: str | None = None`, `skills: tuple[str, ...] = ()`, `commands: tuple[str, ...] = ()`, `read_only: bool = False`, `on_failure_goto: str | None = None`, `on_escalate_goto: str | None = None`, `max_retries: int = 3`.
     - `DEFAULT_PIPELINE_STAGES`: secuencia SDD base (`spec`, `build`, `check`, `code_audit`, `consolidate`, `risk_gate`).
     - `validate_pipeline_stages(stages)` valida: al menos 1 fase activa, sin `id` duplicados, toda fase `agent` tiene `role` no vacío, y cualquier `on_failure_goto` / `on_escalate_goto` apunta a una fase existente y activa (`enabled=True`), lanzando `InvalidPipelineConfigError` si falla.
     - `get_first_enabled_stage(stages)` y `resolve_next_stage(stages, current_stage_id, outcome="success"|"failure"|"escalate") -> PipelineStageConfig | None` navegan las fases activas saltando automáticamente las fases con `enabled=False` y redirigiendo en `failure` / `escalate`.

3. **Cargador de Configuración en Cascada (`adapters/config_loader.py`)**:
   - Función `load_factory_config(repo_path: Path, global_config_path: Path | None = None) -> FactoryConfig` con precedencia estricta:
     1. Defaults genéricos en memoria (*Zero Personal Hardcoding*, incluyendo `worktree_setup_cmd = "N/A"` y `DEFAULT_PIPELINE_STAGES`).
     2. `factory.yaml` global (si existe).
     3. Extracción automática desde `<repo_path>/docs/brain/architecture.md` de `compass-harness` (`Unit & Integration Tests`, `Static / Lint Gate`, `E2E / Browser UI Tests`).
     4. `<repo_path>/factory.yaml` opcional por repositorio (sobreescribe comandos incluyendo `worktree_setup_cmd`, routing de roles, política de riesgo, lista completa `stages` o `stage_overrides` por `id` para activar/desactivar fases en un proyecto concreto).

4. **Almacén SQLite WAL como Cola de Trabajo (`adapters/sqlite_store.py`)**:
   - Clase `SqliteTaskStore` implementando `TaskStorePort`.
   - Activa `PRAGMA journal_mode=WAL` y `PRAGMA foreign_keys=ON`.
   - Tablas `tasks` (`status`, `current_stage`, `paused_from_stage`, `retry_after`, acumulados de tokens/coste, `worktree_path`, `branch_name`, `error`) y `step_runs` (`stage_id: str`, `role`, `runner`, `model`, `attempt`, `exit_code`, `status`, `duration_sec`, `input_tokens`, `output_tokens`, `cached_tokens`, `cost_usd`, `summary`, `error`).
   - Operaciones atómicas: `create_task`, `get_task`, `list_tasks`, `transition_task`, `pause_for_cooldown`, `resume_from_cooldown`, `claim_next_runnable_task(now_iso)`, `record_step_run`, `list_step_runs`.

5. **Subcomandos CLI Operacionales (`factory config`, `factory status`)**:
   - `factory config --repo <path> [--global-config <path>] [--json]`: muestra la configuración efectiva resuelta (incluyendo `stages` activos).
   - `factory status [task_id] [--db <path>]`: lista las tareas registradas o muestra el detalle e historial de `step_runs` de una tarea concreta.

---

## 2. Fuera de Alcance (Qué NO entra en esta Spec)

- Creación/limpieza de `git worktree` y adaptadores `AgyCliRunner` / `OpenCodeCliRunner` (`Spec 02: 02-worktree-and-agent-runners`).
- Orquestación completa `factory run` / `factory resume`, `RiskGate` sobre `git diff` y `compass check` subprocess (`Spec 03: 03-sdd-pipeline-orchestrator`).
- Contenedores Docker ARM64, Bot de Telegram y sincronización con el `Factory Brain` privado (Fases 2–4).

---

## 3. Criterios de Aceptación (Requisitos para TDD)

- **CA-1 (Paquete y CLI base)**: `compass_factory.__version__ == "0.1.0"`, y ejecutar `factory --version`, `factory -v` o `factory --help` devuelve código de salida `0` imprimiendo `"compass-factory v0.1.0"` o la ayuda general respectivamente.
- **CA-2 (Cascada de Configuración, Stages Enchufables y compatibilidad con `compass-harness`)**: `load_factory_config(repo_path, global_config_path)` respeta la precedencia `defaults < global factory.yaml < docs/brain/architecture.md < repo factory.yaml`. Extrae automáticamente `test_cmd`, `lint_cmd` y `e2e_cmd` desde `docs/brain/architecture.md` si existen, soporta `worktree_setup_cmd` (default `"N/A"`), permite configurar `stages` personalizados (p. ej. añadir fases futuras de ciberseguridad `security_sast` y `security_audit` con `skills: ["cybersecurity-review"]`) o `stage_overrides` (`enabled: false` para excluir una fase en un repositorio), y valida el grafo de fases al cargar (lanzando `ConfigLoadError` / `InvalidPipelineConfigError` si es inválido).
- **CA-3 (Regla Zero Personal Hardcoding)**: Los valores por defecto de `FactoryConfig` y `factory.example.yaml` no contienen rutas de usuario (`/home/<user>`), IPs ni nombres de proyectos personales; todas las rutas, roles y fases vienen parametrizadas.
- **CA-4 (Pipeline Enchufable en 2 Niveles)**: `TaskStatus` define los 7 estados fijos (`QUEUED`, `RUNNING`, `PAUSED_COOLDOWN`, `AWAITING_APPROVAL`, `COMPLETED`, `FAILED`, `CANCELLED`) y `validate_status_transition` rechaza transiciones ilegales con `InvalidStateTransitionError`. `validate_pipeline_stages` y `resolve_next_stage(stages, current_stage_id, outcome)` resuelven la siguiente fase activa (saltando fases con `enabled=False`, devolviendo `None` tras la última fase activa en `success`, y saltando a `on_failure_goto` / `on_escalate_goto` cuando corresponda).
- **CA-5 (Pausa, Reanudación y Despertar en Cola `PAUSED_COOLDOWN`)**: `create_task` crea una tarea en `QUEUED` apuntando a `current_stage` (por defecto la primera fase activa). Al pausar una tarea en `RUNNING` hacia `PAUSED_COOLDOWN`, `SqliteTaskStore` persiste `paused_from_stage = current_stage` y `retry_after`. Al reanudar (`resume_from_cooldown`), vuelve a `RUNNING` en ese mismo `paused_from_stage` limpiando `paused_from_stage` y `retry_after`. Además, `claim_next_runnable_task(now_iso)`:
  1. Si existe una tarea en `PAUSED_COOLDOWN` con `retry_after <= now_iso`, la reanuda atómicamente a `RUNNING` en su `paused_from_stage` original (limpiando `paused_from_stage` y `retry_after`) y la retorna.
  2. Si está en `PAUSED_COOLDOWN` pero su `retry_after > now_iso`, **no** la reclama todavía.
  3. Si no hay tareas con cooldown vencido, toma la tarea más antigua en `QUEUED` (FIFO por `created_at`), la pasa atómicamente a `RUNNING` en su `current_stage` y la retorna.
  4. Si no hay tareas ejecutables, retorna `None`.
- **CA-6 (Persistencia SQLite WAL y Trazabilidad de Pasos/Tokens)**: `SqliteTaskStore` habilita `WAL`, persiste `tasks` y `step_runs` (`stage_id: str` libre soportando cualquier fase futura como `"security_audit"`, `role`, `runner`, `model`, `attempt`, `exit_code`, `status`, `duration_sec`, `input_tokens`, `output_tokens`, `cached_tokens`, `cost_usd`, `summary`, `error`), y actualiza de forma atómica los totales acumulados de tokens y coste en la tarea padre.
- **CA-7 (Subcomandos CLI `factory config` y `factory status`)**: `factory config --repo <path> [--json]` muestra la configuración efectiva resuelta (incluyendo los `stages`, código `0`), y `factory status [task_id] --db <path>` lista tareas o muestra los detalles/`step_runs` de una tarea existente (código `0`), devolviendo código distinto de `0` con mensaje claro si `task_id` o `--repo` no existen.

---

## 4. Identificación Preliminar de Seams

1. **Seam 1 (`core.fsm` + `SqliteTaskStore`)**: `validate_status_transition`, `validate_pipeline_stages`, `resolve_next_stage` y el contrato público de `SqliteTaskStore` (`create_task / get_task / list_tasks / transition_task / pause_for_cooldown / resume_from_cooldown / claim_next_runnable_task / record_step_run / list_step_runs`) sobre una BD SQLite real en `tmp_path`.
2. **Seam 2 (`load_factory_config`)**: Contrato público `load_factory_config(repo_path, global_config_path)` sobre árboles reales de archivos temporales (`factory.yaml` + `docs/brain/architecture.md`), incluyendo `stages`, `stage_overrides` y `worktree_setup_cmd`.
3. **Seam 3 (`compass_factory.cli:app`)**: Invocación real vía `typer.testing.CliRunner` de `--version`, `config` y `status` (más comprobación del binario `factory` instalado en `.venv`).
