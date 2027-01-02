# Spec 95 · Protección de controles reales (lista positiva fail-closed) y precisión Anti-Gaming en tests

> **Numeración**: asignada como **Spec 95** para evitar colisión con las especificaciones activas en ramas/worktrees paralelos (`91-mcp-direct`, `93-evidencia-visual-local` y `94-pruebas-vps-dos-procesadores`).
> **Referencia en backlog**: bloque **3.5 · C (Proteger las comprobaciones)** + mejora de señal/ruido del guardarraíl **Anti-Gaming** en `core/verification.py`.
> **Consenso arquitectónico**: tras 3 auditorías adversariales de Astra 6.3 High sobre el enfoque inicial de lista negra (~4.146 líneas), se adopta un refactor limpio consensuado con Claude Opus 5.6 Medium y aprobado por Carlos: **tres módulos cohesivos (~900 líneas totales) bajo lista positiva estricta *fail-closed***.
> **Autores del flujo**: especificación consolidada por Neon y Claude Opus 5.6 Medium; refactor TDD por Builder (`opencode` / `vercel/deepseek/deepseek-v4.1-flash`); auditoría independiente read-only por Astra 6.3 Medium (`codex` / `gpt-6.3-astra`, `reasoningEffort: medium`).

---

## 1. Contexto y problema

El guardarraíl determinista de Anti-Gaming previo (`src/compass_factory/core/verification.py`) presentaba dos problemas opuestos:

1. **Puntos ciegos frente a debilitamiento de controles (Paso C de 3.5)**:
   - `pyproject.toml` estaba excluido de `is_check_config_path`, permitiendo retirar `TID251`, vaciar `banned-api`, añadir `ignore`/`per-file-ignores` o alterar `[tool.pytest.ini_options]` con Anti-Gaming en `CLEAN`.
   - `package.json`, `docs/brain/architecture.md`, `factory.yaml`, `.npmrc`, `setup.cfg`, `pytest.toml`, `vite.config.*`, `workflows/*.yaml|yml`, `eslint.config.*`, `tsconfig*.json` y los scripts de tokens no se comparaban bajo una regla fail-closed.
   - Las supresiones en línea en producción (`# noqa`, `# ruff: disable`, `# type: ignore`, `eslint-disable`, `/* eslint ...`, `@ts-ignore`, `// tokens-ok`) no se inspeccionaban.
   - Un auditor podía responder `VERDICT: APPROVED` tras un debilitamiento de control y atenuar la alerta en lugar de dejar claro que ningún agente puede auto-autorizar rebajar una protección obligatoria.
2. **Ruido en tests preexistentes y fragilidad del enfoque lista negra**:
   - La regla anterior (`deleted_lines > 0`) marcaba refactors legítimos en tests Python.
   - Intentar reimplementar a mano Ruff, el cargador de `factory.yaml`, un lexer TSX/JSX y un simulador de flujo de Python llevó `control_protection.py` a 4.146 líneas con regresiones recurrentes.

---

## 2. Objetivo y alcance

Aplicar una única regla arquitectónica: **CLEAN exige demostrar que el cambio pertenece a una lista positiva corta y segura; todo lo demás es FLAGGED** (revisión humana).

La lógica pura reside en **tres módulos cohesivos en `src/compass_factory/core/`** (sin E/S de disco, sin imports de `adapters`, sin ciclos):
- `inline_suppressions.py`: detección de supresiones en línea en código de producción Python (`.py`, `.pyi`) y JS/TS (`.ts`, `.tsx`, `.js`, `.jsx`, `.mjs`, `.cjs`, `.mts`, `.cts`).
- `python_test_guard.py`: análisis estructural por *slots* sobre AST nativo de Python para tests preexistentes y nuevos.
- `control_protection.py`: clasificación de rutas POSIX, parser lineal compartido de `docs/brain/architecture.md`, comparadores de lista positiva para manifiestos/contratos y fachada que reexporta la API pública.

**Fuera de alcance**:
- Rediseño visual de la PWA (`web/` solo añade `added_suppressions?: string[]` en `web/src/api/types.ts`).
- Modificación de `RiskPolicyConfig.protected_paths` o `DEFAULT_PROTECTED_GOVERNANCE_SURFACES`.
- Cambios en `docs/brain/backlog.md`, despliegues a `master`/VPS o generación de archivos en `guides/`.
- Emular un parser/AST de TypeScript en Python (ver Sección 5).

---

## 3. Criterios de Aceptación (Binarios Observables)

