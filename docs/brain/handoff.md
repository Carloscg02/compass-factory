# Relevo de kband · 1 de enero de 2027

[Rumbo y prioridades](ejecucion-bloques-3-4.md#preparación-y-aprendizaje-sin-nuevas-fases) · [Principios](ejecucion-bloques-3-4.md#cinco-pasos-antes-de-añadir-nada) · [Backlog](backlog.md) · [Historial](historial-hasta-80.md)

## Para retomarla

- La VPS activó `aef83ed` a las 13:50 UTC. Incluye `fa0d2ee` y la corrección de formato de la [88](../../specs/88-cerrar-fallos-corregidos/spec.md). Web y worker activos.
- **Comprobación previa de agentes entregada** en `task-45169902be`, integrada con la base actual de master. Antes de crear la copia de trabajo, Factory comprueba que arrancan los agentes de las etapas pendientes, sin gastar llamadas al modelo ([ficha](modules/worktree-and-agent-runners.md#comprobación-previa-de-agentes)). Gemini cerró dos fallos y aprobó (359). No repetir la revisión.
- Las seis comprobaciones de Verify pasan sobre esta revisión: pytest, `ruff`, pruebas web, tipos y lint, E2E y `compass check`.
- Límites: las pruebas usan ejecutables simulados y falta probarla en la VPS con los agentes reales y con Docker. No comprueba el refutador opcional si usa otro agente. Que el ejecutable arranque no garantiza acceso al modelo.

## Operación y cola

- Carlos aprueba cada fusión y despliegue de Factory y Harness. Subir a master despliega. No reiniciar servicios ni publicar con tareas activas o en cola. No relanzar ni cambiar configuración sin permiso.
- Después Carlos lanza `bl-843bac7388` (límite único de llamadas). Comparte archivos con esta tarea. Siguen en la PWA `bl-b1fde58679` (2 CPU), `bl-a029e2aadd` (entornos), `bl-6d99584dff` (informe) y `bl-cfa798006f` (Carlos decide si archivar).
- VPS con imagen `compass-factory-verify:latest`, constructor OpenCode con DeepSeek y revisor Gemini con Antigravity. Claude sin preparar por decisión de Carlos. Topes de 10 llamadas por tarea y 300 al mes. Ruff temprano solo en Factory.
- [Renovar la credencial de GitHub](../../deploy/README.md) antes del 30 de enero de 2027. Conservar copias de configuración y la imagen `9b7b3a2fc2f5` hasta autorización.
- Conservar árboles y registros de `task-ed2d6e15dd` y `task-a482b61388` sin relanzar ni registrar resolución. Sin autorizar el aviso de truncado de la nota de reintento, C y D.
