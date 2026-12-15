# Relevo de compass-factory

- 15 de diciembre de 2026 · **Spec 27 implementada en ODD** · [task-d2625d329a](../../odd/tasks/task-d2625d329a.md) · [Auditoría de tests y Base-Red](modules/verification-harness-and-evidence-loop.md#4-auditoría-de-tests-y-base-red).
- El Auditor limpio contrasta el diff acotado de tests con los criterios sin llamadas LLM adicionales. Base-Red opera en `shadow` y muestra su recibo opcional por separado en Evidencias de `kband`.
- Verificación local parcial · 28 pruebas de Base-Red, criterios y verificación superadas. Ruff y `compass check` correctos. Pendiente validar la suite completa en un entorno con dependencias web, Node.js y sockets locales.
- **Siguiente paso** · Confirmar la verificación completa y el merge de la PR de la Spec 27 antes de iniciar la Spec 28 desde el backlog de `kband`.
- **Spec 28** (`retry-tareas-failed-desde-etapa`) · Usar `depends_on_task_id=task-d2625d329a`. El reintento atómico `FAILED → QUEUED` debe conservar el worktree, los archivos sin seguimiento y los consumos en CLI, API, PWA y Telegram.
- Specs 24–26 completadas. La Spec 26 ya permite aprobar y fusionar la PR final desde PWA, Telegram o CLI y sincronizar el backlog a `DONE`.
- La aceptación `queue-dependencies` de la Spec 22 sigue en `shadow` solo para `compass-factory`. Conservar `task-e5c1b3b7a6` como referencia de solo lectura.
- [Codex en el VPS](modules/worktree-and-agent-runners.md#codex-en-el-vps) y [CI/CD en producción](../../deploy/README.md) operativos.
