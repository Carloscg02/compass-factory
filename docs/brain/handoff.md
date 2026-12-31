# Relevo de kband · 31 de diciembre de 2026

[Rumbo y prioridades](ejecucion-bloques-3-4.md#preparación-y-aprendizaje-sin-nuevas-fases) · [Backlog](backlog.md) · [Historial hasta la 80](historial-hasta-80.md)

## Antes de lanzar otra tarea

1. **La 84 está integrada y activa** solo para compass-factory desde el 31 de diciembre. Para apagarla, retirar `early_feedback` de la configuración global.
2. **Discovery con Antigravity** cancelaba todos sus turnos de lectura desde el 22 de diciembre, y Factory lo mostraba como falta de contrato. [Qué se cambió](modules/worktree-and-agent-runners.md). Al actualizar agy, repetir un turno de lectura.
3. **Lanzar el encargo desde Discovery.** Lo lanza Carlos con ODD y constructor OpenCode con DeepSeek: comprobar antes de empezar que los agentes están disponibles. Comparar en el Hilo los avisos con lo que después encuentra Verify. C y D siguen pendientes.

## Última comprobación

- Factory en master y VPS en d753dc3, con la 84, antes de este arreglo. GitHub vuelve a responder y `kband-delivery.timer` está activo. La credencial caduca el 30 de enero de 2027. [Cómo renovarla](../../deploy/README.md).
- Claude no está preparado como constructor en la VPS por decisión de Carlos.
- Harness 11 en main en a031a41. Código activo en el host, runner y verify. Imágenes anteriores etiquetadas before-a031a41. [Preparación](modules/project-preparation.md) detectó que la documentación dice `pytest` y `ruff check`, pero Factory aplica `PYTHONPATH=src pytest -q` y `ruff check src tests`. Revisar la intención antes de igualarlos.

## Límites

Carlos aprueba cada revisión de Factory y Harness antes de fusionar o desplegar. Mantener topes y configuración. Conservar los árboles y registros de task-ed2d6e15dd y task-a482b61388. Se recuperaron manualmente. No relanzar ni registrar su resolución sin autorización.
