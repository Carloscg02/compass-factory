# Plan Técnico · Spec 92 · UX de revisión de entrega y aprobación en `kband`

## 1. Architecture Alignment
- **Dominio puro (`src/compass_factory/core/`)**: cambios estrictamente puros y sin I/O en `verification.py` (`extract_change_summary`, `_sanitize_change_summary`) y `base_red.py` (`classify_base_red_result`). Se respeta `TID251` (cero imports de `adapters` en `core`).
- **Frontend (`web/src/features/`)**: lógica pura separada en módulos cohesivos (`prLink.ts`, `parseAuditReport.ts`, `threadSteps.ts`, `riskRules.ts`, `groupDiffFiles.ts`) y componentes presentacionales finos reutilizando primitivos de `web/src/ui/` (`Section`, `Row`, `RowList`, `Disclosure`, `SignalGlyph`, `SignalLabel`, `MetaSep`) y `Prose` (`web/src/features/chat/Prose.tsx`).
- **Compatibilidad API**: no se introducen cambios incompatibles en `GET /api/tasks/{id}`; no se añaden endpoints, migraciones ni llamadas LLM.

## 2. ADR Gate
Consultado `docs/brain/decisions/index.md` (`ADR-0001`..`ADR-0004`):
- Respeta arquitectura hexagonal (`ADR-0001`), motor por etapas (`ADR-0002`), PWA y evidencias multimedia (`ADR-0003`) y separación del chat (`ADR-0004`).
- No se introduce ningún patrón arquitectónico irreversible nuevo; no se requiere ADR adicional.

## 3. UI / Frontend Gate
- Consultado `docs/brain/design.md` (`precision-light`, modo claro/oscuro, Anti-Carditis, tokens-only en `web/src/styles/tokens.css`).
- Prohibido: hex/px mágicos, `style` inline, tarjetas redondeadas flotantes, pills pastel, sombras en filas o gradientes.
- `E2E / Browser UI Tests (Agent Eyes)` ya está configurado en `docs/brain/architecture.md` (`npm --prefix web run test:e2e`, Playwright `ariaSnapshot`, `375x812`/`1280x800` overflow check, `0` console errors, `COMPASS_ARTIFACTS_DIR`).

## 4. Mapa de cambios por archivo

### Backend
1. `src/compass_factory/core/verification.py`
   - Ampliar `_CHANGE_SUMMARY_LIMIT` a `360`.
   - Definir `_CONSOLIDATE_STAGE_IDS` (`{"consolidate"}`) y limpiar coletillas finales internas (`Risk:`, `Riesgo:`, `Verification:`, `Checks:`, `VERDICT:`) en `_sanitize_change_summary`.
   - En `extract_change_summary`, buscar primero un paso exitoso de `consolidate` posterior al último paso de construcción (`build`/`implement`/`fix`). Si no existe o no tiene texto útil tras sanear, mantener la lógica exacta sobre el último paso de construcción (sin retroceder a un `build` anterior rechazado).
2. `src/compass_factory/core/base_red.py`
   - En `classify_base_red_result`, considerar timeout solo si `timed_out=True`, `base_result.exit_code in {124, -9, 137}`, o (`base_result.exit_code < 0` y coincide con `_TIMEOUT_PATTERNS`). No disparar timeout por texto dentro de stdout/stderr cuando `exit_code in {0, 1}`.

### Frontend
3. `web/src/features/task/prLink.ts` (nuevo)
   - `parsePrLink(rawUrl: string | null | undefined): { href: string; label: string } | null`: valida con `new URL(...)` que `protocol` sea `http:` o `https:`; formatea `PR #N` si el pathname coincide con `/\/pull\/(\d+)(?:\/|$)/`, de lo contrario `Ver PR`.
4. `web/src/features/task/TaskHeader.tsx`
   - Mostrar enlace clicable `parsePrLink(task.pr_url)` (`target="_blank" rel="noopener noreferrer"`) en la fila de metadatos.
5. `web/src/features/task/parseAuditReport.ts` (nuevo)
   - `parseAuditReport(raw: string)`: extrae de forma segura la línea `AUDIT_V1: {...}` y `VERDICT: ...` validando tipos de `blockers`, `verified` y `suggestions`. Devuelve `null` ante JSON corrupto, duplicado o ausente (fail-safe hacia el renderizado crudo).
6. `web/src/features/task/AuditReportView.tsx` (nuevo)
   - Vista plana Anti-Carditis del informe `AUDIT_V1` con veredicto (`SignalGlyph`), resumen tabular (`Bloqueantes`, `Verificados`, `Sugerencias`) y listas limpias separadas por divisores `1px border-subtle`.
