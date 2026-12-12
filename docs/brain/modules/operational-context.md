# Contexto operativo bajo demanda · propuesta

Estado pendiente. Ver las claves `contexto-operativo-bajo-demanda` y `retry-tareas-failed-desde-etapa` del [backlog](../backlog.md). El [contrato propuesto en Harness](https://github.com/Carloscg02/compass-harness/blob/main/docs/brain/operational-context.md) describe la memoria compartida. Factory resuelve los hechos para cada ejecución.

## Caso de referencia del 12 de diciembre de 2026

La tarea SDD `task-e5c1b3b7a6` de CI/CD partió de `28771a0`. La spec 21 adoptó la dirección de loopback de la guía genérica. Durante el diagnóstico esa dirección rechazó la conexión. La ruta de salud del servicio configurado en la interfaz del puente respondió HTTP 200. Es una observación histórica. Consultar la instalación vigente antes de reutilizarla.

La ejecución terminó por agotar los reintentos de `code_audit`, no por ejecutar el despliegue. Los tres ciclos de build y check pasaron y hubo tres dictámenes REQUEST_CHANGES. El fallo de contexto se identificó después. No se creó PR. En la inspección había siete archivos nuevos sin seguimiento en el worktree. Se recuperaron por copia y se adaptaron para el [CI/CD en producción](../../../deploy/README.md). El cierre del elemento de backlog es independiente del estado histórico de la tarea. No usar la tarea de producción como fixture destructivo.

## Puntos de integración para la futura spec

- [Orquestador](../../../src/compass_factory/core/orchestrator.py) · `_load_worktree_decision_context` consulta ADR y arquitectura. Añadir resolución selectiva sin depender de que el agente encuentre archivos ignorados por Git. En ODD conservar el traspaso de explore a implement.
- [Discovery](../../../src/compass_factory/core/discovery.py) · registrar qué hechos se usaron al acordar el alcance. Revisar la vigencia antes de ejecutar. Si se reanuda una tarea, señalar qué cambió desde su planificación.
- [Backlog](backlog-management.md) · mostrar el fallo vinculado y recuperar el mismo trabajo. Revisar los contadores de intentos del orquestador y la retención de worktrees y artefactos. Preservar la independencia de cada auditor.
- Separar la documentación pública de los valores concretos de cada instalación. El proyecto declara necesidades y la instalación autoriza fuentes. La tarea no puede ampliar por sí sola el acceso del worker.
