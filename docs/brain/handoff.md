# Relevo de kband · 1 de enero de 2027

[Rumbo y prioridades](ejecucion-bloques-3-4.md#preparación-y-aprendizaje-sin-nuevas-fases) · [Principios](ejecucion-bloques-3-4.md#cinco-pasos-antes-de-añadir-nada) · [Backlog](backlog.md) · [Historial](historial-hasta-80.md)

## Para retomarla

- La VPS activó `aef83ed` a las 13:50 UTC. Incluye `fa0d2ee` y la corrección de formato de la [88](../../specs/88-cerrar-fallos-corregidos/spec.md). Web y worker activos.
- `task-45169902be` comprueba si los agentes pueden arrancar. El proceso local relanzó solo review (358). Gemini cerró dos fallos y aprobó (359). Consolidación correcta (360). No repetir la revisión.
- La entrega se bloqueó al combinar el relevo con master (50 líneas, máximo 30). Esta rama integra la base actual con un relevo breve. La [comprobación de agentes](modules/worktree-and-agent-runners.md#comprobación-previa-de-agentes) conserva el código revisado.
- Confirmar en la PWA que Carlos aprobó y fusionó la tarea, y en la VPS que la revisión publicada está activa, antes de lanzar la siguiente.
- La prueba de CLI fuera del alcance solo simula `--version`. Falta comprobar el refutador opcional si usa otro agente y probar Docker con agentes reales. La comprobación de arranque no garantiza acceso al modelo.

## Operación y cola

- Carlos aprueba cada fusión y despliegue de Factory y Harness. Subir a master despliega. No reiniciar servicios ni publicar con tareas activas o en cola. No relanzar ni cambiar configuración sin permiso.
- Después Carlos lanza `bl-843bac7388` (límite único de llamadas). Comparte archivos con esta tarea. Siguen en la PWA `bl-b1fde58679` (2 CPU), `bl-a029e2aadd` (entornos), `bl-6d99584dff` (informe) y `bl-cfa798006f` (Carlos decide si archivar).
- VPS con imagen `compass-factory-verify:latest`, constructor OpenCode con DeepSeek y revisor Gemini con Antigravity. Claude sin preparar por decisión de Carlos. Topes de 10 llamadas por tarea y 300 al mes. Ruff temprano solo en Factory.
- [Renovar la credencial de GitHub](../../deploy/README.md) antes del 30 de enero de 2027. Conservar copias de configuración y la imagen `9b7b3a2fc2f5` hasta autorización.
- Conservar árboles y registros de `task-ed2d6e15dd` y `task-a482b61388` sin relanzar ni registrar resolución. Sin autorizar el aviso de truncado de la nota de reintento, C y D.
