# Tareas · Spec 92 · UX de revisión de entrega y aprobación en `kband`

Formato canónico: `- [ ]` / `- [x]` con `- **Prueba Observada**:`. Ciclo estricto `RED -> GREEN -> REFACTOR`.

- [x] T1 · Resumen de entrega fiel y sin etiquetas internas (`CA-1`)
  - Escribir tests en `tests/test_verification_core.py` (preferencia por `consolidate` posterior, limpieza de cola `Risk:` / `Riesgo:` / `Verification:` / `Checks:` / `VERDICT:`, límite 360 en frontera de palabra, invariante de no reutilizar `build` anterior rechazado) y verificar en `tests/test_web_api_approval_summary.py`.
  - Implementar cambios mínimos en `src/compass_factory/core/verification.py` (`_sanitize_change_summary`, `extract_change_summary`).
  - **Prueba Observada**: RED: `7 failed, 1 passed, 22 deselected in 0.24s` en `pytest -q tests/test_verification_core.py -k "extract_change_summary or sanitize_change_summary"`. GREEN (tras ajuste de líneas independientes `Risk: none` y preservación de `checks:` en mitad de frase): `52 passed in 5.34s` en suite focalizada backend (`tests/test_base_red_audit.py`, `tests/test_verification_core.py`, `tests/test_web_api_approval_summary.py`, `tests/test_convergence_and_preflight.py`).

- [x] T2 · Corregir falso timeout en `Base-Red` (`CA-2`)
  - Escribir tests en `tests/test_base_red_audit.py` cubriendo `exit_code=1`/`exit_code=0` con `"timed out"` y `"timeout expired"` en stdout/stderr (`FAIL_THEN_PASS` / `PASS_THEN_PASS`) y preservando timeouts reales (`timed_out=True`, `124`, `-9`, `137`, señal negativa con mensaje de timeout).
  - Implementar cambio mínimo en `src/compass_factory/core/base_red.py` (`classify_base_red_result`).
  - **Prueba Observada**: RED: `1 failed, 2 passed, 5 deselected in 0.12s` con `assert <BaseRedStatus.INCONCLUSIVE: 'inconclusive'> is <BaseRedStatus.FAIL_THEN_PASS>` (falso timeout). GREEN: `11 passed, 27 deselected in 0.12s` en `tests/test_base_red_audit.py -k "classify_base_red_result or covers_all_statuses"` y `51 passed in 4.94s` en la suite focalizada backend.

- [x] T3 · Enlace seguro a PR y `DeliverySummary` en tareas `COMPLETED` (`CA-3`)
  - Crear `web/src/features/task/prLink.ts` + tests unitarios (URLs `https:` `/pull/12` → `PR #12`, genérica `Ver PR`, rechazo de `javascript:`/`data:`).
  - Actualizar `web/src/features/task/TaskHeader.tsx`, crear `web/src/features/task/DeliverySummary.tsx` e integrarlo en `ThreadTab.tsx`; añadir enlace a PR en `RiskGateBriefing` (`AttentionBlock.tsx`).
  - **Prueba Observada**: RED: `Failed to resolve import "@/features/task/prLink"` y fallos de `link "PR #12"` / `region "Resumen de entrega"` ausentes. GREEN (tras añadir guarda de vigencia `stale`/`unknown`/histórico en `DeliverySummary`): cubierto en `npm --prefix web run test` (`41 passed (41) · 408 passed (408) in 11.24s`).

- [x] T4 · Parser y vista estructurada de `AUDIT_V1` (`CA-4`)
  - Crear `web/src/features/task/parseAuditReport.ts` y `web/src/features/task/AuditReportView.tsx` con tests unitarios (informe aprobado con verificados y sugerencias, informe con bloqueantes, JSON inválido/ausente con fallback, toggle «Ver texto original»).
  - Integrar `AuditReportView` en `StepOutputDetail` dentro de `web/src/features/task/ThreadTab.tsx`.
  - **Prueba Observada**: RED: `Failed to resolve import "@/features/task/parseAuditReport"` y `Unable to find an element with the text: APPROVED`. GREEN (tras validar conjunto cerrado de veredictos, tolerar cercas de código/mayúsculas/campos extra y renderizar `blocker.cause`): `parseAuditReport.test.ts` (`15 passed`), `AuditReportView.test.tsx` (`2 passed`) dentro de `408 passed (408)`.

