# Plan 94 · Evidencia visual contractual

## Arquitectura y decisiones

Base `c63396c`, rama `feat/94-evidencia-contractual-visual`. Seguir [arquitectura](../../docs/brain/architecture.md), [ADR 0001–0003](../../docs/brain/decisions/index.md), [diseño](../../docs/brain/design.md) y [Spec 93](../93-evidencia-visual-local/spec.md). Se amplía el recibo JSON existente sin migración SQL ni cambio de esquema del encargo. Sin nuevo puerto, proveedor, agente ni ADR. TID251 sigue prohibiendo importar `compass_factory.adapters` desde `src/compass_factory/core/**`. Todas las rutas Python siguientes son relativas a `src/compass_factory/`.

## Costuras públicas y alcance de las pruebas

| Costura | Resultado observable | Límite |
|---|---|---|
| Lectura v2, `parse_planned_criteria`, `protect_criteria`, solicitudes a agentes | Objetivo, incidencias, protección y guías emitidas | Sin juzgar decisiones del modelo |
| Ejecución local de Verify con almacén temporal y comando controlado | Variables efectivas, pares PNG/sidecar, intento y recibo recargado | Sin Docker ni servicios externos |
| JSON y `project_criterion_evidence` | Compatibilidad, vigencia, estado, detalle y vínculo | Sin consultar disco desde la proyección |
| `evaluate_risk`, entrega y `format_pr_evidence_markdown` | Reglas, autorización y explicación | Sin publicar PR |
| Completar, `cancel_task`, reintento y `factory prune` | FSM, ficheros y recibo tras reabrir | Repositorios temporales únicamente |
| Detalle HTTP, Testing Library y Playwright | Orden, guardas, texto accesible, interacción y dos vistas reales | DOM y píxeles se verifican por separado |

## 1. Contrato y planificación · CA-1 a CA-4

Centralizar en dominio una gramática sin IGNORECASE, compartida por lectura de objetivos y etiquetas. Usar coincidencia completa de `[a-z0-9][a-z0-9-]{0,63}` por slug. En `core/criteria.py` distinguir objetivo libre de declaración que comienza por `capture:` tras retirar espacios exteriores. Validar la lista completa de uno o dos tokens separados por coma. Ante mezcla inválida, registrar una incidencia estable con ID y descartar la declaración entera para selección. Conservar el criterio y su carácter esencial. No buscar fragmentos dentro de prosa, comandos ni rutas. Aceptar el objetivo histórico entre corchetes como texto libre. Los corchetes de título y resumen sí piden capturas, sin crear vínculos contractuales.

En `core/contract.py` mantener la lista cerrada de campos v2 y compartir validación con el plan, incluida la ruta literal. Conservar texto, ID, esencialidad, vehículo y vistas pactadas ante debilitamiento, sin duplicar criterios restaurados. Admitir que el plan concrete un visual que carecía de vistas. Ajustar plantilla, `format_discovery_invariants_context`, la instrucción de `core/discovery.py` que pide dejar vacío el objetivo y el prompt de Builder en `core/orchestrator.py` (4383–4390). Indicar objetivo explícito, `captureMobileEvidence(page, 'slug')`, datos sintéticos y compatibilidad con `[capture:slug]`. Reutilizar las llamadas actuales.

En `_run_command_stage` resolver en este orden `fresh_task`, `prior_evidence`, `active_invariant_ids`, `command_criteria` y después `labels`. Recorrer objetivos visuales en orden de criterio y token, etiquetas de `fresh_task.title` y resumen del último paso exitoso de `BUILD_ROLES` de agente. Deduplicar conservando la primera aparición y truncar al final a dos. Compartir la expresión de etiquetas con `_CAPTURE_TAG_RE` de `core/verification.py` (1133), sin borrar variantes que el extractor rechaza. No alterar `cited_tests` ni el aislamiento de la comparación contra la base.

## 2. Acreditación y vigencia · CA-5 a CA-7, CA-14

En `_run_command_stage`, construir `selected` con los nombres exactos `<slug>.png`. Primero reemplazar en cada medio de `collected_media` el `stage_id`, el `attempt` y el indicador final `diagnostic=media.diagnostic or not report.passed or media.path not in selected`. Solo entonces calcular `captured` con las capturas válidas de ese lote, antes de mezclar con artefactos anteriores. Particionar `labels` en `captured_labels` y `missing_captures` por pertenencia a `captured`. Guardar ambas incluso vacías en cada intento. Mantener `O_NOFOLLOW`, creación exclusiva `xb`, rechazo de symlinks, validación de `.sha256` y comparación del candidato. No confundir la huella del build con la del candidato.

