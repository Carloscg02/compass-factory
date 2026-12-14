# Módulo Vertical: `multimedia-evidence-and-artifact-store` (`Spec 13`)

> **Spec de referencia**: [`specs/13-multimedia-evidence-and-artifact-store/spec.md`](../../../specs/13-multimedia-evidence-and-artifact-store/spec.md)  
> **Estado**: Implementado, verificado (`330 passed` totales) y auditado (`VERDICT: APPROVED`).

---

## 1. Capacidad Funcional
Cierre de la capa de persistencia de evidencias visuales multimedia y snapshots de diff en disco local (`<state_dir>/artifacts/<task_id>/`), desacoplada del ciclo de vida efímero de `git worktree` y lista para ser servida por el Control Center PWA (Specs 14–15):

1. **Configuración Declarativa `ArtifactsConfig` (`factory.yaml` + cascada)**:
   - Defaults seguros (`root_dir = db_path.parent / "artifacts"`, `max_file_bytes = 25 MB`, `max_task_bytes = 100 MB`, `max_files_per_task = 30`, `max_diff_bytes = 512 KB`, `scan_dirs = ("test-results", "playwright-report", "artifacts")`, `retention_days = 7`, `auto_prune_on_complete = False`) validados con `ConfigLoadError`.
2. **Almacén Seguro y Agnóstico (`ArtifactStorePort` / `LocalArtifactStore`)**:
   - Staging aislado fuera del worktree (`<root>/<task_id>/.staging`) inyectado como `COMPASS_ARTIFACTS_DIR` en `SubprocessChecker.run_commands(..., extra_env=...)`.
   - Recolección determinista de `*.png`, `*.webp`, `*.jpg`/`*.jpeg` (`kind="screenshot"`) y `*.mp4`, `*.webm` (`kind="video"`) desde staging y `scan_dirs` tanto en `PASS` como en `FAIL`, filtrando symlinks inseguros, vacíos y excesos de cuota sin romper el pipeline, y protegiendo la lectura contra *path traversal* (`ArtifactSecurityError` / `ArtifactNotFoundError`).
3. **Snapshot de *Unified Diff* (`diff.patch`)**:
   - `GitWorktreeManager.capture_unified_diff` captura cambios rastreados + nuevos ficheros de texto sin ANSI y con truncado limpio (`... [diff truncated]`).
   - `SddPipelineOrchestrator._run_gate_stage` persiste `diff.patch` (`kind="diff"`, `mime_type="text/x-diff"`) y lo fusiona idempotente vía `merge_evidence_artifacts` preservando capturas/vídeos previos incluso tras podar el worktree.
4. **Higiene Coordinada y Visibilidad CLI**:
   - `WorktreeHygieneService.prune` poda artefactos de tareas terminales vencidas (y huérfanos solo con `include_orphans=True`) sin tocar tareas activas ni `--dry-run`, actualizando `PruneReport.artifacts_pruned` / `artifacts_bytes_freed`.
   - `auto_prune_on_complete=True` elimina multimedia pesada al completar conservando `diff.patch`.
   - CLI *thin client*: `factory artifacts <task-id> [--json]`, `factory status <task-id> [--json]` y resumen de artefactos en `factory prune`.

---

## 2. Corte Vertical (Dominio → Puertos → Adaptadores → CLI)

1. **Dominio puro (`src/compass_factory/core/`)**:
   - [`models.py`](../../../src/compass_factory/core/models.py): `ArtifactsConfig`, `FactoryConfig.artifacts`, `PruneReport.artifacts_pruned` / `artifacts_bytes_freed`.
   - [`verification.py`](../../../src/compass_factory/core/verification.py): `merge_evidence_artifacts` y formateo de artefactos.
   - [`orchestrator.py`](../../../src/compass_factory/core/orchestrator.py): inyección opcional `artifact_store`, recolección multimedia en `_run_command_stage`, `diff.patch` en `_run_gate_stage` y `_maybe_auto_prune_media_artifacts` en `_finalize_completed`.
   - [`hygiene.py`](../../../src/compass_factory/core/hygiene.py): poda coordinada y segura en `WorktreeHygieneService.prune`.
2. **Puertos (`src/compass_factory/ports/`)**:
   - [`artifact_store.py`](../../../src/compass_factory/ports/artifact_store.py): `ArtifactStorePort`, `ArtifactStoreError`, `ArtifactSecurityError`, `ArtifactNotFoundError`.
   - [`deterministic_checker.py`](../../../src/compass_factory/ports/deterministic_checker.py): `extra_env` opcional en `run_commands`.
   - [`worktree_manager.py`](../../../src/compass_factory/ports/worktree_manager.py): `capture_unified_diff`.
3. **Adaptadores y CLI (`src/compass_factory/`)**:
   - [`local_artifact_store.py`](../../../src/compass_factory/adapters/local_artifact_store.py), [`config_loader.py`](../../../src/compass_factory/adapters/config_loader.py), [`subprocess_checker.py`](../../../src/compass_factory/adapters/subprocess_checker.py), [`git_worktree.py`](../../../src/compass_factory/adapters/git_worktree.py) y [`cli.py`](../../../src/compass_factory/cli.py).

---

