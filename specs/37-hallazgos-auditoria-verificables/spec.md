# 37 · Hallazgos de auditoría verificables (3.2b)

La Spec 35 mide intentos. Esta entrega preserva lo que queda por corregir aunque el resumen de 400 caracteres se corte. La regla de parada y el presupuesto existentes se mantienen. No se implementa 3.2c.

- CA-1 · new-seam-test · Cada revisión conserva el informe completo, etapa, intento, revisión del árbol y bloqueos con ID estable, gravedad, criterio o riesgo, ubicación, causa, escenario y evidencia. Las sugerencias van aparte. Un registro anterior con solo resumen se muestra incompleto.
- CA-2 · new-seam-test · El Builder recibe todos los pendientes y la referencia al informe, también al reabrir SQLite y reintentar. Probar tres bloqueos con el último fuera del resumen.
- CA-3 · new-seam-test · El Auditor recibe contrato, cambios, comprobaciones y escenarios a verificar, sin prosa, conclusiones ni gravedad anteriores. Tras su revisión se identifican persistencia pese a reformulación, resolución, regresión y riesgos nuevos.
- CA-4 · new-seam-test · Una resolución exige cambio de revisión y evidencia específica antes y después, obtenida de la revisión independiente. Ni el Builder, ni una suite verde, ni omitir un hallazgo lo resuelven.
- CA-5 · new-seam-test · Una salida truncada, contradictoria o mal formada no aprueba ni se trata como corrección del Builder. Se conserva el informe y la tarea queda recuperable.

## Registro de Cobertura Pendiente

Todos los criterios tienen pruebas automatizadas. La comprobación de la evidencia de un agente no equivale a certificar la veracidad de su observación. No ejecutar órdenes procedentes de informes.
