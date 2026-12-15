# Relevo de compass-factory

- 15 de diciembre de 2026 · **Specs 24–27 completadas, mergeadas en `master` y desplegadas en producción**:
  - **Spec 24** (`contexto-operativo-bajo-demanda`, `f9c6602`): resolución bajo demanda de fichas operativas y sondas saneadas.
  - **Spec 25** (`contrato-criterios-discovery-planificador`, `b6cb477`): contrato cerrado de 5 vehículos y veto `auto_merge` por `manual-only`.
  - **Spec 26** (`merge-automatico-aprobar-pr-pwa`, `bf630bd`, CI/CD `49486909479`): automerge al aprobar en PWA `kband`, Telegram, REST y CLI + sync del backlog.
  - **Spec 27** (`auditoria-tests-y-base-red`, `ded4056` / PR #5 de `task-d2625d329a`, CI/CD `49501457596`): contraste del diff de tests en Auditor limpio + *Base-Red* en `shadow` + `BaseRedReceipt.tsx` en `EvidenceTab`.
- **Spec 28** ([`task-3065536067`](../../odd/tasks/task-3065536067.md), última del Bloque 2) implementada en la rama de trabajo y en consolidación. Quedan por confirmar integración y despliegue.
  - [Recuperación de tareas FAILED](modules/task-retry.md) en CLI, API, Telegram y kband. Empezar con `factory retry <id> --diagnose`. Reintentar conserva el vínculo, el worktree y los consumos. Aparcar mantiene `FAILED`.
  - Antes de integrar, repetir la suite con sockets locales, FastAPI/httpx y Node. En consolidación pasaron 599 pruebas Python (9 de recuperación), 9 fallaron por permisos de socket y quedó pendiente la cobertura web.
- **Siguiente tarea independiente (`sincronizacion-contexto-discovery-backlog-consolidate`)**: alinear el contexto vivo entre `consolidate`, `DiscoveryService` (`factory.db` + `git log`) y el refresco idempotente en `BacklogService.import_from_markdown`.
- La aceptación `queue-dependencies` de la Spec 22 sigue en `shadow` solo para `compass-factory`; `task-e5c1b3b7a6` se conserva intacta como referencia de solo lectura.
- [Codex en el VPS](modules/worktree-and-agent-runners.md#codex-en-el-vps) (Specs 18–20) y [CI/CD en producción](../../deploy/README.md) operativos.
