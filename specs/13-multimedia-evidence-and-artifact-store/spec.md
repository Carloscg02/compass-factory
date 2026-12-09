# Spec 13: Evidencia Visual Multimedia y Almacén Persistente de Artefactos (`13-multimedia-evidence-and-artifact-store`)

**Estado**: Implementado y Auditado (APPROVED)  
**Fase**: Fase 4 — Compass Control Center (PWA) y Validación Visual Multimedia (primer bloque vertical de Fase 4).  
**Base de Diseño**: `docs/PRODUCT_INTENT.md` (Decisiones 10 y 11), `docs/brain/architecture.md` (Reglas 1–7) y `docs/brain/decisions/0003-control-center-pwa-and-multimedia-evidence.md`.

---

## 1. Problema y Alcance Funcional

En la Spec 11 se definió el contrato `VerificationEvidence.artifacts: tuple[EvidenceArtifact, ...]` (`path`, `kind`, `mime_type`, `size_bytes`) y se conectó `e2e_cmd` en los cuatro workflows nativos (`sdd`, `odd`, `compass-odd`, `odd-no-rdd`), pero hoy `artifacts` siempre queda vacío `()`:

1. Cuando `e2e_cmd` (Playwright, *Agent Eyes*, `e2e.com` u otro runner E2E) genera capturas (`*.png`, `*.webp`, `*.jpg`/`*.jpeg`) o vídeos (`*.mp4`, `*.webm`), esos ficheros quedan dentro del `git worktree` efímero (p. ej. `test-results/`, `playwright-report/`) y **se pierden** cuando `factory prune` elimina el worktree o cuando se re-ejecuta una etapa.
2. Si una herramienta visual escribe capturas sin estar en `.gitignore`, puede ensuciar `git status`, inflar el diff y contaminar `auto_commit`.
3. Para el futuro visor de diffs de la PWA (Specs 14–15), cuando el worktree se poda o la rama se elimina tras un auto-merge, ya no es posible consultar el *unified diff* a menos que exista un snapshot acotado persistido junto a la tarea.

Esta **Spec 13** cierra la capa de dominio, puertos y adaptadores de evidencia multimedia y snapshots de diff —de forma 100 % agnóstica de herramienta E2E y sin añadir todavía servidor HTTP ni frontend— dejando todos los datos listos para que la Spec 14 (`factory serve`) los sirva directamente:

1. **Configuración declarativa `ArtifactsConfig` (`factory.yaml` + cascada)**:
   - Nueva sección opcional `artifacts:` en `FactoryConfig` (con valores por defecto seguros si se omite):
     - `root_dir`: ruta raíz de artefactos (por defecto `<db_path.parent>/artifacts`).
     - `max_file_bytes`: tamaño máximo por fichero multimedia (defecto `25_000_000` / 25 MB).
     - `max_task_bytes`: cuota máxima acumulada por tarea (defecto `100_000_000` / 100 MB).
     - `max_files_per_task`: tope de ficheros multimedia recolectados por tarea (defecto `30`).
     - `max_diff_bytes`: límite del snapshot *unified diff* (`diff.patch`, defecto `512_000` / 512 KB).
     - `scan_dirs`: tupla de subdirectorios relativos al worktree inspeccionados tras `e2e_cmd` (defecto `("test-results", "playwright-report", "artifacts")`).
     - `retention_days`: días de retención por defecto para poda de artefactos de tareas terminales (defecto `7`).
     - `auto_prune_on_complete`: booleano opcional (defecto `False`); cuando vale `True`, al pasar la tarea a `COMPLETED` elimina automáticamente los artefactos multimedia pesados (`screenshot`/`video`) conservando `diff.patch` hasta que venza `retention_days` y sincronizando `VerificationEvidence.artifacts` con lo que queda en disco.
2. **Puerto `ArtifactStorePort` y adaptador `LocalArtifactStore`**:
   - Persistencia determinista bajo `<artifacts_root>/<task_id>/` con validación estricta anti-*path-traversal* (rechaza `..`, separadores inválidos, rutas absolutas y symlinks que escapen del directorio raíz autorizado).
   - **Directorio de staging aislado fuera del worktree (`prepare_staging_dir`)**: crea `<artifacts_root>/<task_id>/.staging` para inyectarlo como `COMPASS_ARTIFACTS_DIR` al ejecutar comandos de verificación, permitiendo que Playwright / `e2e.com` / scripts escriban capturas y vídeos sin ensuciar `git status`.
   - **Recolección segura y agnóstica (`collect_media_artifacts`)**: escanea el directorio de staging y las rutas `scan_dirs` existentes dentro del worktree buscando únicamente extensiones multimedia permitidas (`png`, `webp`, `jpg`, `jpeg` → `kind="screenshot"`; `mp4`, `webm` → `kind="video"`), ignora symlinks inseguros y ficheros vacíos o mayores a `max_file_bytes`, aplica orden determinista y límites `max_files_per_task` / `max_task_bytes` sin abortar el pipeline, asigna nombres seguros sin colisiones (normalizados en POSIX dentro de `<task_id>/`) y devuelve `tuple[EvidenceArtifact, ...]`.
   - **Snapshot acotado de diff (`save_diff_snapshot`)**: persiste el *unified diff* en `<artifacts_root>/<task_id>/diff.patch` (`kind="diff"`, `mime_type="text/x-diff"`), truncando limpiamente con marcador explícito cuando supera `max_diff_bytes`.
   - **Lectura segura para CLI y futura API (`list_artifacts`, `resolve_artifact_path`, `delete_task_artifacts`, `list_task_ids`)**: resolución estricta dentro de `<artifacts_root>/<task_id>/` lanzando error dedicado ante intentos de escape o inexistencia.