7. `web/src/features/task/threadSteps.ts` (nuevo)
   - `shouldCollapseContextBrief(brief: string): boolean` (`> 400` chars o `> 6` líneas).
   - `INTERNAL_STEP_RUNNERS` (`early_feedback`, `criteria_contract`, `risk_gate`, `merge_governance`, `pr_delivery`, `retry`, `human_governance`, `operational_context`, `dependency_gate`, `worker_recovery`, `budget_breaker`, `review_breaker`, `order_contract`, `final_audit`, `brain_gate`, `semantic_decision_gate`, `rdd_gate`, `git_sync`).
   - `partitionThreadSteps(steps: readonly StepRunRecord[])`: separa `main`, `supersededRetries` y `internal`. Regla conservadora de colapso de reintentos: un paso fallido es *superado* si existe un paso posterior con el mismo `stage_id` y estado exitoso (`success`/`completed`, `exit_code === 0`); solo se mueve a `supersededRetries` cuando **no hay etapas fallidas sin recuperar** o existen **`>= 2` reintentos superados**. (Así se mantienen intactas vistas pequeñas de diagnóstico como `thread-summary.spec.ts`).
8. `web/src/features/task/DeliverySummary.tsx` (nuevo)
   - Sección compacta `Resumen de entrega` para tareas `COMPLETED` con `approval_summary`, `verification_evidence` o `pr_url`: qué cambió (`change_summary`), comprobaciones (`checks.summary`), dictamen de auditoría (si existe `tampering_audit` o último paso `review`/`code_audit`), enlace seguro a PR y accesos rápidos a `../evidence` y `../diff`.
9. `web/src/features/task/ThreadTab.tsx`
   - Integrar `DeliverySummary` en `COMPLETED`.
   - Plegar `context_brief` largo bajo `Disclosure` («Ver contexto del encargo»); mantener breves expandidos.
   - Renderizar `main`, `Disclosure` «Reintentos anteriores superados (N)» (si no vacío) y `Disclosure` «Actividad interna (N)» (si no vacío).
   - En `StepOutputDetail`, cuando `!isCommand && !original`, si `parseAuditReport(output)` devuelve datos válidos, renderizar `AuditReportView`; el botón «Ver texto original» muestra siempre el texto/JSON crudo.
10. `web/src/features/evidence/riskRules.ts` (nuevo)
    - `groupRiskRules(rules: readonly ExplainedRiskRule[])`: devuelve `{ regular: ExplainedRiskRule[]; tampering: ExplainedRiskRule[] }`; cuando `tampering.length >= 2`, los consumidores muestran una única fila resumen con `Disclosure` (`Ver detalle (N)`).
11. `web/src/features/evidence/EvidenceTab.tsx`
    - Subir `ReceiptMedia` y aviso `missing_captures` por encima de `Recibo de verificación` (si `validEvidence`).
    - Reutilizar `groupRiskRules` en `Riesgo de entrega`.
    - En el aviso de manipulación de `Recibo de verificación`, cuando `tamperingAudit?.status === "approved"`, mantener literalmente `"Posible manipulación de tests detectada"` y `"Candidato aprobado por el Auditor"`, usando tono `attention`/`idle` discreto en la cabecera y plegando `> 2` razones en un `Disclosure`.
    - Conservar sin cambios todas las guardas de `evidence_stale`, vigencia desconocida e histórico sin huella.
12. `web/src/features/attention/AttentionBlock.tsx`
    - Mostrar enlace seguro `parsePrLink(mergeGovernance?.pr_url ?? task.pr_url)` dentro de `RiskGateBriefing`.
    - Reutilizar `groupRiskRules` para agrupar `>= 2` reglas `test_tampering:*` en un `Disclosure` (`Ver detalle (N)`).
    - Mantener un único botón `.bg-accent-primary` por vista y la miniatura vigente antes de `"Aprobar y mergear"`.
13. `web/src/features/evidence/CriterionEvidence.tsx`
    - Renderizar cada nota de `pending_coverage` con `Prose` (estilado compacto, sin HTML crudo).
14. `web/src/features/diff/groupDiffFiles.ts` (nuevo) y `web/src/features/diff/DiffTab.tsx`
    - Categorizar cada `DiffFileData` en `code` (`Código de producto`), `tests` (`Pruebas`) o `docs` (`Documentación y specs`).
    - Con `< 2` categorías, render plano actual. Con `>= 2` categorías, cada grupo tiene cabecera desplegable (`aria-expanded`) con contadores y `+add / −del`; si el total de archivos es `> 10`, `tests` y `docs` arrancan plegados y `code` expandido.
    - Mantener heading `"Archivos modificados"` (`level: 2`), `DiffFile.tsx` expandido, `large.ts` (`> 400` líneas) plegado, `icon.png` como `"Binary file"` y `[data-diff-scroll="true"]` conteniendo el scroll horizontal.

## 5. Estrategia de verificación
- Python: `PYTHONPATH=src /home/carlos/kband-antigravity/.venv/bin/pytest` (pruebas focalizadas y suite completa `-n 2 --dist loadfile`) + `.venv/bin/ruff check src tests` + `compass check`.
- Web: `npm --prefix web run typecheck && npm --prefix web run lint && npm --prefix web run check:tokens && npm --prefix web run test`.
- Playwright E2E (`Agent Eyes`): `npm --prefix web run test:e2e` (móvil `375x812` y escritorio `1280x800`), con y sin `COMPASS_ARTIFACTS_DIR`.
- Capturas reales comparativas Antes vs. Después (`thread`, `evidence`, `diff` × `mobile`, `desktop`) incrustadas en el chat para el operador.
