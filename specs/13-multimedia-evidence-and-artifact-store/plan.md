# Plan Técnico: Spec 13 (`13-multimedia-evidence-and-artifact-store`)

> **Spec de referencia**: [`specs/13-multimedia-evidence-and-artifact-store/spec.md`](spec.md)

---

## 1. Architecture Alignment

Alineación estricta con [`docs/brain/architecture.md`](../../docs/brain/architecture.md):

- **Arquitectura Hexagonal (Reglas 1, 2, 4)**:
  - Dominio puro en `src/compass_factory/core/` (`models.py`, `verification.py`, `orchestrator.py`, `hygiene.py`) sin llamadas directas a sistema de archivos ni subprocesos; toda operación de disco de artefactos pasa por `ArtifactStorePort`.
  - Tipado explícito estricto y *Zero Personal Hardcoding*: las rutas y cuotas entran por `ArtifactsConfig` (`factory.yaml` / defaults relativos a `db_path.parent`).
- **TDD en Seams reales (Regla 3)**:
  - Tests unitarios y de integración reales en `tmp_path`: `LocalArtifactStore` contra ficheros/symlinks reales, `CascadeConfigLoader` contra YAMLs reales, `GitWorktreeManager.capture_unified_diff` contra repos Git reales, `SubprocessChecker` ejecutando comandos reales con `COMPASS_ARTIFACTS_DIR`, `SddPipelineOrchestrator`, `WorktreeHygieneService` y `CliRunner`.
- **Thin Client CLI (Regla 6)**:
  - `cli.py` solo instancia `LocalArtifactStore` desde `config.artifacts`, lo inyecta en `SddPipelineOrchestrator` y `WorktreeHygieneService`, y añade el comando de lectura `factory artifacts <task-id> [--json]` junto a la presentación en `factory status`.
- **Extensibilidad Abierta (Regla 7)**:
  - La recolección multimedia es 100 % agnóstica de framework E2E (`COMPASS_ARTIFACTS_DIR` + `scan_dirs` configurables), funcionando igual con Playwright, *Agent Eyes*, `e2e.com` o cualquier script custom.

---

## 2. ADR Gate

Consulta obligatoria a [`docs/brain/decisions/index.md`](../../docs/brain/decisions/index.md):

- **ADR-0001 (Arquitectura Hexagonal)**: Cumplido. Nuevo puerto `ArtifactStorePort` en `ports/artifact_store.py` y adaptador concreto `LocalArtifactStore` en `adapters/local_artifact_store.py`.
- **ADR-0002 (Pipeline FSM y Persistencia Dual)**: Cumplido. No se alteran los 7 estados de Nivel 1 ni el esquema de `factory.db` (`tasks.verification_evidence_json` ya soporta `artifacts`).
- **ADR-0003 (Control Center PWA y `ArtifactStore`)**: Implementa directamente la Decisión 1 del ADR 0003 (`ArtifactStorePort` desacoplado del worktree, contrato `COMPASS_ARTIFACTS_DIR`, snapshot acotado de diff y poda coordinada).

## 3. UI / Frontend Gate

- Esta Spec 13 **no** crea ni modifica interfaz visual web (HTML/CSS/React/Vue/Svelte). El UI Design Gate (`docs/brain/design.md` + `e2e_cmd` Playwright) se aplicará antes de la **Spec 15 (`15-control-center-pwa-ui`)**.

---

## 4. Diseño Detallado por Componente