- [x] T5 · Jerarquía limpia en Hilo (`CA-5`)
  - Crear `web/src/features/task/threadSteps.ts` con tests unitarios (`shouldCollapseContextBrief`, `partitionThreadSteps` separando `internal`, `supersededRetries` y `main`, conservando etapas sin recuperar y `< 2` reintentos con fallos abiertos).
  - Integrar en `web/src/features/task/ThreadTab.tsx` con `Disclosure` colapsado por defecto y conservación de `failure_cause` y «Ver detalle completo».
  - **Prueba Observada**: RED: `Failed to resolve import "@/features/task/threadSteps"` y `Unable to find role="button" and name "Ver contexto del encargo"`. GREEN: `Test Files 2 passed (2) · Tests 7 passed | 12 skipped (19) in 1.09s`.

- [x] T6 · Jerarquía en Evidencias y Aprobación, agrupación de `test_tampering` y Markdown en notas (`CA-6`)
  - Crear `web/src/features/evidence/riskRules.ts` con tests unitarios (`groupRiskRules`).
  - Actualizar `web/src/features/evidence/EvidenceTab.tsx` (subir `ReceiptMedia` y aviso `missing_captures` antes del recibo, agrupar `>= 2` reglas `test_tampering:*`, atenuar tono visual cuando `tampering_audit.status === "approved"` y plegar `> 2` razones, manteniendo intactas guardas de `stale`/`unknown`/histórico).
  - Actualizar `web/src/features/attention/AttentionBlock.tsx` (reutilizar `groupRiskRules` y mantener un único `.bg-accent-primary`).
  - Actualizar `web/src/features/evidence/CriterionEvidence.tsx` (renderizar «Notas pendientes» con `Prose`).
  - **Prueba Observada**: RED: `Failed to resolve import "@/features/evidence/riskRules"`, orden capturas/recibo falso, `data-tone="fail"` en lugar de `attention` y `**Regresión` sin renderizar. GREEN: `Test Files 3 passed (3) · Tests 7 passed | 43 skipped (50) in 1.08s`.

- [x] T7 · Diff agrupado por categoría (`CA-7`)
  - Crear `web/src/features/diff/groupDiffFiles.ts` con tests unitarios (código de producto, pruebas, documentación y specs; auto-plegado de pruebas/docs cuando `files.length > 10`).
  - Integrar en `web/src/features/diff/DiffTab.tsx` preservando `web/tests/e2e/diff.spec.ts`.
  - **Prueba Observada**: RED: `Failed to resolve import "@/features/diff/groupDiffFiles"`. GREEN (con key `${task_id}-${group.id}-${group.defaultOpen}` para reiniciar plegado al cambiar de tarea): `groupDiffFiles.test.ts` (`3 passed`) y `delivery-review-ux.spec.ts` + `diff.spec.ts` en verde dentro de `40 passed (19.7s)`.

- [x] T8 · E2E Playwright `Agent Eyes` + `visual-check` con `COMPASS_ARTIFACTS_DIR` (`CA-8`)
  - Crear `web/tests/e2e/delivery-review-ux.spec.ts` reutilizando `web/tests/e2e/helpers/deliveryReviewFixture.ts` (verificando resumen real, PR link, `AUDIT_V1` legible + toggle crudo, Hilo colapsado, capturas arriba, `test_tampering` agrupado, Markdown en notas, diff agrupado, `ariaSnapshot`, `0` overflow en `375x812`/`1280x800`, `0` errores de consola y `captureMobileEvidence`).
  - Ejecutar `ruff check src tests`, `pytest` focalizado y completo (`-n 2 --dist loadfile`), `npm --prefix web run typecheck && lint && check:tokens && test && test:e2e` (con y sin `COMPASS_ARTIFACTS_DIR`) y `compass check`.
  - **Prueba Observada**: E2E focalizado (sin `COMPASS_ARTIFACTS_DIR`): `40 passed (19.7s)`. Con `COMPASS_ARTIFACTS_DIR=/tmp/spec92-artifacts`: `6 passed (10.6s)` y se crearon `delivery-review-thread.png` (`209K`), `delivery-review-evidence.png` (`189K`), sus `.sha256` y el informe JSON (limpiado tras verificar). Static: `typecheck` OK, `lint` OK, `check-tokens: 132 file(s) scanned, 0 violations.` Vitest: `Test Files 41 passed (41) · Tests 408 passed (408) in 11.24s`. Ruff: `All checks passed!`. Backend completo: `2821 passed` (`test_a_cut_during_the_install_leaves_nothing_running` falló en shell ACP por `SIGHUP=SIG_IGN` y pasó aislado con `SIG_DFL`: `1 passed in 8.08s`). `compass check`: `=== COMPASS_CHECK_PASSED ===` (`431 completadas validas`).

