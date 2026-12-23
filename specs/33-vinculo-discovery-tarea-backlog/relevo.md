# Relevo independiente · Ficha 3.2a

La corrección de despliegue de 3.2 se integró como `83d78d1` en la PR 8. El trabajo de Spec 33 queda separado en `codex/33-vinculo-discovery` con cambios locales sobre `1b0f7e1`. No lanzar de nuevo la tarea de 3.2. En la VPS la ficha se importó como DONE y la sesión CONFIRMED apunta al intento histórico FAILED, aún sin vínculo directo en la ficha. No modificar datos en producción durante el desarrollo.

## Para continuar desde Antigravity

Abrir el checkout local de `compass-factory` en la rama `codex/33-vinculo-discovery`. Revisar `git status -sb`, los archivos nuevos y `git diff 1b0f7e1`. No descartar el trabajo previo ni lanzar la ficha desde kband. La cabecera de [handoff](../../docs/brain/handoff.md) sobre 3.2 es anterior al despliegue. Contrastar la rama con `master` antes de la verificación final.

Leer [AGENTS.md](../../AGENTS.md), la [ficha 3.2a](../../docs/brain/backlog.md#p0-32a--vincular-ficha-discovery-y-tarea-sin-duplicar-lanzamientos-open), [spec](spec.md), [plan](plan.md) y [tareas](tasks.md). Revisar la solución de forma independiente, añadir una prueba que reproduzca cada fallo y corregirlo. Para UI seguir el contrato de diseño. Mantener el diagnóstico de `factory backlog repair-link` en SQLite temporal.

## Revisión pendiente

El auditor emitió REQUEST_CHANGES tras la primera implementación. Las pruebas locales iniciales pasaron (753 Python, 111 Vitest y 85 Playwright con una omisión prevista), pero faltan estos controles.

- **Fase**. Crear una fase con Discovery activo y comprobar la opción de lanzamiento en la interfaz. Respetar que una fase se divide en hijas. No ofrecer una acción que siempre falla. Cubrir también la consulta de confirmaciones históricas.
- **Poda**. Descartar una sesión, simular más de 30 días y podar. La ficha debe poder lanzarse o volver a Discovery. Evitar referencias colgantes al borrar y conservar evidencia confirmada aún necesaria para reintento y reparación.
- **Dos vías de lanzamiento**. Añadir a la conversación un requisito ausente de la ficha y competir entre confirmar y lanzar. Si el lanzamiento consume la sesión, debe usar el encargo completo. Alternativamente exigir confirmación o descarte antes de lanzar desde la ficha. Comprobar una única tarea y que no se pierde el requisito.
- **Móvil**. En la PWA de producción, la ficha de 3.2a con el nombre real de la fase 3 produce un ancho de 438 px en pantalla de 375 px. El enlace a la fase mide 421 px. Probar ese título en Playwright, comprobar el ajuste de línea en BacklogDetail y exigir que el ancho del documento no supere el viewport.

Ejecutar los [comandos del proyecto](../../docs/brain/architecture.md#2-verification-commands), registrar las pruebas observadas en `tasks.md`, repetir la auditoría independiente y consolidar el cerebro antes de solicitar aprobación de fusión. Mantener el despliegue de 3.2a y la reparación de registros como decisiones separadas.
