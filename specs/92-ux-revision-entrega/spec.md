# Spec 92 · UX de revisión de entrega y aprobación en `kband`

## Contexto del problema
Al revisar una entrega real completada (modelo `task-16cc6f28ec`, PR fusionada con 6/6 controles en verde), la experiencia de lectura en `kband` presenta seis fricciones concretas:

1. **Resumen engañoso y PR oculta**: `extract_change_summary` toma solo la última ejecución de `build`/`implement` (a menudo una ronda final de correcciones de auditoría con coletillas internas como `Risk: item 3 (...)`), truncada a 240 caracteres; la `pr_url` no aparece en cabecera ni en el briefing de `risk_gate`, y las tareas `COMPLETED` carecen de un resumen ejecutivo de entrega.
2. **Falso timeout en `Base-Red`**: `classify_base_red_result` marca como `"Base-Red execution timed out."` cualquier salida que contenga `timed out`/`timeout expired` aunque `timed_out=False` y `exit_code == 1` (tests que contienen esas palabras en sus nombres o aserciones).
3. **`AUDIT_V1` ilegible**: al desplegar el detalle completo de una etapa `review`/`code_audit`, se muestra el JSON crudo en una sola línea en lugar de una vista estructurada de veredicto, bloqueantes, escenarios verificados y sugerencias.
4. **Hilo saturado de ruido mecánico y reintentos**: el `context_brief` largo se vuelca expandido arriba y los pasos internos (`early_feedback`, `criteria_contract`, `risk_gate`, `merge_governance`, `pr_delivery`, `retry`, etc.) se mezclan al mismo nivel que la entrega vigente y los reintentos fallidos ya superados.
5. **Jerarquía invertida y alertas repetidas en Evidencias y Aprobación**: las capturas y vídeos vigentes quedan al final de `Evidencias`; 14 avisos `test_tampering:*` se repiten como 14 filas en `AttentionBlock` y `EvidenceTab` incluso cuando el Auditor aprobó el candidato; y las «Notas pendientes» en `CriterionEvidence` muestran asteriscos/backticks de Markdown sin formatear.
6. **Diff plano en entregas grandes**: `DiffTab` lista todos los archivos sin agrupar por categoría (código de producto, pruebas, documentación y specs).

---

## Criterios de Aceptación (CA)

- **CA-1 · `new-seam-test`** — **Resumen de entrega fiel y sin etiquetas internas (`extract_change_summary`)**:
  En `src/compass_factory/core/verification.py`, `extract_change_summary` prefiere una etapa `consolidate` exitosa posterior al último paso de construcción si contiene texto útil; al sanear el resumen de construcción o consolidación elimina coletillas internas de cola (`Risk:`, `Riesgo:`, `Verification:`, `Checks:`, `VERDICT:`), trunca limpiamente en límite de frase o palabra hasta 360 caracteres (nunca a mitad de palabra si hay espacios) y mantiene el invariante existente de no reutilizar un `build` anterior rechazado cuando el último `build` no dejó texto útil y no hay `consolidate` posterior.
- **CA-2 · `new-seam-test`** — **Sin falsos timeouts en `Base-Red` (`classify_base_red_result`)**:
  En `src/compass_factory/core/base_red.py`, una ejecución con `timed_out=False` y `exit_code == 1` o `exit_code == 0` cuya salida menciona `timed out` o `timeout expired` no se clasifica como `"Base-Red execution timed out."`: `exit_code == 1` sin error de entorno/dependencia clasifica como `FAIL_THEN_PASS`, y `exit_code == 0` (`passed=True`) como `PASS_THEN_PASS`. Los timeouts reales (`timed_out=True`, `exit_code in {124, -9, 137}`, o `exit_code < 0` con mensaje de timeout) siguen clasificando como `INCONCLUSIVE` por timeout.
- **CA-3 · `new-seam-test`** — **Enlace seguro a PR y resumen de entrega en `COMPLETED` / `AWAITING_APPROVAL`**:
  `TaskHeader.tsx` muestra un enlace clicable a la PR (`PR #N` cuando la URL corresponde a `/pull/N`, o `Ver PR` para otras URLs válidas; solo esquemas `http:`/`https:`, `target="_blank" rel="noopener noreferrer"`, rechazando `javascript:`/`data:`/otros) cuando `task.pr_url` existe. `AttentionBlock.tsx` muestra también el enlace seguro a la PR en `RiskGateBriefing`. `ThreadTab.tsx` muestra una sección `Resumen de entrega` en tareas `COMPLETED` (cuando hay `approval_summary`, `verification_evidence` o `pr_url`) con qué cambió, estado de comprobaciones, dictamen de auditoría, enlace a la PR y enlaces rápidos a `Evidencias` y `Diff`.
- **CA-4 · `new-seam-test`** — **Renderizado estructurado de `AUDIT_V1`**:
  Al expandir «Ver detalle completo» en un paso de `ThreadTab.tsx` cuya salida contiene una línea `AUDIT_V1:` con JSON válido y `VERDICT:`, se muestra una vista estructurada legible (veredicto con `SignalGlyph`, contadores de bloqueantes/verificados/sugerencias, bloqueantes con severidad/criterio/ubicación/escenario/evidencia, escenarios verificados y sugerencias), conservando el botón «Ver texto original» para inspeccionar el JSON crudo. Si `AUDIT_V1` es inválido o está ausente, cae sin error al renderizado existente.
