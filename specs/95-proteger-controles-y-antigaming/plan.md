# Plan Técnico · Spec 95 (`feat/95-proteger-controles-y-antigaming`)

## 1. Architecture Alignment y Refactor Consensuado
Alineado con `docs/brain/architecture.md` y el dictamen arquitectónico de Claude Opus 5.6 Medium (ADR `0005-control-protection-fail-closed.md`):

Se reemplaza el monolito de lista negra (`control_protection.py`, ~4.146 líneas) por **tres módulos puros cohesivos en `src/compass_factory/core/`** (~900 líneas totales, sin ciclos, cero E/S de disco, cero imports de `adapters` bajo `TID251`):

1. **`inline_suppressions.py` (~120 líneas, hoja)**:
   - Comparación por multiconjunto de directivas completas normalizadas (etiqueta + resto en minúsculas con espacios colapsados).
   - Python (`.py`, `.pyi`): `tokenize` sobre comentarios reales (`COMMENT`), BOM retirado, fail-closed ante error/`RecursionError`. Cubre `# noqa`, `# ruff: noqa`, `# ruff: disable`, `# ruff: file-ignore`, `# flake8: noqa`, `# type: ignore`, `# mypy: ignore-errors`, `# mypy: disable-error-code`, `# pyright: ignore`, `# pyright: basic`, `# pylint: disable`, `# nosec`.
   - JS/TS (`.ts`, `.tsx`, `.js`, `.jsx`, `.mjs`, `.cjs`, `.mts`, `.cts`): texto bruto sin lexer (`eslint-disable`, `/* eslint ...`, `@ts-ignore`, `@ts-expect-error`, `@ts-nocheck`, `// tokens-ok` por línea).
   - Exclusión de `evals` únicamente como primer componente de la ruta.
2. **`python_test_guard.py` (~330 líneas, hoja)**:
   - Análisis AST nativo de Python por *slots* estructurales `Slot = (contexto_control, salidas_lexicas_previas, tipo_asercion)` exigiendo `slots(base) - slots(candidato) == vacío` por función (incluidas anidadas y helpers), sin simular flujo de control.
   - Multiconjunto de omisiones `(propietario_cualificado, etiqueta)` (cierra traslados de `@pytest.mark.skip` entre clases/funciones, `H8`).
   - Detección de definición de test/clase ausente, duplicada o bajo otro contexto; nuevo `Store`/`Del` sobre test, `__test__`, `pytestmark` (`Assign`/`AnnAssign`), `collect_ignore*` o `pytest_plugins`; nuevo hook `pytest_*` en `conftest.py` (también si es archivo nuevo); reducción de producto cartesiano de `@pytest.mark.parametrize` (función/clase, `pytest.param(marks=...)`, aliases de `pytest`); captura amplia nueva; `if`/`while` constante nuevo; tautologías evidentes (`assert True`, `x == x`, `or True`, `not False`).
   - Captura de `RecursionError`/errores de parseo como resultado incierto fail-closed.
3. **`control_protection.py` (~450 líneas, fachada + listas positivas)**:
   - Reexporta la API pública existente (`is_test_path`, `is_check_config_path`, `is_manifest_control_path`, `is_control_contract_path`, `is_control_surface_path`, `is_production_code_path`, `normalize_repo_path`, `ControlViolation`, `ControlChangeAnalysis`, `inspect_control_change`, `added_inline_suppressions`, `analyze_preexisting_test_edit`, `detect_skip_markers_in_test_source`, `TestEditAnalysis`, `PYTHON_PARSE_UNCERTAIN_MARKER`, `inspect_dedicated_check_config_details`, `parse_architecture_commands_text`, `parse_architecture_extra_checks_text`).
   - Envoltorio total `try/except Exception` → `_uncertain(...)` (sin dejar escapar `OverflowError`, `ValueError`, `TypeError`, `RecursionError`, `MemoryError` ni `yaml.YAMLError`).
   - Comparación estricta `_same(a, b) = repr(a) == repr(b)` (`True != 1`).
   - Listas positivas para `pyproject.toml`/`ruff.toml` (sin prefijos ni defaults), `package.json`, `docs/brain/architecture.md` (parser lineal `LABEL.search` + `line.find(":", m.end())`), y `factory.yaml` (`yaml.parse` rechazando alias, anclas, tags, `<<` y profundidad > 64).
   - Configs dedicados ampliados con `.npmrc`, `setup.cfg`, `pytest.toml`, `.pytest.toml`, `vite.config.*` y `workflows/*.yaml|yml` en la raíz.
   - Se **elimina**: `scan_js_source`, `JsSourceScan`, todo `_js_*`, `_flow_*`, `compare_ruff_tables` y comparadores YAML complejos.

