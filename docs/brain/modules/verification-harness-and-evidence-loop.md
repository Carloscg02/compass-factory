# Módulo Vertical: `verification-harness-and-evidence-loop` (`Spec 11`)

> **Spec de referencia**: [`specs/11-verification-harness-and-evidence-loop/spec.md`](../../../specs/11-verification-harness-and-evidence-loop/spec.md)  
> **Estado**: Implementado, verificado (`283 passed` totales) y auditado (`VERDICT: APPROVED`).

---

## 1. Capacidad Funcional
Capa transversal ligera y sin fricción de *Verification Engineering* integrada directamente sobre las etapas ya existentes (`check`/`verify`, `auditor`/`review`, `risk_gate`) de todos los workflows declarativos:

1. **Activación Real de `e2e_cmd` (Playwright / *Agent Eyes*)**:
   - Los 4 workflows nativos (`sdd.yaml`, `odd.yaml`, `compass-odd.yaml`, `odd-no-rdd.yaml`) incluyen `e2e_cmd` en sus etapas `check`/`verify`. Si un repo deja `e2e_cmd: N/A`, el sobrecoste es 0; si define Playwright u otro comando E2E en `docs/brain/architecture.md` o `factory.yaml`, se ejecuta automáticamente.
2. **Guardarraíl Anti-Gaming y Protección de Controles (`core/control_protection.py`, `inline_suppressions.py`, `python_test_guard.py`, `verification.py`, 0 tokens)**:
   - Evolucionado en Spec 95 bajo lista positiva estricta *fail-closed* ([ADR 0005](../decisions/0005-control-protection-fail-closed.md); ver [sección 6](#6-protección-de-controles-y-precisión-anti-gaming-spec-95)). Inspecciona el diff real contra `base_ref` protegiendo `pyproject.toml`, `package.json`, `docs/brain/architecture.md`, `factory.yaml`, configuraciones dedicadas (incluidas `vite.config.*`, `.npmrc`, `setup.cfg`, `pytest.toml`, `workflows/*.yaml|yml`) y supresiones en línea en producción.
   - Usa AST nativo por *slots* estructurales en tests Python (evitando falsos positivos en refactors legítimos) y modo conservador *fail-closed* en tests preexistentes JS/TS. Cualquier `modified_check_configs` o `added_suppressions` fuerza `RiskLevel.HIGH_RISK`, `RddReviewTier.HIGH` e impide la auto-aprobación del Auditor.
3. **Grounding del Auditor + Regla *Skeptic* (0 llamadas LLM extra)**:
   - `format_auditor_verification_context` inyecta en el turno existente del Auditor/Revisor los checks deterministas realmente ejecutados (`PASS`/`FAIL`, `exit_code`, duración), el estado Anti-Gaming y la regla *Skeptic* para contrastar afirmaciones en docs/`handoff.md`/`tasks.md` contra el diff y la evidencia observada.
4. **Recibo de Evidencia (`VerificationEvidence`) y *Exception Reports***:
   - Modelo puro extensible (incluye `artifacts: tuple[EvidenceArtifact, ...]` listo para futuras capturas PNG/MP4 en Fase 4 PWA).
   - Persistido en SQLite (`tasks.verification_evidence_json` con migración idempotente vía `save_verification_evidence`) y emitido como objeto JSON estructurado en `events.jsonl` (`NotificationEvent.evidence`).
   - Superficies: sección `## Verification Evidence` en el cuerpo del PR de GitHub (`GhPrDelivery`), resumen compacto + **Exception Report** en Telegram (`TelegramNotifier`, `/status <id>`, `/logs <id>`) y bloque/tabla en CLI `factory status <id> [--json]`.

---

## 2. Corte Vertical (Dominio → Puertos → Adaptadores → CLI/Telegram)

1. **Dominio puro (`src/compass_factory/core/`)**:
   - [`models.py`](../../../src/compass_factory/core/models.py): `FileDiffDetail`, `TamperingReport`, `CheckEvidenceItem`, `EvidenceArtifact`, `VerificationEvidence`, `TaskRecord.verification_evidence_json`, `NotificationEvent.evidence`.
   - [`verification.py`](../../../src/compass_factory/core/verification.py): `is_test_path`, `is_check_config_path`, `analyze_test_tampering`, `build_verification_evidence`, serialización JSON y formateadores (`format_auditor_verification_context`, `format_pr_evidence_markdown`, `format_evidence_compact_summary`, `format_exception_report`).
   - [`risk_gate.py`](../../../src/compass_factory/core/risk_gate.py): `evaluate_risk` y `evaluate_rdd_review_plan` extendidos con `tampering: TamperingReport | None = None`.
   - [`orchestrator.py`](../../../src/compass_factory/core/orchestrator.py) y [`telegram_bot.py`](../../../src/compass_factory/core/telegram_bot.py): recolección/persistencia de evidencia, grounding *Skeptic*, `## Verification Evidence` en PRs, *Exception Reports* en `task_failed` y visibilidad en `/status` y `/logs`.
2. **Puertos (`src/compass_factory/ports/`)**:
   - [`worktree_manager.py`](../../../src/compass_factory/ports/worktree_manager.py): `inspect_diff_details`.
   - [`task_store.py`](../../../src/compass_factory/ports/task_store.py): `save_verification_evidence`.
3. **Adaptadores, Workflows y CLI (`src/compass_factory/`)**:
   - [`workflows/sdd.yaml`](../../../src/compass_factory/workflows/sdd.yaml), [`workflows/odd.yaml`](../../../src/compass_factory/workflows/odd.yaml), [`workflows/compass-odd.yaml`](../../../src/compass_factory/workflows/compass-odd.yaml), [`workflows/odd-no-rdd.yaml`](../../../src/compass_factory/workflows/odd-no-rdd.yaml).
   - [`git_worktree.py`](../../../src/compass_factory/adapters/git_worktree.py), [`sqlite_store.py`](../../../src/compass_factory/adapters/sqlite_store.py), [`notifiers.py`](../../../src/compass_factory/adapters/notifiers.py) y [`cli.py`](../../../src/compass_factory/cli.py).

---

## 3. Suite de Pruebas (`tests/`)
> Recuentos históricos de la línea base de Spec 11; ampliada en Spec 95 (ver [sección 6](#pruebas-de-referencia)).

- `tests/test_verification_core.py` (11 casos: Anti-Gaming positivo/negativo sin falsos positivos como `sys.exit`/`pyproject.toml`, escalado `RiskGate`/RDD 4R, serialización y formateadores).
- `tests/test_verification_adapters.py` (3 casos: `e2e_cmd` en los 4 workflows con `N/A` y activo, `GitWorktreeManager.inspect_diff_details` en Git real, y migración SQLite pre-Spec-11 + `save_verification_evidence`).
- `tests/test_orchestrator_verification_evidence.py` (3 casos end-to-end: tampering -> Auditor grounding + `HIGH_RISK` + Draft PR + `events.jsonl` + Telegram + CLI `--json`; fallo con *Exception Report*; adición TDD limpia con auto-merge + PR evidence + reanudación tras `COOLDOWN`).

## Pruebas ausentes ([spec 65](../../../specs/65-auditoria-y-vacio/spec.md))

`check_outcome` distingue `pending` (aún no se ha verificado, por ejemplo al guardar criterios en explore), `absent` (la verificación terminó sin nada que ejecutar), `failed` y `passed`. `all_checks_passed` solo es cierto con comprobaciones ejecutadas y superadas. Un recibo antiguo que lo afirme con cero comprobaciones se lee como falso.

`evidence_gap` añade `evidence:pending|absent|failed|stale` a las reglas de `risk_gate`. Como los demás vetos de bajo riesgo, quita la fusión automática y deja la PR abierta, sin pausar la tarea. Se repite antes de entregar, también al reintentar solo la entrega.

**Lo que otros fusionan.** Traer la rama principal cambia el contenido comprobado. La fusión automática solo sigue adelante si una auditoría habilitada vio el mismo candidato que se comprobó y todavía lo cubre, y la puerta no había marcado ya el recibo como caducado. Consolidar solo documentación mueve `candidate_digest`, así que `checked_digest` conserva lo que se comprobó. Si la entrega falla después de sincronizar, `stale_by_sync` permite que el reintento distinga esa caducidad de cualquier otra. La combinación con lo ajeno no se prueba aquí. Queda para 3.7. En un repositorio sin comandos la aceptación en modo `enforce` permite entregar, no fusionar sin intervención.

## 4. Auditoría de tests y Base-Red

La [Spec 27](../../../odd/tasks/task-d2625d329a.md) amplía la verificación en SDD y ODD. En las etapas con `expects_audit_verdict`, el Auditor limpio recibe el [contrato de criterios](criteria-contract.md), el diff de tests y la señal Base-Red disponible. Debe comprobar que las aserciones observan el comportamiento solicitado en interfaces públicas. El orquestador limita la captura a 32 KiB y el fragmento de diff del prompt a 8 000 caracteres. Reutiliza la llamada al Auditor y deja `consolidate` fuera de esta inyección.

### Ejecución en modo shadow

Cuando una etapa con `test_cmd` supera sus comprobaciones, [el orquestador](../../../src/compass_factory/core/orchestrator.py) selecciona los tests cambiados que siguen presentes. [GitWorktreeManager](../../../src/compass_factory/adapters/git_worktree.py) crea un worktree temporal en `base_ref` con HEAD separado, copia solo esos archivos del candidato y gestiona la limpieza al terminar. Se reutiliza el verificador local o Docker. Para pytest se añaden las rutas Python salvo `conftest.py` y `__init__.py`. Los demás comandos se conservan tal cual.

[La clasificación](../../../src/compass_factory/core/base_red.py) combina el resultado en la base con el éxito de las comprobaciones ordinarias del candidato. La señal es informativa y no modifica `all_checks_passed` ni bloquea la entrega.

| Estado | Interpretación |
| --- | --- |
| `fail_then_pass` | La ejecución en la base falló con código 1 sin indicios reconocidos de problemas de entorno. |
| `pass_then_pass` | Las pruebas también pasaron en la base. Puede tratarse de una refactorización o de cobertura adicional. |
| `inconclusive` | Un problema de preparación, dependencias, colección, tiempo de ejecución u otro resultado ambiguo impide concluir. |
| `skipped` | Falta un comando utilizable o no hay archivos aptos para el comando configurado. |

Sin tests cambiados elegibles o si fallan las comprobaciones ordinarias, el orquestador omite el recibo. `VerificationEvidence.base_red` es opcional en el JSON existente de SQLite y en la API. Los recibos históricos siguen siendo válidos. La PR y la pestaña **Evidencias** de [kband](../../../web/src/features/evidence/BaseRedReceipt.tsx) muestran Base-Red en una sección independiente cuando existe.

Las pruebas de referencia son `test_base_red_audit.py`, `test_criteria_integration.py`, `test_verification_core.py` y `test_web_api.py`, junto con Vitest para `BaseRedReceipt` y `EvidenceTab` y la captura móvil `base-red-movil` en `smoke-real.spec.ts`.

## 5. Contexto de verificación en `consolidate`

Ampliado en [`task-3267b81ade`](../../../odd/tasks/task-3267b81ade.md) para mantener alineado el cierre documental sin añadir llamadas LLM ni exponer el bloque *Skeptic* ni `test_diff` propios del Auditor:

- `format_consolidate_verification_context` (`core/verification.py`) genera un bloque compacto con el resumen y resultado real de los checks ejecutados en `verify`/`check` más la regla de cierre de `docs/brain/handoff.md` (`<= 30` líneas, redactado como entregado sin afirmaciones pre-merge obsoletas ni contradicciones con checks en verde).
- `_resolve_consolidate_backlog_link_for_task` (`core/orchestrator.py`) resuelve el `source_key` vinculado a la tarea (desde `backlog_items` o sesiones Discovery `CONFIRMED` por `created_task_id`) y lo añade a las instrucciones de `consolidate` en `compass-odd.yaml` y `sdd.yaml` para marcar el ítem `[DONE]` en `docs/brain/backlog.md` preservando su comentario `<!-- key: ... -->`.
- La edición exclusiva de Markdown bajo `docs/brain/` (salvo `architecture.md` y `decisions/`) u `odd/` preserva `evidence_stale=false` y las capturas vigentes (`is_docs_only_consolidation_paths`). Cobertura en `tests/test_consolidate_and_discovery_context.py`.

## 6. Protección de controles y precisión Anti-Gaming (Spec 95)

Consolidado tras el diseño de [ADR 0005](../decisions/0005-control-protection-fail-closed.md) ([spec 95](../../../specs/95-proteger-controles-y-antigaming/spec.md)). Principio único: **un cambio solo es `CLEAN` si pertenece a una lista positiva corta y segura; todo lo demás es `FLAGGED`**.

### Módulos puros (`src/compass_factory/core/`) y adaptador Git

- [`inline_suppressions.py`](../../../src/compass_factory/core/inline_suppressions.py) (hoja): compara `Counter` de directivas completas normalizadas (etiqueta + resto). Python (`.py`, `.pyi`) usa `tokenize` (BOM retirado, fail-closed en error de parseo/`RecursionError`) cubriendo `# noqa`, `# ruff: noqa/disable/file-ignore`, `# flake8: noqa`, `# type: ignore`, `# mypy: ignore-errors/disable-error-code`, `# pyright: ignore/basic`, `# pylint: disable`, `# nosec`. JS/TS (`.ts`, `.tsx`, `.js`, `.jsx`, `.mjs`, `.cjs`, `.mts`, `.cts`) usa texto bruto sin lexer (`eslint-disable`, `/* eslint ...`, `@ts-ignore`, `@ts-expect-error`, `@ts-nocheck`, `// tokens-ok`). `evals` solo se excluye como primer segmento de ruta.
- [`python_test_guard.py`](../../../src/compass_factory/core/python_test_guard.py) (hoja): análisis AST nativo de Python por *slots* estructurales `(contexto_control, salidas_lexicas_previas, tipo_asercion)` exigiendo `slots(base) - slots(candidato)` vacío en cada función; multiconjunto `(propietario_cualificado, etiqueta)` para omisiones (impide trasladar `@pytest.mark.skip` entre clases/funciones); definiciones/clases ausentes, duplicadas o movidas; `Store`/`Del` sobre tests/controles (`__test__`, `pytestmark`, `collect_ignore*`, `pytest_plugins`); hooks `pytest_*` nuevos en `conftest.py` (incluso nuevos); reducción de `parametrize` (función/clase); capturas amplias nuevas; ramas `if`/`while` constantes nuevas y tautologías evidentes.
- [`control_protection.py`](../../../src/compass_factory/core/control_protection.py) (fachada + listas positivas): `normalize_repo_path` único (sin `.strip()` ni reemplazar `\`), parser lineal compartido de `docs/brain/architecture.md` (`LABEL.search` + `line.find(":", m.end())`), envoltorio total `try/except` hacia `uncertain`, comparación `_same(a, b) = repr(a) == repr(b)` y validación `yaml.parse` sin alias/anclas/tags/`<<`/profundidad > 64.
- [`git_worktree.py`](../../../src/compass_factory/adapters/git_worktree.py): `_list_git_paths` por bytes con `os.fsdecode` (paridad en `inspect_worktree_diff` e `inspect_worktree_diff_details`), `--literal-pathspecs`, lectura de base vía `git cat-file blob` (evita `textconv`), tope de `512_000` bytes **antes** de `git diff -U0`, y validación de `base_ref` como commit.
- Coherencia de recibos y bloqueo de auto-autorización (`verification.py`, `risk_gate.py`, `orchestrator.py`): `TamperingReport.is_flagged` y `tampering_effective_reasons` unifican todos los puntos de consumo; `modified_check_configs` o `added_suppressions` impiden que `resolve_tampering_audit_verdict` devuelva `status="approved"` aunque el Auditor responda `VERDICT: APPROVED`.

| Superficie | `CLEAN` | `FLAGGED` |
| --- | --- | --- |
| `pyproject.toml` (`is_check_config_path` sigue `False`) | `[project]` metadatos/deps, `[build-system]`, `[tool.setuptools]`, endurecimiento literal dentro de `[tool.ruff.lint]` con resto de `[tool.ruff]` idéntico | Cualquier otra clave/tabla (incluidos `[tool.ruff]` top-level, `exclude`, `line-length`, `[tool.pytest]`, `[tool.coverage]`, nuevo `pyproject.toml` con verificadores/entry-points, TOML inválido/profundo) |
| `package.json` | Metadatos (`name`, `version`, `description`, `private`, `author`, `license`), deps semver simple/`latest` (retirar solo en `dependencies`), scripts `dev`/`preview`/`start`, script nuevo sin `pre`/`post`/`install`/`uninstall`/`dependencies` | Cualquier script existente cambiado/borrado, `file:`/`npm:`/`link:`/`git`/URL, `""`/`*`, `overrides`, `type`, `eslintConfig`, `jest`, `vitest`, claves duplicadas, `NaN`/`Infinity` |
| `docs/brain/architecture.md` | Comandos idénticos, `N/A` → activo, o `extra_checks` añadidos al final cuando base ya tenía ≥ 1 | Cambio/borrado de comando activo, primer `extra_check` si base no tenía ninguno, comando ausente → activo distinto de `N/A`, truncado |
| `factory.yaml` / `.compass/factory.yaml` | Solo `db_path`, `worktree_base_dir`, `telegram` | Cualquier otra clave raíz (incluso en alta `A`/`??`), alias/anclas/tags/`<<`/profundidad > 64, duplicados |
| Configs dedicados | Nunca | Cualquier cambio `A`/`??`/`M`/`D`/`R`/`T` (incluidos `.npmrc`, `setup.cfg`, `pytest.toml`, `.pytest.toml`, `vite.config.*`, `workflows/*.yaml|yml`, `ruff.toml`, `eslint.config.*`, `tsconfig*.json`, `check-tokens.*`, `tokenScanner.*`) |
| Producción (`.py`, `.pyi`, JS/TS) | Sin directivas nuevas en multiconjunto completo | Cualquier directiva nueva/sustituida o error de parseo Python/`content_truncated` |
| Tests Python preexistentes | Refactors que preservan slots, definiciones, omisiones y `parametrize` | Slot ausente, omisión movida, `Store`/`Del`/hook nuevo, `parametrize` reducido, tautología, captura amplia, `if`/`while` constante, incierto |
| Tests JS/TS preexistentes | Solo cambio de espacios al final del archivo | Cualquier otra edición (pide aprobación humana; el Auditor conserva dictamen) |

### Límites explícitos

1. Aserciones semánticamente más débiles con igual estructura (`f() == 3` → `f()`) o mocks que fijan el resultado: cubiertos por el Auditor y Base-Red.
2. Retirar la llamada a un helper propio que conserva sus aserciones internas: cubierto por el Auditor y Base-Red.
3. Supresiones dentro de carpetas de tests (aunque vivan bajo `src/`): se rigen por las reglas de tests.
4. Lockfiles, dependencias de terceros, scripts auxiliares no listados y archivos ignorados por Git: fuera de esta capa.
5. Toda edición no trivial de un test o helper JS/TS preexistente requiere revisión humana (sin emular TypeScript en Python); si genera fricción excesiva, se extraerá a una spec aparte con el parser oficial de TypeScript.

### Pruebas de referencia

- `tests/test_control_protection.py` (regresiones H1–H14, los 9 huecos de diseño y las 5 pruebas por propiedad: mutación de hojas, Ruff real, envoltura Python, supresiones en TSX y totalidad/linealidad).
- `tests/test_verification_core.py`, `tests/test_verification_adapters.py`, `tests/test_orchestrator_verification_evidence.py`, `tests/test_config_loader.py` y `tests/test_risk_gate_and_snapshots.py`.