- **CA-5 · `new-seam-test`** — **Jerarquía limpia en Hilo (`ThreadTab.tsx`)**:
  - Un `context_brief` largo (`> 400` caracteres o `> 6` líneas) aparece plegado por defecto bajo un `Disclosure` («Ver contexto del encargo»); los breves se muestran directamente.
  - Los pasos internos/mecánicos (`runner` en el conjunto de telemetría interna: `early_feedback`, `criteria_contract`, `risk_gate`, `merge_governance`, `pr_delivery`, `retry`, `human_governance`, `operational_context`, `dependency_gate`, `worker_recovery`, `budget_breaker`, `review_breaker`, `order_contract`, `final_audit`, `brain_gate`, `semantic_decision_gate`, `rdd_gate`, `git_sync`) se agrupan en un `Disclosure` colapsado por defecto («Actividad interna»).
  - Los reintentos fallidos ya superados por un éxito posterior de la misma etapa se agrupan en un `Disclosure` colapsado por defecto («Reintentos anteriores superados») cuando no hay etapas fallidas sin recuperar o existen `>= 2` reintentos superados; al desplegarlo se conservan las etiquetas `failure_cause` y «Ver detalle completo».
- **CA-6 · `new-seam-test`** — **Evidencias y Aprobación sin ruido repetitivo y con capturas primero**:
  - En `EvidenceTab.tsx`, las capturas y vídeos vigentes (`ReceiptMedia` y aviso de capturas ausentes) aparecen antes del recibo de comandos y las reglas de riesgo.
  - Tanto en `EvidenceTab.tsx` como en `AttentionBlock.tsx`, `>= 2` reglas `test_tampering:*` se agrupan en una única fila resumen colapsable (`Ver detalle (N)`). En `EvidenceTab.tsx`, cuando `tampering_audit.status === "approved"` y la evidencia es vigente, el aviso conserva el texto requerido («Posible manipulación de tests detectada») pero atenúa el tono rojo a neutro/atención junto al dictamen verde del Auditor, plegando listas de `> 2` razones en un `Disclosure`. Se mantienen intactas todas las guardas de `evidence_stale`, vigencia desconocida e histórico sin huella.
  - En `CriterionEvidence.tsx`, las «Notas pendientes» renderizan Markdown seguro mediante `Prose` (sin HTML crudo).
- **CA-7 · `new-seam-test`** — **Diff agrupado por categoría (`DiffTab.tsx`)**:
  Un agrupador puro clasifica los archivos en `Código de producto`, `Pruebas` y `Documentación y specs` con contadores de archivos y `+add / −del` por grupo. Con `>= 2` categorías, cada grupo tiene cabecera y plegado; en diffs grandes (`> 10` archivos), `Pruebas` y `Documentación y specs` arrancan plegados dejando `Código de producto` expandido.
- **CA-8 · `visual-check`** — **Verificación visual y DOM vivo (`Agent Eyes` + `COMPASS_ARTIFACTS_DIR`)**:
  Playwright E2E (`web/tests/e2e/delivery-review-ux.spec.ts`) sobre el fixture realista de revisión de entrega verifica `ariaSnapshot`, `0` overflow horizontal en `375x812` y `1280x800`, `0` errores de consola/página, `0` violaciones de `check:tokens`, y genera capturas selectivas vía `COMPASS_ARTIFACTS_DIR` (`captureMobileEvidence`) para Hilo y Evidencias sin fallar ni crear directorios residuales cuando `COMPASS_ARTIFACTS_DIR` no está definida. Adicionalmente se generan capturas reales comparativas Antes vs. Después (móvil `375x812` y escritorio `1280x800`) de Hilo, Evidencias y Diff para inspección visual del operador en el chat.

---

## Seams bajo prueba
- `src/compass_factory/core/verification.py` (`extract_change_summary`, `build_approval_summary`): resume entregas reales sin etiquetas internas ni truncados bruscos; no captura lógica de I/O ni SQLite.
- `src/compass_factory/core/base_red.py` (`classify_base_red_result`): distingue fallos reales de test con texto `timed out` de timeouts reales; no ejecuta subprocesos reales.
- `GET /api/tasks/{id}` en `src/compass_factory/adapters/web_api.py`: verifica compatibilidad del contrato `approval_summary` devuelto sin llamadas LLM; cubierto por tests existentes y ampliaciones dirigidas.
- Helpers puros frontend (`prLink.ts`, `parseAuditReport.ts`, `threadSteps.ts`, `riskRules.ts`, `groupDiffFiles.ts`): validan seguridad de URL, parsing resiliente de `AUDIT_V1`, partición de pasos, agrupación de reglas y categorización del diff sin montar el DOM.
- Componentes React (`TaskHeader`, `DeliverySummary`, `ThreadTab`, `EvidenceTab`, `AttentionBlock`, `CriterionEvidence`, `DiffTab`) vía Vitest + Testing Library + MSW: comprueban accesibilidad, seguridad ante evidencia obsoleta/histórica, interacciones y renderizado Markdown seguro.
- Playwright E2E (`web/tests/e2e/delivery-review-ux.spec.ts` + specs existentes impactadas): verifica flujo integrado en `375x812` y `1280x800`, `ariaSnapshot`, `0` overflow, `0` errores de consola y capturas reales vía `COMPASS_ARTIFACTS_DIR`.

---

## Registro de Cobertura Pendiente
Todos los criterios (`CA-1`..`CA-8`) quedan cubiertos por verificación automatizada (`new-seam-test` y `visual-check` con Playwright + `COMPASS_ARTIFACTS_DIR`). No existen criterios `manual-only` en esta spec.