- [x] T9 · Corregir ReDoS cuadrático en `_INTERNAL_LABEL_LINE_RE` y cobertura `ModuleNotFoundError` + `timed out` (Auditoría 1 #1 `[CRITICAL]`, #5 `[MINOR]`)
  - Sustituir `\s*` por espacio horizontal `[ \t]*` en `_INTERNAL_LABEL_LINE_RE` y `_TRAILING_INTERNAL_LABEL_RE` (`src/compass_factory/core/verification.py`).
  - Añadir tests de tiempo lineal (`" \n" * 5000 + "x"` en `< 0.1s`) y etiqueta partida multilínea (`"Resumen válido.\nRisk\n: detalle"`) en `tests/test_verification_core.py`, y test de `exit_code=1` + `timed_out=False` + `"timed out"` + `ModuleNotFoundError` en `tests/test_base_red_audit.py`.
  - **Prueba Observada**: RED (`pytest -q tests/test_verification_core.py tests/test_base_red_audit.py -k "adversarial_whitespace or multiline_split or dependency_error_over_timeout or extract_change_summary or classify_base_red_result"` antes del cambio): `2 failed, 1 passed, 39 deselected in 1.34s` (sanitización `1.0826s >= 0.1s` y multilínea devolvía `'Resumen válido.'` sin `Risk`). GREEN tras horizontales en `_INTERNAL_LABEL_LINE_RE`, `_TRAILING_INTERNAL_LABEL_RE` y `_MD_BULLET_RE` (detectado foco cuadrático residual de `0.145s`) y aplicar la cola antes de colapsar saltos de línea: `15 passed, 27 deselected in 0.12s`. Suite focalizada backend: `.venv/bin/ruff check src tests` → `All checks passed!`; `pytest -q tests/test_base_red_audit.py tests/test_verification_core.py tests/test_web_api_approval_summary.py tests/test_convergence_and_preflight.py` → `55 passed in 14.74s`.

- [x] T10 · Endurecer fallback de `auditOutcome` en `DeliverySummary`, reiniciar `Disclosure` por `task_id`, tests de `VERDICT:` duplicado/`__proto__` y `active:opacity-70` (Auditoría 1 #2 `[MAJOR]`, #4 `[MINOR]`, #5 `[MINOR]`, #6 `[NIT]`)
  - Restringir fallback de `auditOutcome` (`web/src/features/task/DeliverySummary.tsx`) a auditorías reales posteriores a la última frontera `build`/`implement`/`fix`/`verify`/`check`, con estado válido sin error técnico y línea explícita e inequívoca `VERDICT:`, añadiendo unit tests en `web/tests/unit/ThreadTab.test.tsx`.
  - Añadir `key` dependiente de `task_id` en los `Disclosure` de `ThreadTab.tsx`, `EvidenceTab.tsx` y `AttentionBlock.tsx`, con test de reinicio al cambiar de tarea.
  - Añadir tests de `VERDICT:` duplicado y clave `__proto__` en `web/tests/unit/parseAuditReport.test.ts`, y añadir `active:opacity-70` al botón de grupo en `web/src/features/diff/DiffTab.tsx`.
  - **Prueba Observada**: RED focalizado (`vitest run tests/unit/ThreadTab.test.tsx tests/unit/parseAuditReport.test.ts` antes de los cambios): `Test Files 1 failed | 1 passed (2) · Tests 7 failed | 34 passed (41)` (fallback aprobaba con `exit_code: 1`, `error` no vacío, prosa ambigua, `rdd_gate`, `skipped` y `review` superado por `build` posterior). GREEN focalizado: `Test Files 2 passed (2) · Tests 41 passed (41) in 1.71s`. Static: `typecheck` OK, `lint` OK, `check:tokens: 132 file(s) scanned, 0 violations.` Vitest completo en aislamiento: `Test Files 41 passed (41) · Tests 418 passed (418) in 10.04s` (una ejecución concurrente con Playwright mostró 3 fallos intermitentes ajenos en `chatManage`/`chatState` por MSW sin handler; la repetición aislada pasó completa). E2E focalizado: `40 passed (31.7s)`. `compass check`: `=== COMPASS_CHECK_PASSED ===` (`431 completadas validas`).