3. **Inyección de `COMPASS_ARTIFACTS_DIR` en `DeterministicCheckerPort` / `SubprocessChecker`**:
   - Extensión retrocompatible `extra_env: dict[str, str] | None = None` en `DeterministicCheckerPort.run_commands` y `SubprocessChecker.run_commands`, propagando `COMPASS_ARTIFACTS_DIR` al entorno de `execute_subprocess`.
   - `SddPipelineOrchestrator._run_command_stage` prepara el staging, pasa `COMPASS_ARTIFACTS_DIR`, recolecta artefactos multimedia tras ejecutar los checks (incluso cuando un test E2E falla —precisamente los pantallazos/vídeos de fallo son los más valiosos para depurar—), limpia `.staging` y guarda `VerificationEvidence.artifacts` en SQLite y `events.jsonl`.
4. **Captura de *Unified Diff* en `WorktreeManagerPort` / `GitWorktreeManager` y persistencia en `risk_gate`**:
   - Nuevo método `capture_unified_diff(worktree_path: Path, base_ref: str = "HEAD", max_bytes: int = 512_000) -> str` en `WorktreeManagerPort` y `GitWorktreeManager`, generando `git diff --no-color <base_ref>` (incluyendo ficheros nuevos aún no commiteados o cambios ya commiteados frente a `base_ref`) con truncado limpio y determinista si excede `max_bytes`.
   - En `SddPipelineOrchestrator._run_gate_stage`: captura el *unified diff*, lo persiste mediante `ArtifactStorePort.save_diff_snapshot`, y combina de forma idempotente (sin duplicar entradas ni perder capturas/vídeos previos) el artefacto `diff.patch` junto a los artefactos multimedia en `VerificationEvidence.artifacts`.
5. **Poda coordinada en `WorktreeHygieneService` (`factory prune`)**:
   - Extender `WorktreeHygieneService` con `artifact_store: ArtifactStorePort | None = None` para podar directorios de artefactos huérfanos o de tareas terminales (`COMPLETED`, `FAILED`, `CANCELLED`) vencidas según `artifact_retention_days` (respetando `--dry-run`, sin borrar jamás artefactos de tareas activas `QUEUED`, `RUNNING`, `PAUSED_COOLDOWN`, `AWAITING_APPROVAL`).
   - Extender `PruneReport` con contadores retrocompatibles (`artifacts_pruned: int = 0`, `artifacts_bytes_freed: int = 0`).
6. **Superficies de lectura (`core/verification.py` y `cli.py`)**:
   - Nuevo subcomando *thin client* `factory artifacts <task-id> [--json]` para listar los artefactos persistidos de una tarea (`path`, `kind`, `mime_type`, `size_bytes`, `resolved_path`).
   - Enriquecer `factory status <task-id> [--json]` para mostrar los artefactos recogidos (`screenshots`, `videos`, `diff`), y asegurar que `format_pr_evidence_markdown` y `format_evidence_compact_summary` reportan limpiamente los artefactos sin ruido excesivo.

---

## 2. Fuera de Alcance (Non-Goals)

Queda explícitamente fuera de esta Spec 13:

- Servidor HTTP, FastAPI/Uvicorn, endpoints `/api/*`, streaming SSE y soporte HTTP `Range` (`206`) para vídeos MP4 (corresponden a **Spec 14 — `14-control-center-api-and-streaming`**).
- Interfaz web PWA, React/Vite/Tailwind y *UI Design Gate* (corresponden a **Spec 15 — `15-control-center-pwa-ui`**).
- Envío de archivos multimedia binarios a Telegram (`send_photo` / `send_video`); Telegram sigue mostrando el resumen textual compacto (`artifacts=N`).
- Instalación de navegadores Playwright en la imagen Docker del runner (cada repo gestiona su propio `e2e_cmd`; el contrato de esta Spec funciona con cualquier herramienta que produzca PNG/WebP/JPG/MP4/WebM).
- Modificaciones de esquema SQLite: `tasks.verification_evidence_json` ya almacena `artifacts` desde la Spec 11, por lo que no se requiere nueva migración de columnas.