Añadir al final de `VerificationEvidence` en `core/models.py` la tupla con valor predeterminado vacío. En `core/verification.py` escribir lista JSON y leer con la conversión tolerante existente. En `core/criterion_evidence.py` aplicar la tabla de la spec antes de la ruta genérica de invariantes. Conservar controles de duplicidad y reutilizar `_evidence_vigencia_problem` (incluye `stale_by_sync`, intento positivo y SHA-256 del candidato). Sin dependencia de un recibo de aceptación ni de informes de tests.

Para checks verdes combinar etiquetas persistidas y capturas no diagnósticas con digest válido del mismo intento y etapa, cotejando nombres exactos contra objetivos explícitos. Nunca reconstruir objetivos desde ficheros. Calcular faltantes por criterio incluso si el tope global dejó una vista fuera de la selección. No atribuir una captura pasada a un intento nuevo. Añadir `captured` al vocabulario de Markdown y resumen compacto sin contabilizarlo como superado.

## 3. Decisión de entrega · CA-8

En `core/models.py` alinear `CriteriaContract.auto_merge_veto_reason` con el veto visual respetando vetos previos. En `core/risk_gate.py` acumular `criteria:essential-visual-check` una sola vez en `criteria_rules` junto a las reglas existentes. Esto exige aprobación aun con política automática y riesgo bajo. Conservar cualquier riesgo alto independiente.

Mantener `evidence_gap` como indicador de ejecución y vigencia porque también condiciona la sincronización previa al push. En la etapa de riesgo pasar a `evaluate_risk` un argumento opcional, vacío por defecto, con los slugs ausentes del recibo vigente y verde. Incluir `missing_captures` y las ausencias contractuales que detecte la misma lógica de proyección, sin analizar texto de `detail`. Intersectar con objetivos visuales esenciales del contrato activo. Solo si hay intersección añadir una vez `evidence:missing-capture`. Preservar la precedencia de fallos, ausencia de ejecución y obsolescencia. No convertir una brecha en fallo de comando. Probar también el caso de un título sin objetivo contractual. Explicar las dos reglas en `explain_risk_rule` y en `format_pr_evidence_markdown` con las vistas concretas en el desglose. La acreditación nunca concede permiso de fusión.

## 4. Ciclo de vida · CA-9 y CA-10

Reutilizar `_maybe_auto_prune_media_artifacts` para COMPLETED y CANCELLED exclusivamente. Mantener `ArtifactsConfig.auto_prune_on_complete = False`. Tras persistir CANCELLED en `cancel_task`, resolver configuración efectiva y podar en best-effort, independientemente de `cleanup_worktree`. Si falta configuración o almacén, omitir la poda. Aislar también errores de resolución, listado y persistencia de la limpieza, sin perder notificación, cascada ni resultado de cancelación. Usar `delete_media_artifacts` y actualizar solo `artifacts` del recibo, conservando el parche y los metadatos. No ampliar la poda del worktree.

Para FAILED no invocar limpieza automática. Probar en `core/hygiene.py` la retención de `factory prune` (`retention_days` o retención específica de artefactos), dry-run y protección de tareas aparcadas o con worktree recuperable. La poda explícita de tareas elegibles sigue su política propia.

## 5. Detalle y vista · CA-7, CA-11 a CA-13

En `adapters/web_api.py` mantener el orden estable actual que deja `pass` al final y la comprobación de `checked_digest` para filas vinculadas. No generar URLs desde etiquetas. En `web/src/api/types.ts` reflejar `captured_labels?` y el estado `captured` conservando tolerancia a estados desconocidos. En `web/src/features/evidence/CriterionEvidence.tsx` usar la leyenda completa y señal `attention` o `idle`, proteger `captured` igual que `pass` ante vigencia incierta. En `EvidenceTab.tsx` destacar las ausencias con sus slugs, diferenciando historial de evidencia vigente. Preservar concordancia de intento y candidato, ocultación de medios, estados Loading, Empty, Error con reintento y Populated. Mantener filas continuas, divisores, glifos y tokens existentes, con texto ajustable en móvil.

En `web/tests/e2e/evidence.spec.ts` preparar una tarea sintética vigente con dos visuales esenciales, uno acreditado y otro ausente, y un test superado como control de orden. Abrir Evidencias, desplegar el detalle ausente y encuadrar ambas filas antes de `captureMobileEvidence(page, 'evidencia-visual')`. Una escena en dos proyectos permite comparar exactamente el mismo estado. El comando local de Spec 93 produce las dos capturas sin modificar el filtro móvil de Factory. No subir PNG al repositorio. Verificación y auditoría en [tasks.md](tasks.md).
