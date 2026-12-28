# Relevo de kband · 27 de diciembre de 2026

## Siguiente cambio
- Base 51deb6c → seis objetivos 63d7b73 → pruebas OpenCode 3c0d180 → filtro bd08af0 ([spec 64](../../specs/64-filtro-proyecto/tasks.md)). Recuperada en `codex/64-recuperar-filtro`. La auditoría independiente del código dio APPROVED. Los objetivos del [plan](ejecucion-bloques-3-4.md) siguen abiertos.
- `task-a482b61388` quedó FAILED en review. No relanzar, editar ni limpiar el worktree de la VPS. Tras autorización e integración comprobada registrar la [resolución manual](modules/task-retry.md) con el SHA integrado y conservar el worktree. Contabilizar el rescate.
- Las specs 64 a 67 están unidas con la 63 en `claude/integracion-64-67`. Llevarla a `master` despliega sola y necesita aprobación expresa. Comprobar en Git si ya está allí.
- En esa unión, desde `claude/noche-3.4`: [spec 65](../../specs/65-auditoria-y-vacio/spec.md) ([auditoría con filas sobrantes](modules/audit-findings.md) y [pruebas ausentes](modules/verification-harness-and-evidence-loop.md)) y [spec 66](../../specs/66-fallo-anterior/spec.md) ([aviso de fallos anteriores](modules/task-retry.md)). 3.4, 3.5 y 4.2 siguen abiertos.
- Y desde `claude/67-stage-result`: [spec 67](../../specs/67-stage-result/spec.md), resultado de etapa con nombres. No cambia el comportamiento.
- Próximo incremento de **3.4** (`evidencia-ejecutada-por-criterio`): contrastar cero criterios extraídos con el encargo y presentar el hueco. Después, vincular cada criterio esencial con su aserción. En **4.2**, congelar los dos casos en el banco de regresiones.
- Borradores locales con contrato anterior. Revisar únicamente `git diff 2a0a2da..d10c253` para 3.4 (parcial) y `git diff 755658f..2a0a2da` para 3.5. Adaptar y auditar cada incremento. La 3.3b ya está integrada. La copia local está en `guides/respaldo-bloques-451a35e/borradores.bundle`.

## Evidencia para el primer incremento
- En `task-a482b61388` el registro provisional de explore indicaba `all_checks_passed=true` con cero comprobaciones, cero criterios y tres huecos. No demuestra una aprobación incorrecta. Usar como caso negativo en 3.4.
- Primer verify fallido por falta de bwrap confirmada en el paso 317. En 51deb6c reproducir con `PATH="$PWD/.venv/bin" .venv/bin/python -m pytest -q tests/test_chat_agents.py -k 'opencode_closes_its_own or the_other_home_of_opencode'`. El worker modificó pruebas ajenas y repitió la suite. 3c0d180 limita la simulación a localizar bwrap en dos pruebas de argumentos.
- Segundo verify correcto. En review el auditor pidió cambios por selección obsoleta. El parser descartó un MAJOR por seis escenarios extra en `verified`. El resumen inconcluso ocultó el defecto. Separar causas en 3.5 y reproducir ambas en 4.2.
- El 27 de diciembre la API del VPS mostró seis objetivos tras archivar siete fichas. Hasta que este Markdown esté en el clon remoto, un despliegue con el anterior puede reabrirlas. Contrastar las claves después de integrar.

## Qué ya funciona
- [Contrato](modules/order-contract.md), [presupuesto](modules/call-budget.md), [freno](modules/review-breaker.md), [hallazgos](modules/audit-findings.md), [revisión incremental](modules/incremental-review.md), [telemetría](modules/delivery-telemetry.md) y [banco de seis casos](modules/factory-bench.md). Se puede lanzar una frase. [ODD](modules/pluggable-workflows-and-remote-models.md) tiene refutador opcional y roles propios.
- [Chat](modules/chat.md) con edición en copia y PR real probada en sandbox #12, Internet y tareas periódicas. Lanzar el motor directamente desde un hilo sigue pendiente. Mantener el servicio de chat separado del despliegue de Factory.
- La spec 45 necesitó rescate por tiempo y dependencias de verify. Distinguir intervención manual de entrega autónoma. No relanzar 3.2 (`task-b78432e682`, resuelta en `83d78d1`). La reparación del enlace histórico requiere aprobación específica.

## Conector de bots · Spec 63
- [Módulo](modules/bot-connector.md) auditado, en `master`. La revisión servida está en `/revision.txt`. Falta la prueba con Muse en un proyecto personal pequeño, siguiendo la [guía](../CONECTAR-MUSE.md). Después, decidir el nivel «Dirigir».

## Límites
- Aprobación expresa antes de publicar, fusionar o desplegar. En Factory y Harness la aprobación es por revisión. Los topes efectivos se comprueban en el servidor. No cambiar configuración ni activar automáticamente la política de impacto.
- La investigación comercial sigue aparte en `comercio-ia.private.md` local. El historial técnico vive en Git, las specs y los módulos enlazados desde el [índice](index.md).