---

## 3. Criterios de Aceptación (`CA-1` a `CA-6`)

### `CA-1` — Configuración Declarativa `ArtifactsConfig` en Cascada
- **Dado** un `factory.yaml` sin bloque `artifacts:`, **cuando** `CascadeConfigLoader.load(...)` resuelve la configuración, **entonces** `config.artifacts` toma defaults seguros (`root_dir = config.db_path.parent / "artifacts"`, `max_file_bytes = 25_000_000`, `max_task_bytes = 100_000_000`, `max_files_per_task = 30`, `max_diff_bytes = 512_000`, `scan_dirs = ("test-results", "playwright-report", "artifacts")`, `retention_days = 7`, `auto_prune_on_complete = False`).
- **Dado** un `factory.yaml` global o por repositorio que define `artifacts:` (rutas relativas o overrides numéricos), **entonces** se aplica la precedencia de cascada habitual y se rechazan valores negativos o no válidos con `ConfigLoadError`.

### `CA-2` — `LocalArtifactStore`: Recolección Multimedia Segura, Límites y Anti-Traversal
- **Dado** un directorio de staging (`COMPASS_ARTIFACTS_DIR`) y/o subdirectorios del worktree (`test-results/`, `playwright-report/`) con ficheros `.png`, `.webp`, `.jpg`, `.mp4`, `.webm` y ficheros no multimedia (`.log`, `.html`, `.js`, vacíos `0 B`, symlinks que apuntan fuera del directorio):
  - `LocalArtifactStore.collect_media_artifacts(...)` copia **únicamente** ficheros regulares multimedia permitidos y no vacíos dentro de `<artifacts_root>/<task_id>/`, preservando unicidad de nombres (sin sobreescribir colisiones entre subdirectorios) y devolviendo `tuple[EvidenceArtifact, ...]` ordenado determinísticamente con `kind` (`"screenshot"` | `"video"`), `mime_type` correcto y `size_bytes` real.
  - Los ficheros que superan `max_file_bytes` o exceden `max_task_bytes` / `max_files_per_task` se omiten limpiamente sin lanzar excepción ni corromper los ya copiados.
  - Cualquier intento de acceso con `task_id` o `relative_path` malicioso (`..`, rutas absolutas `/etc/passwd`, `\\`, symlinks fuera de `<artifacts_root>/<task_id>`) es rechazado con `ArtifactSecurityError` (o `ArtifactNotFoundError` si no existe).

### `CA-3` — Inyección de `COMPASS_ARTIFACTS_DIR` y Persistencia de Evidencia en Éxito y Fallo
- **Dado** una etapa `command` que ejecuta `e2e_cmd` (u otro comando configurado) con `ArtifactStorePort` conectado en `SddPipelineOrchestrator`:
  - `SubprocessChecker.run_commands` inyecta `COMPASS_ARTIFACTS_DIR=<staging_dir>` en el entorno del subproceso.
  - Si el comando genera PNG/MP4 en `COMPASS_ARTIFACTS_DIR` **o** en `test-results/` dentro del worktree, los artefactos quedan copiados a `<artifacts_root>/<task_id>/`, el directorio `.staging` se limpia tras recolectar, y `VerificationEvidence.artifacts` se persiste en `tasks.verification_evidence_json` (SQLite) y se emite en `NotificationEvent.evidence` (`events.jsonl`).
  - Esto ocurre tanto cuando `e2e_cmd` pasa (`PASS`) como cuando falla (`FAIL`), garantizando evidencia visual de fallos; y si la etapa `command` se re-ejecuta en un segundo intento tras corrección del Builder, los artefactos multimedia reflejan el intento más reciente sin dejar restos obsoletos.

### `CA-4` — Captura de *Unified Diff* y Snapshot Persistido (`diff.patch`)
- **Dado** un worktree Git real con cambios rastreados y/o nuevos archivos respecto a `base_ref`:
  - `GitWorktreeManager.capture_unified_diff(worktree_path, base_ref=..., max_bytes=...)` devuelve un *unified diff* válido sin códigos ANSI; si supera `max_bytes`, lo trunca de forma determinista con un aviso explícito (`... [diff truncated]`).
- **Cuando** una tarea alcanza `risk_gate` en `SddPipelineOrchestrator`:
  - Se guarda `diff.patch` mediante `ArtifactStorePort.save_diff_snapshot(task_id, diff_text)` y se añade como `EvidenceArtifact(path="diff.patch", kind="diff", mime_type="text/x-diff", size_bytes=...)` dentro de `VerificationEvidence.artifacts`, **preservando intactos** los `screenshot`/`video` recolectados en la etapa `command` anterior y sin duplicar `diff.patch` en re-evaluaciones.
  - Tras eliminar el worktree (p. ej. vía `factory prune`), `diff.patch` y las capturas/vídeos siguen accesibles desde `ArtifactStorePort`.

