# Relevo de kband · 27 de diciembre de 2026

## Siguiente cambio
- Base inspeccionada `51deb6c`. [Plan de seis objetivos](ejecucion-bloques-3-4.md) y [backlog canónico](backlog.md). Esta reorganización es documental. Los objetivos abiertos siguen sin implementar.
- Empezar por **3.4** (`evidencia-ejecutada-por-criterio`). Aislar el significado de una comprobación vacía antes de ampliar informes. Ver [diagnóstico y límites](architecture.md#primer-cambio-en-34). Reproducir con datos saneados de ODD y verificar también SDD. No hace falta una reescritura previa.
- Al retomar, consultar el estado de `task-a482b61388` (filtro del chat, ODD) y de Muse en su rama. No repetir la tarea ni asumir que el fallo de verify procede del cambio. Comparar la base, el candidato y el entorno. Proteger los cambios concurrentes al integrar el cerebro.
- Borradores locales con contrato anterior. Revisar únicamente `git diff 2a0a2da..d10c253` para 3.4 (parcial) y `git diff 755658f..2a0a2da` para 3.5. Adaptar y auditar cada incremento. La 3.3b ya está integrada. La copia local está en `guides/respaldo-bloques-451a35e/borradores.bundle`.

## Evidencia para el primer incremento
- En `task-a482b61388` el registro provisional de explore indicaba `all_checks_passed=true` con cero comprobaciones, cero criterios y tres huecos. No demuestra una aprobación incorrecta. Usar como caso negativo en 3.4.
- El primer verify registró dos fallos de OpenCode. En la base sin el filtro, `.venv/bin/python -m pytest -q tests/test_chat_agents.py -k 'opencode_closes_its_own or the_other_home_of_opencode'` pasa con bwrap. Anteponer `PATH="$PWD/.venv/bin"` reproduce ambos fallos por falta de bwrap. Confirmar el motivo en el contenedor antes de atribuirlo. Usar como caso de 3.5 y 4.2 sin rebajar el aislamiento del chat.
- El 27 de diciembre la API del VPS mostró seis objetivos tras archivar siete fichas. Hasta que este Markdown esté en el clon remoto, un despliegue con el anterior puede reabrirlas. Contrastar las claves después de integrar.

## Qué ya funciona
- [Contrato](modules/order-contract.md), [presupuesto](modules/call-budget.md), [freno](modules/review-breaker.md), [hallazgos](modules/audit-findings.md), [revisión incremental](modules/incremental-review.md), [telemetría](modules/delivery-telemetry.md) y [banco de seis casos](modules/factory-bench.md). Se puede lanzar una frase. [ODD](modules/pluggable-workflows-and-remote-models.md) tiene refutador opcional y roles propios.
- [Chat](modules/chat.md) con edición en copia y PR real probada en sandbox #12, Internet y tareas periódicas. Lanzar el motor directamente desde un hilo sigue pendiente. Mantener el servicio de chat separado del despliegue de Factory.
- La spec 45 necesitó rescate por tiempo y dependencias de verify. Distinguir intervención manual de entrega autónoma. No relanzar 3.2 (`task-b78432e682`, resuelta en `83d78d1`). La reparación del enlace histórico requiere aprobación específica.

## Límites
- Aprobación expresa antes de publicar, fusionar o desplegar. En Factory y Harness la aprobación es por revisión. Los topes efectivos se comprueban en el servidor. No cambiar configuración ni activar automáticamente la política de impacto.
- La investigación comercial sigue aparte en `comercio-ia.private.md` local. El historial técnico vive en Git, las specs y los módulos enlazados desde el [índice](index.md).