### 4.1 Modelos y Configuración en Cascada (`core/models.py`, `adapters/config_loader.py`)
- En `core/models.py`:
  - `ArtifactsConfig`:
    - `root_dir: Path | None = None` (en `CascadeConfigLoader.load`, si es `None`, se resuelve a `(db_path.parent / "artifacts").resolve()`)
    - `max_file_bytes: int = 25_000_000`
    - `max_task_bytes: int = 100_000_000`
    - `max_files_per_task: int = 30`
    - `max_diff_bytes: int = 512_000`
    - `scan_dirs: tuple[str, ...] = ("test-results", "playwright-report", "artifacts")`
    - `retention_days: int = 7`
    - `auto_prune_on_complete: bool = False`
  - Añadir `artifacts: ArtifactsConfig = field(default_factory=ArtifactsConfig)` a `FactoryConfig`.
  - Extender `PruneReport` con campos con default retrocompatible: `artifacts_pruned: int = 0` y `artifacts_bytes_freed: int = 0`.
- En `adapters/config_loader.py`:
  - `_parse_artifacts(prev: ArtifactsConfig, raw: Any, *, base_dir: Path) -> ArtifactsConfig`: valida mapeo, enteros estrictos (`max_file_bytes > 0`, `max_task_bytes >= max_file_bytes` o `> 0`, `max_files_per_task >= 0`, `max_diff_bytes > 0`, `retention_days >= 0`), `scan_dirs` (lista de rutas relativas sin `..` ni absolutas), `auto_prune_on_complete` (booleano), y `root_dir` (resuelta respecto a `base_dir` si es relativa). Ante errores lanza `ConfigLoadError`.

### 4.2 Puerto y Adaptador de Almacén de Artefactos (`ports/artifact_store.py`, `adapters/local_artifact_store.py`)
- En `ports/artifact_store.py`:
  - Excepciones: `ArtifactStoreError(RuntimeError)`, `ArtifactSecurityError(ArtifactStoreError)`, `ArtifactNotFoundError(ArtifactStoreError)`.
  - `ArtifactStorePort(Protocol)`:
    - `prepare_staging_dir(self, task_id: str) -> Path`
    - `cleanup_staging_dir(self, task_id: str) -> None`
    - `collect_media_artifacts(self, task_id: str, source_dirs: Sequence[Path], *, clear_existing_media: bool = True) -> tuple[EvidenceArtifact, ...]`
    - `save_diff_snapshot(self, task_id: str, diff_text: str) -> EvidenceArtifact | None`
    - `list_artifacts(self, task_id: str) -> tuple[EvidenceArtifact, ...]`
    - `resolve_artifact_path(self, task_id: str, relative_path: str) -> Path`
    - `delete_media_artifacts(self, task_id: str) -> tuple[int, int]` (retorna `(files_deleted, bytes_freed)`, preservando `diff.patch`)
    - `delete_task_artifacts(self, task_id: str) -> tuple[bool, int]` (retorna `(deleted, bytes_freed)`)
    - `measure_task_artifacts_bytes(self, task_id: str) -> int`
    - `list_task_ids(self) -> tuple[str, ...]`