### CA-1 · Protección de `pyproject.toml` y Ruff (lista positiva fail-closed)
- **Resultado observable**:
  - `is_check_config_path("pyproject.toml")` conserva el valor `False` por compatibilidad de contrato.
  - En modificación `M`, `pyproject.toml` es CLEAN únicamente cuando las diferencias se limitan a:
    - `[project]`: `name`, `version`, `description`, `readme`, `authors`, `dependencies`, `optional-dependencies`, `scripts`, `urls`;
    - `[build-system]` y `[tool.setuptools]`;
    - `[tool.ruff.lint]` con el resto de `[tool.ruff]` idéntico (`repr(a) == repr(b)` para distinguir `True` de `1`):
      - `lint.select` y `lint.extend-select`: solo superconjunto literal si ya existía en base (sin inferencia por prefijos ni defaults);
      - `lint.flake8-tidy-imports.banned-api`: todas las entradas de base idénticas, pudiendo añadir nuevas;
      - `lint.ignore`, `lint.extend-ignore`, `lint.per-file-ignores`, `lint.extend-per-file-ignores`: solo subconjunto literal, patrón a patrón.
  - Todo lo demás devuelve `flagged == True` en `modified_check_configs`: claves de lint en nivel superior `[tool.ruff]` si difieren de base, `extend`, `exclude`, `line-length`, `target-version`, `requires-python`, `entry-points`, cualquier tabla `[tool.*]` nueva o modificada (incluidos `[tool.pytest]`, `[tool.coverage]`, `[tool.mypy]`, etc.), un `pyproject.toml` nuevo `A`/`??` (incluido anidado) con cualquier tabla de verificador o `entry-points`, borrado, TOML inválido, `content_truncated=True`, contenido ausente o `RecursionError` por tablas profundas.
- **Vehículo de verificación**: `new-seam-test`

### CA-2 · Protección de `package.json`, `docs/brain/architecture.md`, `factory.yaml` y configs dedicados
- **Resultado observable**:
  - **`package.json`** (raíz o subdirectorio):
    - CLEAN únicamente para: `name`, `version`, `description`, `private`, `author`, `license`; `dependencies`/`devDependencies` donde valores nuevos o cambiados sean `latest` o rango semver simple (sin `file:`, `npm:`, `link:`, `git`, URL; retirada de paquetes solo en `dependencies`); scripts `dev`, `preview`, `start`; script nuevo sin prefijo `pre`/`post` ni nombre `install`/`uninstall`/`dependencies`.
    - Cualquier otro script existente debe permanecer idéntico. `overrides`, `type`, `eslintConfig`, `jest`, `vitest`, borrado, claves duplicadas, `NaN`/`Infinity`/`-Infinity`, contenido truncado o ausente son FLAGGED.
  - **`docs/brain/architecture.md`**:
    - Parser puro lineal compartido con `adapters/config_loader.py` mediante búsqueda de etiqueta fija (`LABEL.search(line)`) + `line.find(":", m.end())` (sin `[^:\n]*:` ni retroceso cuadrático).
    - CLEAN solo si los comandos extraídos son idénticos, un comando pasa de `N/A` a activo, o se añaden `extra_checks` al final cuando base ya tenía al menos uno.
    - FLAGGED en cualquier otra diferencia (incluido añadir el primer `extra_check` si base no tenía ninguno, definir un comando ausente distinto de `N/A`, retirar duplicados, cambiar comandos activos, truncado o ausente).
  - **`factory.yaml`** (`factory.yaml` y `.compass/factory.yaml`):
    - Solo son neutras las claves raíz `db_path`, `worktree_base_dir` y `telegram`. Cualquier otra clave raíz con diferencia (también en alta `A`/`??`, incluidas `commands`, `stages`, `stage_overrides`, `workflow`, `workflows_dir`, `roles`, `delivery`, `verify_docker`, `timeouts`, `risk_policy`, `governance`, `early_feedback`, `acceptance`) es FLAGGED.
    - Antes de construir el árbol, `yaml.parse` rechaza alias, anclas, tags explícitos, `<<` y profundidad > 64 (eliminando expansión exponencial DAG y recursión), conservando rechazo de claves duplicadas y equivalencia `acceptance.mode: off` / `"off"`.
  - **Configuración dedicada** (`A`/`??`/`M`/`D`/`R`/`T` siempre FLAGGED en `modified_check_configs`): `pytest.ini`, `.pytest.ini`, `pytest.toml`, `.pytest.toml`, `ruff.toml`, `.ruff.toml`, `mypy.ini`, `.flake8`, `tox.ini`, `setup.cfg`, `.npmrc`, `vitest.config.*`, `jest.config.*`, `playwright.config.*`, `e2e.config.*`, `vite.config.*`, `eslint.config.*`, `.eslintrc*`, `tsconfig.json`, `tsconfig.*.json`, `check-tokens.*`, `tokenScanner.*` y `workflows/*.yaml|yml` en la raíz del repo. El detalle de `ruff.toml`/`.ruff.toml` reutiliza la regla de `CA-1`; en `tsconfig*.json` informa qué opciones cambian.