**Otros módulos ajustados**:
- `core/verification.py`: usa `normalize_repo_path`; simplifica la rama de tests preexistentes JS/TS (y otros lenguajes sin AST nativo) a **siempre FLAGGED** salvo diferencia solo de espacios al final del archivo; mantiene intactos serialización, `is_flagged` y `resolve_tampering_audit_verdict`.
- `core/risk_gate.py`: usa `normalize_repo_path` para archivos (manteniendo recorte en patrones de política).
- `adapters/git_worktree.py`: `_list_git_paths` con `_run_git_bytes` + `b"\0"` + `os.fsdecode`, compartido por `inspect_worktree_diff` e `inspect_worktree_diff_details`; `--literal-pathspecs` en `diff` y `ls-tree` por archivo; `git cat-file blob` en lugar de `git show`.
- `adapters/config_loader.py`: reutiliza `parse_architecture_commands_text` y `parse_architecture_extra_checks_text` (sin cambios funcionales adicionales).

## 2. ADR Gate
Se añade **`docs/brain/decisions/0005-control-protection-fail-closed.md`** (y su fila en `docs/brain/decisions/index.md`) porque fija una política arquitectónica duradera: protección por lista positiva *fail-closed*, ningún agente auto-autoriza rebajar controles y sin lexer TSX propio en Python.

## 3. Documentación en el cerebro (en esta misma PR)
- `docs/brain/decisions/0005-control-protection-fail-closed.md` + fila en `docs/brain/decisions/index.md`.
- `docs/brain/modules/verification-harness-and-evidence-loop.md`: actualizar punto 2 de sección 1 y añadir sección **«6. Protección de controles (Spec 95)»** con tabla superficie → CLEAN → FLAGGED, módulos y límites.
- `docs/brain/index.md`: una línea en «Por dónde entrar».
- `docs/brain/handoff.md`: <= 30 líneas, estado real de la rama sin declarar integrada antes de fusionar.
- Sin cambios en `docs/brain/backlog.md` ni `guides/`.

## 4. Seams bajo Prueba y Estrategia de Verificación
1. **Regresiones + 9 huecos + 5 pruebas por propiedad** (`tests/test_control_protection.py`, `tests/test_verification_core.py`, `tests/test_verification_adapters.py`, `tests/test_config_loader.py`):
   - `H1`–`H14` y los 9 huecos detectados por Claude Opus (`# ruff: disable[TID251]`, sustitución `# noqa: F401` → `# noqa: TID251`, `/* eslint no-undef: 0 */`, `file:./fake`/`overrides`/`pretest` nuevo, `addopts`/`omit`/`pytest11`, `workflow`/`roles`/`delivery`/etc., `.npmrc`/`setup.cfg`/`pytest.toml`/`vite.config.ts`, `src/**/evals/*.py`/`.pyi`/`.mts`, `__test__ = False`/`del test_x`/`contextlib.suppress`).
   - Propiedades: (1) mutación de cada hoja de `pyproject.toml`, `package.json` y `factory.yaml` completo; (2) Ruff real confirmando `TID251` en cada candidato CLEAN; (3) envoltura Python de cada `assert` en cada tipo de bloque; (4) inserción de cada directiva en cualquier posición de un TSX; (5) totalidad sin excepciones y crecimiento lineal al duplicar tamaño.
   - Comprobación empírica del ruido sobre ediciones históricas reales de tests Python desde el 1 de diciembre (`git log`), objetivo ~12–15 % marcado.
   - Persistencia SQLite de rutas especiales no UTF-8 / `\r` / espacio inicial / `\`.
   - Auto-comprobación `217790e..HEAD` devolviendo `flagged=False`.
2. **Comandos oficiales**:
   - `wc -l src/compass_factory/core/control_protection.py src/compass_factory/core/inline_suppressions.py src/compass_factory/core/python_test_guard.py` (<= 1.450 líneas totales; reducción ~66 % frente al monolito de 4.146 líneas)
   - `.venv/bin/ruff check src tests`
   - `pytest` focalizado (10 archivos) y suite completa (`-n 2 --dist loadfile`)
   - `npm --prefix web run typecheck && npm --prefix web run lint && npm --prefix web run check:tokens && npm --prefix web run test`
   - `compass check`
