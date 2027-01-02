# ADR 0005 · Protección de controles por lista positiva *fail-closed* y AST solo en Python

- **Estado**: Aceptado (Spec 95, integrada en `master`)
- **Fecha**: 2027-01-02
- **Contexto relacionado**: [0001](0001-initial-architecture.md), [0002](0002-factory-architecture-and-pipeline.md), [`verification-harness-and-evidence-loop.md`](../modules/verification-harness-and-evidence-loop.md#6-protección-de-controles-y-precisión-anti-gaming-spec-95)

---

## Contexto

El intento inicial de la Spec 95 creció hasta 4.146 líneas intentando enumerar debilitamientos conocidos (*lista negra*) en `pyproject.toml`, `factory.yaml`, `package.json`, `docs/brain/architecture.md`, un lexer TSX/JSX escrito a mano en Python y un simulador de flujo de control Python. Tres rondas de auditoría adversarial independiente confirmaron que ese enfoque generaba bypasses y regresiones en cada iteración (precedencia multinivel de Ruff, herencia de etapas y DAGs en YAML, texto/expresiones JSX/TS, flujo `try/except`, y `RecursionError`).

Además, la gobernanza de fusión (`evaluate_merge_governance`) ya exige aprobación humana para `pyproject.toml`, `factory.yaml` y `docs/brain/architecture.md`, por lo que intentar deducir «endurecimientos» complejos en esos archivos aportaba poca autonomía a cambio de mucha complejidad.

---

## Decisión

1. **Lista positiva estricta *fail-closed* (allowlist)**: un cambio sobre superficies de control o manifiestos es `CLEAN` únicamente cuando demuestra pertenecer a una lista corta y segura (p. ej. dependencias/metadatos de `[project]` o rango semver simple en `package.json`, endurecimiento literal dentro de `[tool.ruff.lint]`, o claves neutras `db_path`/`worktree_base_dir`/`telegram` en `factory.yaml`). Todo lo demás —incluidos errores de parseo, truncado o `RecursionError`— se marca `FLAGGED` y exige aprobación humana.
2. **Tres módulos puros cohesivos en `src/compass_factory/core/`** (sin E/S a disco, sin imports de `adapters` bajo `TID251`, sin ciclos):
   - `inline_suppressions.py`: multiconjunto de directivas completas normalizadas (Python vía `tokenize`; JS/TS en texto bruto sin lexer).
   - `python_test_guard.py`: análisis estructural por *slots* `(contexto_control, salidas_lexicas_previas, tipo_asercion)` sobre el AST nativo de Python, sin simular flujo de control, y multiconjunto de omisiones por propietario cualificado.
   - `control_protection.py`: rutas POSIX exactas (`normalize_repo_path`), parser lineal compartido de `docs/brain/architecture.md`, listas positivas y fachada pública.
3. **Ningún agente puede auto-autorizar rebajar ni suprimir controles obligatorios**: `modified_check_configs` o `added_suppressions` fuerzan `HIGH_RISK`, `RddReviewTier.HIGH` e impiden que `resolve_tampering_audit_verdict` devuelva `status="approved"`.
4. **Tests preexistentes JS/TS en modo conservador *fail-closed***: no se emula un parser de TypeScript en Python. Toda edición no trivial de un test o helper JS/TS preexistente solicita revisión humana (el Auditor puede seguir emitiendo veredicto).

---

## Alternativas descartadas

- **Seguir parcheando el lexer TSX/JSX propio en Python**: descartado tras 3 rondas de auditoría; cada arreglo sintáctico (`++`, JSX `'`, `a! / 2`, flechas tipadas, plantillas anidadas) abría un nuevo ángulo de bypass o complejidad cuadrática.
- **Emular la precedencia multinivel de Ruff y la herencia completa de `factory.yaml`**: innecesario y frágil; exigir igualdad fuera de una lista positiva trivial evita falsos negativos por construcción.
- **Simular flujo de control Python con `ast.walk`**: sustituido por *slots* estructurales deterministas que no pierden el contexto ni dependen de reglas de terminación.

---

## Consecuencias

- **Positivas**: reducción de ~65 % de líneas (~4.146 → 1.447 entre los tres módulos), totalidad garantizada sin excepciones (`except Exception` → `uncertain`), crecimiento lineal verificable y cierre estructural de los bypasses conocidos.
- **Trade-offs aceptados**: más aprobaciones humanas en ediciones de tests JS/TS preexistentes y en literales JS/TS de producción que mencionen directivas como `// @ts-ignore` o `// eslint-disable`. Si el volumen de revisiones en tests JS/TS resulta excesivo en la práctica, la salida prevista es una spec independiente con un adaptador Node basado en el parser oficial de TypeScript.