### `CA-5` — Higiene y Poda Coordinada de Artefactos (`WorktreeHygieneService`, `auto_prune_on_complete` y `factory prune`)
- **Dado** artefactos almacenados para tareas en distintos estados (`RUNNING`, `AWAITING_APPROVAL`, `COMPLETED` reciente dentro de retención, `COMPLETED`/`FAILED`/`CANCELLED` vencida y un directorio huérfano sin tarea en SQLite):
  - `WorktreeHygieneService.prune(..., artifact_store=...)` **nunca** elimina artefactos de tareas activas ni de tareas dentro de `artifact_retention_days`.
  - Elimina directorios de tareas terminales vencidas (y huérfanos solo cuando `include_orphans=True`), actualizando `PruneReport.artifacts_pruned` y `PruneReport.artifacts_bytes_freed`.
  - En modo `dry_run=True`, contabiliza los artefactos que se podarían sin borrar ningún archivo en disco.
- **Dado** `config.artifacts.auto_prune_on_complete = True`, **cuando** una tarea finaliza como `COMPLETED` en `SddPipelineOrchestrator`, **entonces** se eliminan automáticamente sus artefactos multimedia (`screenshot`/`video`) preservando `diff.patch` y actualizando `VerificationEvidence.artifacts` en SQLite.

### `CA-6` — Visibilidad en CLI (`factory artifacts`, `factory status --json`) y Retrocompatibilidad
- **Cuando** se ejecuta `factory artifacts <task-id>` (con y sin `--json`):
  - Lista los artefactos persistidos de la tarea (`path`, `kind`, `mime_type`, `size_bytes` y ruta absoluta resuelta en `--json`), devolviendo salida vacía limpia si no hay artefactos y error controlado si la tarea no existe.
- **Cuando** se ejecuta `factory status <task-id> --json`:
  - Incluye `verification_evidence.artifacts` poblado con `screenshot`/`video`/`diff`.
- Toda la suite existente (`pytest`, `ruff check`, `compass check`) pasa sin regresiones y cualquier fake existente de `DeterministicCheckerPort`, `WorktreeManagerPort` o `SddPipelineOrchestrator` sin `artifact_store` sigue funcionando al 100 %.

---

## 4. Seams Preliminares

1. **Dominio puro (`src/compass_factory/core/`)**:
   - `models.py`: `ArtifactsConfig`, campo `artifacts: ArtifactsConfig` en `FactoryConfig`, campos `artifacts_pruned` / `artifacts_bytes_freed` en `PruneReport`.
   - `verification.py`: helpers puros para fusionar artefactos de forma idempotente (`merge_evidence_artifacts`) y formateo limpio en `format_pr_evidence_markdown` / `format_evidence_compact_summary`.
   - `orchestrator.py`: inyección opcional `artifact_store: ArtifactStorePort | None = None`, cableado en `_run_command_stage` (`COMPASS_ARTIFACTS_DIR` + recolección) y `_run_gate_stage` (`capture_unified_diff` + `save_diff_snapshot`).
   - `hygiene.py`: parámetro opcional `artifact_store: ArtifactStorePort | None = None` y poda segura en `WorktreeHygieneService.prune`.
2. **Puertos (`src/compass_factory/ports/`)**:
   - Nuevo `artifact_store.py`: `ArtifactStorePort` (`Protocol`), `ArtifactStoreError`, `ArtifactSecurityError`, `ArtifactNotFoundError`.
   - `deterministic_checker.py`: parámetro opcional `extra_env: dict[str, str] | None = None` en `run_commands`.
   - `worktree_manager.py`: método `capture_unified_diff(worktree_path, base_ref="HEAD", max_bytes=512_000) -> str`.
3. **Adaptadores (`src/compass_factory/adapters/`)**:
   - Nuevo `local_artifact_store.py`: `LocalArtifactStore` (validación anti-traversal, MIME/extensión, cuotas, staging, `diff.patch`, resolución y borrado seguro).
   - `config_loader.py`: parseo y validación en cascada del bloque `artifacts:`.
   - `subprocess_checker.py`: propagación de `extra_env` (`COMPASS_ARTIFACTS_DIR`).
   - `git_worktree.py`: implementación real de `capture_unified_diff` sobre repos Git reales.
4. **Adaptador de entrada CLI (`src/compass_factory/cli.py`)**:
   - Cableado de `LocalArtifactStore` en el orquestador y en `factory prune`, nuevo subcomando *thin client* `factory artifacts <task-id> [--json]` y detalle de artefactos en `factory status <task-id>`.
