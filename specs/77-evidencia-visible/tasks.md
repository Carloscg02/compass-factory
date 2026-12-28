# Verificación de la 77

- [x] CA-1 · Detalle de solo lectura y revisión exacta.
  - **Prueba Observada**: test_task_detail_projects_criterion_results_without_rewriting_receipt falló inicialmente por la ausencia del campo y luego al exigir una huella por fila. Ahora distingue histórico, vacío, rechazo, resultado por plataforma y revisión caducada. El JSON guardado se mantiene idéntico. Dos pruebas de importación del chat fallaron durante una edición de la API. Pasaron aisladas y luego las 2.301 de Python con el árbol estable.
- [x] CA-2 · Resultados visibles en la pestaña Evidencia.
  - **Prueba Observada**: EvidenceTab.test.tsx cubre estados, notas, identificadores rechazados, navegación y vigencia. Se reprodujeron el aviso ausente en histórico y el texto de éxito en información caducada. 349 Vitest en verde, typecheck, lint y check:tokens sin errores.
- [x] CA-3 · Interacción móvil y escritorio.
  - **Prueba Observada**: en evidence.spec.ts el primer clic interceptado no revela la prueba. El segundo sí y Enter vuelve a cerrarla. ariaSnapshot muestra mobile con Fallo y desktop con Superado. Sin desbordamiento ni errores de consola a 375x812 y 1280x800. En la repetición final Playwright salió con código 0, 217 aprobadas y una omisión prevista del tema móvil.
