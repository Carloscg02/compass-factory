# Relevo de kband · 28 de diciembre de 2026

## Situación y siguiente paso

- `063039b` integró las specs 63–67 en master y se comprobó en la web pública el 28 de diciembre según el relevo del equipo. La referencia de vuelta atrás es `kbandv0`. La [65](../../specs/65-auditoria-y-vacio/spec.md) conserva hallazgos válidos y distingue pruebas ausentes, la [66](../../specs/66-fallo-anterior/spec.md) avisa de fallos anteriores y la [67](../../specs/67-stage-result/spec.md) da nombre al resultado de etapa.
- [Spec 68](../../specs/68-evidencia/spec.md) integrada y desplegada en `1927d72` el 28 de diciembre. [CI verde](https://github.com/Carloscg02/compass-factory/actions/runs/52264811459), revisión pública, salud, JS, CSS y servicios comprobados. Backlog actualizado sin conflictos. [Cómo leer la evidencia](modules/criteria-contract.md). Quedan abiertos los seis objetivos.
- [Spec 69](../../specs/69-publicacion-pr/spec.md) (`1fd1d53`). [Publicación del candidato](modules/remote-delivery-and-telegram-bot.md) compartida entre puerta, aprobación y final. No se ha abierto una PR real con este cambio.
- [Spec 70](../../specs/70-evidencia-aceptacion/spec.md) (`06e1215`), sobre la 69. Enlaza los criterios `invariant:<id>` con [resultados de aceptación registrados](modules/criteria-contract.md). Carlos aprobó integrar ambas el 28 de diciembre. El despliegue se comprueba en `/revision.txt`.
- Specs [71](../../specs/71-pruebas-por-criterio/spec.md), [72](../../specs/72-web-por-criterio/spec.md) y [73](../../specs/73-incidente-64-banco/spec.md), integradas y desplegadas en `f9b0836` el 28 de diciembre. [CI verde](https://github.com/Carloscg02/compass-factory/actions/runs/52310391204), servicios activos, salud, revisión y entrada pública a 375 y 1280 px verificadas. Cada criterio que nombra su prueba de pytest, Vitest o Playwright muestra [su resultado propio](modules/criteria-contract.md). Las dos causas del incidente de la 64 están en el [banco](modules/factory-bench.md).
- En local sobre esa base, pendientes de aprobación de Carlos para integrar y desplegar desde `codex/76-coste-entrega`. La [74](../../specs/74-auditoria-cortada/spec.md) (`dbb40f7`) recupera bloqueos completos sin confirmar. El recuento puede omitir información perdida. La [75](../../specs/75-intervenciones/spec.md) (`a4cb04c`) y la [76](../../specs/76-coste-entrega/spec.md) distinguen ayuda y gasto en [el informe de entregas](modules/delivery-telemetry.md). Sin cambios de política, permisos ni interfaz web.
- En 3.4 quedan la pertinencia de las aserciones, los criterios rechazados y la vista de evidencias. No equiparar la huella de configuración de aceptación a la del ejecutable. Cualquier incremento adicional se acuerda aparte.
- `task-a482b61388` falló en review y se recuperó manualmente en la [64](../../specs/64-filtro-proyecto/tasks.md). No relanzar ni limpiar el worktree de la VPS. Antes de registrar la [resolución manual](modules/task-retry.md), comprobar el estado remoto y obtener autorización. Contabilizar el rescate.
- Borradores locales con contrato anterior. Revisar únicamente `git diff 2a0a2da..d10c253` para 3.4 (parcial) y `git diff 755658f..2a0a2da` para 3.5. Adaptar y auditar cada incremento. La 3.3b ya está integrada. La copia local está en `guides/respaldo-bloques-451a35e/borradores.bundle`.

## Incidente del filtro de proyectos
- En `task-a482b61388` el registro provisional de explore indicaba `all_checks_passed=true` con cero comprobaciones, cero criterios y tres huecos. No demuestra una aprobación incorrecta. Usar como caso negativo en 3.4.
- Primer verify fallido por falta de bwrap confirmada en el paso 317. En 51deb6c reproducir con `PATH="$PWD/.venv/bin" .venv/bin/python -m pytest -q tests/test_chat_agents.py -k 'opencode_closes_its_own or the_other_home_of_opencode'`. El worker modificó pruebas ajenas y repitió la suite. 3c0d180 limita la simulación a localizar bwrap en dos pruebas de argumentos.
- Segundo verify correcto. En review el auditor pidió cambios por selección obsoleta. El parser descartó un MAJOR por seis escenarios extra en `verified`. El resumen inconcluso ocultó el defecto. Separar causas en 3.5. Las dos están en el banco.

## Qué ya funciona
- [Contrato](modules/order-contract.md), [presupuesto](modules/call-budget.md), [freno](modules/review-breaker.md), [hallazgos](modules/audit-findings.md), [revisión incremental](modules/incremental-review.md), [telemetría](modules/delivery-telemetry.md) y [banco de casos](modules/factory-bench.md). Se puede lanzar una frase. [ODD](modules/pluggable-workflows-and-remote-models.md) tiene refutador opcional y roles propios.
- [Chat](modules/chat.md) con edición en copia y PR real probada en sandbox #12, Internet y tareas periódicas. Lanzar el motor directamente desde un hilo sigue pendiente. Mantener el servicio de chat separado del despliegue de Factory.
- La spec 45 necesitó rescate por tiempo y dependencias de verify. Distinguir intervención manual de entrega autónoma. No relanzar 3.2 (`task-b78432e682`, resuelta en `83d78d1`). La reparación del enlace histórico requiere aprobación específica.

## Conector de bots · Spec 63
- [Módulo](modules/bot-connector.md) auditado, en `master`. La revisión servida está en `/revision.txt`. Falta la prueba con Muse en un proyecto personal pequeño, siguiendo la [guía](../CONECTAR-MUSE.md). Después, decidir el nivel «Dirigir».

## Límites
- Aprobación expresa antes de publicar, fusionar o desplegar. En Factory y Harness la aprobación es por revisión. Los topes efectivos se comprueban en el servidor. No cambiar configuración ni activar automáticamente la política de impacto.
- La investigación comercial sigue aparte en `comercio-ia.private.md` local. El historial técnico vive en Git, las specs y los módulos enlazados desde el [índice](index.md).