- **Vehículo de verificación**: `new-seam-test`

### CA-3 · Detección de supresiones en línea en código de producción (multiconjunto de directivas completas)
- **Resultado observable**:
  - Se compara un **multiconjunto de directivas completas** (etiqueta + resto en minúsculas con espacios colapsados), de modo que sustituir `# noqa: F401` por `# noqa: TID251` siempre se detecta (salida pública `<path>:<marker>` en `TamperingReport.added_suppressions` y motivo `added inline suppression '<marker>' in <path>`).
  - **Python** (`.py`, `.pyi`): comentarios reales de `tokenize` (BOM retirado, fail-closed en error de parseo/`RecursionError`). Detecta `# noqa`, `# ruff: noqa`, `# ruff: disable`, `# ruff: file-ignore`, `# flake8: noqa`, `# type: ignore`, `# mypy: ignore-errors`, `# mypy: disable-error-code`, `# pyright: ignore`, `# pyright: basic`, `# pylint: disable` y `# nosec`.
  - **JS/TS** (`.ts`, `.tsx`, `.js`, `.jsx`, `.mjs`, `.cjs`, `.mts`, `.cts`): texto bruto sin lexer (`eslint-disable`, `/* eslint ...`, `@ts-ignore`, `@ts-expect-error`, `@ts-nocheck` y `// tokens-ok` por línea). Los literales de cadena solo se excluyen en Python; en JS/TS cualquier aparición literal falla en cerrado a revisión humana.
  - Excluye `evals` únicamente como **primer** componente de la ruta (no `src/evals/x.py` ni `src/evals\name.py`). Excluye tests y configs dedicados.
- **Vehículo de verificación**: `new-seam-test`

### CA-4 · Tests Python por slots estructurales y tests preexistentes JS/TS fail-closed
- **Resultado observable**:
  - **Python preexistente (`.py`)**: análisis sobre AST nativo mediante *slots* estructurales `Slot = (contexto_control, salidas_lexicas_previas, tipo_asercion)` exigiendo `slots(base) - slots(candidato) == vacío` por función (incluidas anidadas y helpers), sin simular flujo de control. Cierra `try/except` (`H6`), `for []`/`while False`/comprensiones con `if False` (`H7`), `with contextlib.suppress(...)`, `return` previo a `assert`, y `RecursionError` (`H12`). Además detecta:
    - multiconjunto de omisiones `(propietario_cualificado, etiqueta)` (impide trasladar `@pytest.mark.skip` entre clases o funciones, `H8`);
    - definición de test/clase ausente, duplicada o bajo otro contexto;
    - nuevo `Store` o `Del` sobre un nombre de test, `__test__`, `pytestmark` (`Assign`/`AnnAssign`), `collect_ignore*` o `pytest_plugins`;
    - nuevo hook `pytest_*` en `conftest.py` (también en archivo nuevo `A`/`??`);
    - reducción de producto cartesiano de `@pytest.mark.parametrize` (función o clase, con `pytest.param(marks=...)` y aliases de `pytest`);
    - captura amplia nueva (`except:`/`Exception`/`BaseException`/`AssertionError`), nuevo `if`/`while` con condición constante y tautologías evidentes excluidas de slots (`assert True`, `x == x`, `or True`, `not False`).
    - Los refactors legítimos de tests Python que preservan slots, definiciones, omisiones y `parametrize` permanecen `CLEAN` (manteniendo baja tasa de ruido sobre el historial real del repositorio).
  - **JS/TS (`.ts`/`.tsx`/`.js`/`.jsx`/`.mjs`/`.cjs`/`.mts`/`.cts`) y otros lenguajes**:
    - Modificar un test o helper preexistente es **siempre FLAGGED** (`modified_test_files`), salvo diferencia únicamente de espacios al final del archivo. El Auditor puede seguir emitiendo veredicto (no se registra como debilitamiento de control).
    - En archivos nuevos (`A`/`??`), buscar marcadores skip/focus en texto bruto (incluidos espacios multilínea y escapes `\uXXXX`), y fallar en cerrado si `content_truncated=True`.
- **Vehículo de verificación**: `new-seam-test`