## 3. Suite de Pruebas (`tests/`)
- `tests/test_artifact_store_and_config.py` (defaults/cascada `ArtifactsConfig`, recolección multimedia segura, colisiones, cuotas, `diff.patch`, anti-traversal y borrado selectivo).
- `tests/test_diff_and_checker_artifacts.py` (`COMPASS_ARTIFACTS_DIR` en `SubprocessChecker`, `GitWorktreeManager.capture_unified_diff` en Git real y `merge_evidence_artifacts`).
- `tests/test_orchestrator_hygiene_and_cli_artifacts.py` (orquestador en PASS/FAIL/re-intento + `diff.patch` post-prune + `auto_prune_on_complete`, `WorktreeHygieneService.prune`, y CLI `factory artifacts`/`status`/`prune`).

## 4. Capturas móviles vinculadas al recibo · [Spec 23](../../../specs/23-evidencia-visual/spec.md)

En una tarea de kband que cambia la interfaz, el builder debe ejercitar la vista relevante con datos sintéticos, afirmar el comportamiento y comprobar DOM, ancho y consola antes de llamar a `await captureMobileEvidence(page, "nombre-de-vista")`. Elegir una o dos vistas. Evitar credenciales, correos reales, datos de producción y capturas previas al inicio de sesión. El helper no anonimiza imágenes.

**Selección**. El builder anuncia `[capture:nombre-de-vista]` al comienzo de su resumen final. El título también admite esas etiquetas y tiene prioridad. El worker conserva las dos primeras distintas, de hasta 64 letras minúsculas ASCII, dígitos o guiones, empezando por letra o dígito. Las pasa en `COMPASS_EVIDENCE_LABELS` junto a `COMPASS_ARTIFACTS_DIR`. El resumen del builder está limitado a 400 caracteres. El usuario puede pedir una vista en lenguaje natural. La selección depende de que el implementador instrumente y etiquete la prueba. Una selección ausente queda en `missing_captures` si se pidió una etiqueta y el PNG con su huella de build no llegó. No se fotografía todo el proyecto ni se añaden llamadas a modelos.

**Procedencia**. `VerificationEvidence` conserva la etapa, el intento y la huella de los archivos fuente versionados y nuevos no ignorados. Los enlaces se identifican por su destino textual. El verificador observa las fuentes antes y después de los comandos. Se limpia el staging al empezar y al terminar. El helper de Playwright comprueba que el build limpio de pruebas permanece estable y escribe junto al PNG un fichero temporal `.png.sha256` con la huella del build. El almacén calcula por separado el SHA-256 de los bytes de la imagen. El build de pruebas habilita Kitchen y puede diferir del paquete de producción. La huella que aporta el test presupone una prueba honesta. El auditor debe comprobar que las aserciones y la vista corresponden a lo pedido.

**Lectura**. El detalle de la tarea contiene el recibo y `evidence_stale`. Las descargas de medios requieren pertenencia a ese recibo. La URL lleva `?v=<sha256>`. Cada GET valida el archivo completo, también para rangos y respuestas 304, y sirve una copia de los bytes leídos. Se usa `Cache-Control: private, no-cache` y ETag. Los rangos de vídeos grandes cuestan una lectura completa por petición. En las consultas de vigencia se reutilizan las huellas de archivos cuya identidad y metadatos siguen intactos. Se enumeran las rutas del árbol mientras existe. Tras la poda normal del directorio de una tarea completada queda el recibo final. La retención multimedia sigue siendo independiente.

**Límites**. Los medios encontrados por el escáner, sin vínculo de build o procedentes de comprobaciones fallidas se identifican como diagnóstico. Los recibos antiguos solo pueden mostrar sus propios medios como históricos. Una sustitución, una devolución para correcciones o un cambio posterior del candidato, incluso solo en documentación durante `consolidate`, pueden dejar la galería oculta hasta volver a verificar. La aceptación obligatoria vuelve a evaluar su propio contrato al entregar. Ese paso no renueva las fotografías. La vigencia visual no modifica el permiso de entrega.

### Reproducción local

Desde la raíz, con las dependencias de desarrollo instaladas, reservar el puerto de preview y ejecutar

```bash
export COMPASS_ARTIFACTS_DIR="$(mktemp -d)"
export COMPASS_EVIDENCE_LABELS=recibo-movil
npm --prefix web run test:e2e -- smoke-real.spec.ts
ls "$COMPASS_ARTIFACTS_DIR"
sha256sum "$COMPASS_ARTIFACTS_DIR/recibo-movil.png"
unset COMPASS_ARTIFACTS_DIR COMPASS_EVIDENCE_LABELS
```

El caso `recibo-movil` contrasta dos tareas de ejemplo con servidor y SQLite reales. Demuestra la vista del recibo. Cada nueva funcionalidad visual necesita su propia selección. Para comprobar los reintentos y las descargas, ejecutar también las [pruebas de worker](../../../tests/test_orchestrator_hygiene_and_cli_artifacts.py) y [de API](../../../tests/test_web_api_auth_and_rest.py). El [piloto del paquete](../../../examples/acceptance-pwa/README.md) solo comprueba el arranque y el criterio de ejemplo con una API sintética.
