# Spec 29 — Aprobación comprensible y tarjeta de decisión humana en kband

`task-3e9ce8ec56` · `aprobacion-comprensible-tarjeta-decision-kband` · Etapa de especificación

## Objetivo y límites

En la aprobación final, quien opera desde el móvil debe poder explicar qué cambió, qué exige revisión humana, qué se comprobó y qué evidencia respalda la decisión antes de actuar. En la Spec 28 el mensaje genérico de checkpoint dejaba estas preguntas abiertas incluso con pruebas superadas.

Se conserva la política de riesgo, la máquina de estados, el contrato de aprobación y merge y el acceso autenticado a artefactos. Sin migraciones de `factory.db`, dependencias nuevas, datos personales incrustados ni llamadas LLM adicionales. Se mantienen los límites de los ADR 0001–0003.

## Diseño y costuras públicas

- **Detalle de tarea.** En `adapters/web_api.py`, añadir al detalle un `approval_summary` opcional y tiparlo en `web/src/api/types.ts`. Reutilizar el recibo y los pasos ya leídos. Conservar los campos previos. Tomar el cambio del último resumen disponible de construcción del candidato, breve y saneado. Si falta, identificar la tarea por título y señalar que falta el detalle del cambio.
- **Riesgo y pruebas.** En `core/verification.py`, proyectar datos puros del recibo sin I/O. Conservar código y explicación de cada regla en orden, incluidos tamaño real frente al límite, ruta protegida, cambios en pruebas y vetos por criterios. Para reglas desconocidas conservar el identificador con texto neutro. Separar comprobaciones superadas y fallidas por nombre y cantidad. Sin resultados, indicar «Sin comprobaciones registradas». No recalcular el riesgo con la configuración actual.
- **Auditor.** Si hay aviso de `tampering`, usar el último paso real del Auditor (`code_audit` o `review`) correspondiente a esa verificación. Prima el resultado registrado sobre fragmentos de texto. Distinguir aprobación, cambios solicitados, escalado y dictamen no disponible. Un error técnico, una revisión omitida o un resumen truncado sin resultado inequívoco no acreditan aprobación. Nunca rescatar una aprobación anterior a otra revisión o a una nueva verificación. Mostrar la aprobación del candidato junto al aviso sin atribuir al Auditor una justificación específica ausente del registro.
- **Atención e hilo.** En `AttentionBlock`, resolver el detalle por tarea para `risk_gate` en ambas vistas, reutilizando la consulta disponible. Presentar cambio, motivo, pruebas con dictamen y capturas en filas antes de las acciones. Mantener intactas las decisiones ADR y pausas intermedias. Conservar estados de carga, vacío, error con reintento y datos disponibles. Usar el lienzo continuo de [diseño](../../docs/brain/design.md), tokens semánticos, foco visible, cifras tabulares y temas claro y oscuro.
- **Vigencia.** Abrir cada miniatura accesible en el visor existente. Usar solo imágenes disponibles del recibo actual con `evidence_stale === false` en el detalle y sin marca de caducidad en el recibo. Identificar las diagnósticas. Ante vigencia desconocida, caducidad o ausencia, omitir la miniatura y explicar el estado. Los resultados históricos nunca avalan el candidato actual.
- **Evidencias.** En `EvidenceTab`, separar «Riesgo alto · requiere revisión humana» del resultado técnico y mantener visible el aviso aunque la revisión sea favorable. En `BaseRedReceipt`, si el diagnóstico de recogida o importación señala un módulo ausente en la base, explicar que la prueba nueva no pudo ejecutarse allí y por eso no demuestra el fallo previo. Conservar el motivo técnico. Un código 2 aislado solo permite indicar «No concluyente». Mantener los demás resultados.

## Criterios de aceptación

### CA-1 · Contrato de detalle

- **Criterio**: `GET /api/tasks/{id}` devuelve para las mismas entradas el mismo resumen de cambio, reglas explicadas, pruebas superadas y fallidas y último dictamen aplicable si hubo avisos. Admite recibos históricos o ausentes sin romper campos previos ni invocar un LLM.
- **Vehículo**: new-seam-test (`tests/test_web_api_approval_summary.py`, `tests/test_verification_core.py`)
- **Esencial**: sí

### CA-2 · Decisión en pantalla

- **Criterio**: En `risk_gate`, el resumen y las capturas vigentes clicables preceden a «Aprobar y mergear» (único `primary`), «Solo aprobar» (`secondary`) y «Pedir cambios» (`ghost`). Playwright confirma orden y nombres accesibles con `ariaSnapshot`, cero desbordamiento horizontal y cero errores de página o consola en 375×812 y 1280×800. Registrar `[capture:aprobacion-movil]` con datos sintéticos si existe `COMPASS_ARTIFACTS_DIR`.
- **Vehículo**: visual-check (`web/tests/e2e/attention.spec.ts`, `web/tests/e2e/smoke-real.spec.ts`, `npm --prefix web run check:tokens`)
- **Esencial**: sí

### CA-3 · Interpretación del recibo

- **Criterio**: Vitest distingue revisión humana de fallo técnico, muestra junto a `tampering` la validación favorable solo cuando consta y explica «No concluyente» por módulos nuevos ausentes en `base_ref` únicamente con diagnóstico compatible. Sin evidencia vigente no aparecen capturas actuales ni validaciones engañosas.
- **Vehículo**: new-seam-test (`web/tests/unit/AttentionBlock.test.tsx`, `web/tests/unit/EvidenceTab.test.tsx`, `web/tests/unit/BaseRedReceipt.test.tsx`)
- **Esencial**: sí

### CA-4 · Integridad y regresiones

- **Criterio**: Finalizan con código 0 `pytest -q`, `ruff check src tests`, `npm --prefix web run check:tokens`, `npm --prefix web run typecheck`, `npm --prefix web run lint`, `npm --prefix web run test` (Vitest) y `compass check`. El cambio preserva Zero Personal Hardcoding y la independencia de `core/` respecto de adaptadores.
- **Vehículo**: existing-test (`pytest -q`, `ruff check src tests`, `compass check` y suites web indicadas)
- **Esencial**: sí

## Registro de Cobertura Pendiente

- CA-1 requiere crear la prueba HTTP y ampliar la del dominio con recibos parciales, reglas desconocidas y auditorías sucesivas o sin resultado.
- CA-2 requiere ampliar Playwright para comparar capturas vigentes y caducadas en ambas resoluciones y obtener la prueba visual móvil.
- CA-3 requiere casos Vitest con aviso validado y sin validar, y dos diagnósticos de salida 2 con causas distintas.
- CA-4 queda pendiente de ejecución sobre la implementación. Ningún criterio requiere verificación exclusivamente manual.