- En `adapters/local_artifact_store.py`:
  - Mapa estricto de extensiones multimedia permitidas:
    - `.png` -> `("screenshot", "image/png")`
    - `.webp` -> `("screenshot", "image/webp")`
    - `.jpg`, `.jpeg` -> `("screenshot", "image/jpeg")`
    - `.mp4` -> `("video", "video/mp4")`
    - `.webm` -> `("video", "video/webm")`
  - Validación estricta de `task_id` (regex seguro `^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$`, prohibiendo `..`, `/`, `\`, `.staging`).
  - Validación estricta de `relative_path` (`resolve_artifact_path`): rechaza rutas absolutas, `..`, `\`, `.staging`, y verifica tras `Path.resolve()` que el fichero final permanece estrictamente dentro de `<root_dir>/<task_id>/` y no es un symlink escapado.
  - En `collect_media_artifacts`:
    - Si `clear_existing_media=True`, borra ficheros multimedia previos del `<task_id>` manteniendo `diff.patch` (si existiera) y `.staging`.
    - Recorre `source_dirs` en orden determinista (ordenando rutas relativas POSIX), ignora directorios inexistentes, symlinks (para evitar lecturas fuera del sandbox), ficheros de `0` bytes o `> max_file_bytes`.
    - Normaliza nombres seguros (evitando colisiones mediante prefijo numérico o sufijo `-2`, `-3` si dos subdirectorios generan el mismo nombre base).
    - Respeta `max_files_per_task` y `max_task_bytes` sin lanzar error.
  - En `save_diff_snapshot`:
    - Si `diff_text` está vacío (solo espacios), elimina `diff.patch` previo si existe y devuelve `None`.
    - Si excede `max_diff_bytes` en UTF-8, trunca limpiamente añadiendo `\n... [diff truncated]\n` garantizando `<= max_diff_bytes` (si `max_diff_bytes` es suficiente para el marcador).
    - Escribe `diff.patch` y devuelve `EvidenceArtifact(path="diff.patch", kind="diff", mime_type="text/x-diff", size_bytes=...)`.

### 4.3 `SubprocessChecker`, `GitWorktreeManager` y `core/verification.py`
- `ports/deterministic_checker.py` & `adapters/subprocess_checker.py`:
  - Añadir `extra_env: dict[str, str] | None = None` a `run_commands(...)`.
  - Mezclar `extra_env` con `_build_env_with_local_bin()` preservando `PATH`.
- `ports/worktree_manager.py` & `adapters/git_worktree.py`:
  - Añadir `capture_unified_diff(self, worktree_path: Path, base_ref: str = "HEAD", max_bytes: int = 512_000) -> str`.
  - Implementación real (`capture_worktree_unified_diff`): ejecuta `git -c core.quotePath=false diff --no-color --no-ext-diff <base_ref>` y añade en formato unified diff los ficheros untracked de texto (excluyendo binarios con byte nulo `\x00`), truncando limpiamente con `\n... [diff truncated]\n` si la salida en UTF-8 supera `max_bytes`.
- `core/verification.py`:
  - Añadir helper puro `merge_evidence_artifacts(existing: Sequence[EvidenceArtifact], incoming: Sequence[EvidenceArtifact], *, replace_kinds: frozenset[str] = frozenset()) -> tuple[EvidenceArtifact, ...]` para reemplazar limpiamente `screenshot`/`video` en re-intentos de `check` o `diff` en re-evaluaciones de `risk_gate` sin duplicar ni perder el resto.

### 4.4 Orquestador, Higiene y CLI (`core/orchestrator.py`, `core/hygiene.py`, `cli.py`)
- `core/orchestrator.py`:
  - Añadir parámetro opcional `artifact_store: ArtifactStorePort | None = None` en `SddPipelineOrchestrator.__init__`.
  - En `_run_command_stage`:
    - Si `self._artifact_store` existe, prepara `staging_dir = prepare_staging_dir(task.task_id)` y pasa `extra_env={"COMPASS_ARTIFACTS_DIR": str(staging_dir)}` a `self._checker.run_commands(...)` (usando `inspect.signature` o llamada defensiva si un fake antiguo no acepta `extra_env` para 100 % retrocompatibilidad).
    - En bloque `finally` tras `run_commands`: recolecta artefactos multimedia desde `[staging_dir, *(worktree_path / d for d in config.artifacts.scan_dirs)]` (tanto si `report.passed` es `True` como `False`), y llama a `cleanup_staging_dir(task.task_id)`.
    - Combina los artefactos con los previos (reemplazando `{"screenshot", "video"}` para reflejar el intento más reciente) y los guarda en `VerificationEvidence.artifacts`.
  - En `_run_gate_stage`:
    - Si `self._artifact_store` existe y el worktree manager soporta `capture_unified_diff`: captura el diff contra `base_ref` con `max_bytes=config.artifacts.max_diff_bytes`, llama a `save_diff_snapshot(task.task_id, diff_text)` y fusiona `diff.patch` en `evidence.artifacts` (`replace_kinds={"diff"}`), preservando todos los `screenshot`/`video`.
  - En `_finalize_completed`:
    - Si `self._artifact_store` existe y `config.artifacts.auto_prune_on_complete` es `True`: llama a `delete_media_artifacts(task.task_id)` y actualiza `VerificationEvidence.artifacts` en SQLite eliminando los `screenshot`/`video` borrados (conservando `diff.patch`).
- `core/hygiene.py`:
  - Añadir parámetro opcional `artifact_store: ArtifactStorePort | None = None` en `WorktreeHygieneService.__init__`.
  - En `prune(..., prune_artifacts: bool = True, artifact_retention_days: int | None = None)`:
    - Si `self._artifact_store` está configurado y `prune_artifacts` es `True`, recorre `list_task_ids()`:
      - Si la tarea está en `_ACTIVE_STATUSES` → **nunca** podar.
      - Si no existe en SQLite → podar solo si `include_orphans=True`.
      - Si es terminal (`COMPLETED`, `FAILED`, `CANCELLED`) → podar solo si `effective_retention == 0` o `updated_at < artifact_cutoff`.
      - En `dry_run=True`, suma `artifacts_pruned += 1` y `artifacts_bytes_freed += measure_task_artifacts_bytes(tid)` sin borrar; en ejecución real llama a `delete_task_artifacts(tid)`.
- `cli.py`:
  - Helper `_build_artifact_store(config)` -> `LocalArtifactStore(config.artifacts)` cableado en `_build_orchestrator` y `prune_command`.
  - Nuevo subcomando `factory artifacts <task_id> [--db] [--config] [--json]` (delegando en `SqliteTaskStore` + `LocalArtifactStore`).
  - Mostrar resumen/lista de artefactos en `factory status <task_id>` y en `--json`.

---

## 5. Seams bajo Prueba (`tests/`)

1. **`tests/test_artifact_store_and_config.py`** *(CA-1, CA-2)*:
   - Defaults y cascada/validación de `ArtifactsConfig` (`ConfigLoadError` en valores inválidos, `retention_days=7`, `auto_prune_on_complete=False`).
   - `LocalArtifactStore`: recolección desde staging + subdirectorios con colisiones de nombre, filtrado de no-multimedia/vacíos/symlinks inseguros, cuotas (`max_file_bytes`, `max_task_bytes`, `max_files_per_task`), `save_diff_snapshot` (truncado determinista), `delete_media_artifacts` preservando `diff.patch`, y rechazo `ArtifactSecurityError` ante path traversal.
2. **`tests/test_diff_and_checker_artifacts.py`** *(CA-3, CA-4)*:
   - `SubprocessChecker.run_commands(..., extra_env={"COMPASS_ARTIFACTS_DIR": ...})` ejecutando comandos reales que escriben PNG/MP4 en `COMPASS_ARTIFACTS_DIR`.
   - `GitWorktreeManager.capture_unified_diff` sobre repositorio Git real en `tmp_path` (modificados, nuevos untracked, binarios omitidos, truncado limpio por `max_bytes`).
   - `merge_evidence_artifacts` y formateo en `core/verification.py`.
3. **`tests/test_orchestrator_hygiene_and_cli_artifacts.py`** *(CA-3, CA-4, CA-5, CA-6)*:
   - Flujo end-to-end del orquestador con `e2e_cmd` real escribiendo PNG/MP4 (en fallo y en re-intento exitoso), verificando persistencia en `tasks.verification_evidence_json`, `events.jsonl`, `diff.patch` en `risk_gate`, permanencia tras eliminar worktree, y `auto_prune_on_complete=True` limpiando media y manteniendo `diff.patch`.
   - `WorktreeHygieneService.prune` con artefactos de tareas activas, recientes, vencidas y huérfanas (en `dry_run=True` y real).
   - CLI `factory artifacts <task-id> [--json]`, `factory status <task-id> [--json]` y `factory prune`.