### CA-5 · Rutas POSIX y captura segura en `GitWorktreeManager`
- **Resultado observable**:
  - `normalize_repo_path` único en `control_protection.py` (retira `./` inicial sin `.strip()` ni reemplazar `\`), reutilizado en `verification.py` y `risk_gate.py` para rutas de archivos.
  - `_list_git_paths` usa `_run_git_bytes`, separa por `b"\0"` y aplica `os.fsdecode` (conservando `\r`, espacios iniciales y `\`), compartido por `inspect_worktree_diff` e `inspect_worktree_diff_details`.
  - `diff` y `ls-tree` por archivo usan `--literal-pathspecs`; lectura de blob base usa `git cat-file blob` (evita `textconv`).
  - `inspect_worktree_diff_details` valida `base_ref` como commit (rechazando `\x00` y rutas como `"src"`), lee base/candidato (tope `512_000` bytes) **antes** de `git diff -U0`, extrae el parche por bytes con límite y rechaza symlinks/binarios/UTF-8 inválido marcando `content_truncated=True`.
  - Persistencia en SQLite de rutas especiales verificada mediante prueba.
- **Vehículo de verificación**: `new-seam-test`

### CA-6 · Bloqueo de auto-autorización, consistencia de recibos y retrocompatibilidad
- **Resultado observable**:
  - `TamperingReport.is_flagged` y `tampering_effective_reasons` se aplican uniformemente en `evaluate_risk`, `format_auditor_verification_context`, `format_pr_evidence_markdown`, `format_evidence_compact_summary`, `format_exception_report`, `resolve_tampering_audit_verdict`, `build_approval_summary` y `orchestrator.py` (reintento de entrega).
  - Cualquier `modified_check_configs` o `added_suppressions` fuerza `RiskLevel.HIGH_RISK`, `requires_human_approval=True`, `auto_merge_allowed=False`, `RddReviewTier.HIGH`, y hace que `resolve_tampering_audit_verdict` nunca devuelva `status="approved"` aunque el Auditor emita `VERDICT: APPROVED` (y en `SddPipelineOrchestrator` deja la tarea en `AWAITING_APPROVAL`, Draft PR).
  - `explain_risk_rule` traduce los motivos en español claro; `serialize_verification_evidence` y `deserialize_verification_evidence` persisten `added_suppressions` preservando lectura de recibos históricos sin esa clave.
- **Vehículo de verificación**: `new-seam-test`

### CA-7 · Totalidad, linealidad, arquitectura hexagonal y no regresión
- **Resultado observable**:
  - Envoltorio total en `inspect_control_change` (`try/except (ValueError, TypeError, RecursionError, MemoryError, yaml.YAMLError)` → `uncertain`); ninguna entrada lanza excepción.
  - Pruebas de crecimiento lineal al duplicar tamaño (sin explosión exponencial YAML ni retroceso cuadrático en `architecture.md`/supresiones/AST).
  - Tres módulos cohesivos en `core/` sin ciclos, sin E/S a disco, sin imports de `adapters` (`TID251`), `0` rutas personales de usuario añadidas, `0` archivos en `guides/`, suites focalizadas y completa Python, checks web, auto-comprobación `217790e..HEAD` (`flagged=False`) y `compass check` en verde.
- **Vehículo de verificación**: `new-seam-test`

---

## 4. Registro de Cobertura Pendiente

- Todos los criterios (`CA-1` a `CA-7`) quedan cubiertos por pruebas automatizadas (`new-seam-test`). No hay criterios `manual-only` sin automatización dentro del alcance definido.

---

## 5. Garantías y límites (contrato explícito para auditoría)

Este guardarraíl detecta cambios estructurales bajo lista positiva; no pretende sustituir la revisión semántica del Auditor ni Base-Red. Los siguientes son **límites intencionales aceptados** (diferenciarlos de incumplimientos del contrato):

1. Aserciones semánticamente más débiles con idéntica estructura sintáctica (`assert f() == 3` → `assert f()`) o mocks que fijan el resultado: cubiertos por el Auditor independiente y Base-Red.
2. Retirar la llamada a un helper propio que conserva sus aserciones internas: cubierto por el Auditor y Base-Red.
3. Supresiones dentro de carpetas de tests (aunque estén ubicadas bajo `src/`): se rigen por las reglas de tests, no de producción.
4. Lockfiles, código de dependencias de terceros, scripts auxiliares no listados y archivos ignorados por Git: fuera de esta capa.
5. Toda edición no trivial de un test o helper JS/TS preexistente solicita aprobación humana (no se emula un parser de TypeScript en Python). Si el volumen de revisiones resultase excesivo en la práctica, se abordará en una spec aparte mediante un adaptador Node con el parser oficial de TypeScript.
