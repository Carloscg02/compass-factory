# Cerebro de compass-factory · kband

kband permite encargar software, comprobar qué ha construido la fábrica y decidir qué se publica. La meta es reducir intervenciones y coste por entrega útil sin perder calidad. Factory coordina el trabajo. Harness aporta convenciones y herramientas reutilizables para cada repositorio.

**Empieza aquí** · [Estado operativo y próximo ensayo](handoff.md) · [Pirámide de Lauren Tan y dirección conjunta de Harness y Factory](ejecucion-bloques-3-4.md#preparación-y-aprendizaje-sin-nuevas-fases)

## Por dónde entrar

- **La suite pasó y falta un criterio** → [Cómo llega el plan a Verify y qué acredita cada prueba](modules/criteria-contract.md#del-plan-a-verify).

- **Mientras el agente edita** → [Qué comprueba Ruff, qué recibe el constructor y la regla hexagonal TID251](modules/early-feedback.md).

- **Cómo se protegen controles y tests** → [Lista positiva *fail-closed*, 3 módulos puros y límites](modules/verification-harness-and-evidence-loop.md#6-protección-de-controles-y-precisión-anti-gaming-spec-95).

- **Antes de delegar en otro proyecto** → [Comprobar el plan y sus avisos](modules/project-preparation.md).

- **Cómo se coordinan Harness y Factory (reglas, evidencia visual y CLI en VPS)** → [Los tres planos de sincronización](modules/harness-factory-coordination.md).

- **Operar kband desde T3 Code o un bot MCP** → [Niveles por clave (`read`/`propose`/`launch`/`direct`), HITL fuera de banda y `/mcp`](modules/bot-connector.md).

- **Si una tarea no llega a arrancar** → [Comprobación previa de agentes](modules/worktree-and-agent-runners.md#comprobación-previa-de-agentes).

- **Antes de probar Factory con la propia fábrica** → [Comprobación de la imagen y recuperación](modules/isolated-docker-verify.md#comprobación-previa-de-factory) · [Qué ocurrió en el Hilo](../../specs/80-estabilizar/incident.md).

- **Quiero entender el producto** → [Recorrido desde el encargo hasta la entrega](ejecucion-bloques-3-4.md) y [visión](../PRODUCT_INTENT.md).
- **Voy a retomar el trabajo** → [Relevo actual](handoff.md) y [backlog canónico](backlog.md). Solo el backlog define el trabajo comprometido. Las [ideas diferidas](deferred.md) quedan fuera.
- **Voy a cambiar código** → [Arquitectura y comandos](architecture.md), [decisiones](decisions/index.md) y [diseño de interfaz](design.md). Consultar solo el módulo afectado.
- **Voy a operar un servicio** → [Despliegue actual](../../deploy/README.md), [contexto operativo](modules/operational-context.md) y [cómo interpretar evaluaciones](../EVALS-Y-ENTREGA.md).

## Módulos por recorrido

| Necesito entender… | Documentación |
|---|---|
| Qué se puede pedir desde el móvil | [PWA](modules/control-center-pwa-ui.md), [API y eventos](modules/control-center-api-and-streaming.md), [chat](modules/chat.md) |
| Cómo nace un encargo | [Backlog](modules/backlog-management.md), [Discovery](modules/prespec-discovery-session.md), [contrato](modules/order-contract.md), [criterios](modules/criteria-contract.md) |
| Cómo se ejecuta | [Configuración y SQLite](modules/config-and-task-store.md), [worker](modules/worker-daemon-and-governance.md), [flujo](modules/sdd-pipeline-orchestrator.md), [SDD y ODD](modules/pluggable-workflows-and-remote-models.md) |
| Qué ejecuta cada agente | [Copias y agentes](modules/worktree-and-agent-runners.md), [Docker](modules/docker-agent-runner.md), [otros agentes e incidencias](modules/extra-runners-and-issue-triggers.md), [conector MCP (bots y operador)](modules/bot-connector.md) y [guía de Muse](../CONECTAR-MUSE.md) |
| Cuándo se detiene | [Presupuesto](modules/call-budget.md), [decisiones](modules/semantic-adr-decision-gate.md), [reintentos](modules/task-retry.md), [freno de revisión](modules/review-breaker.md) |
| Qué se ha demostrado | [Verificación](modules/verification-harness-and-evidence-loop.md), [aislamiento](modules/isolated-docker-verify.md), [aceptación](modules/deterministic-acceptance.md), [artefactos](modules/multimedia-evidence-and-artifact-store.md) |
| Qué se revisa y publica | [Hallazgos](modules/audit-findings.md), [revisión incremental](modules/incremental-review.md), [Git](modules/git-sync-dependencies-and-hygiene.md), [entrega y Telegram](modules/remote-delivery-and-telegram-bot.md) |
| Cómo se mide y mejora | [Telemetría](modules/delivery-telemetry.md), [banco de regresiones](modules/factory-bench.md) |

## Memoria y alcance

Actualizar el módulo cuando cambie el comportamiento observable. Las specs y Git conservan el historial. El relevo solo recoge lo necesario para continuar. Registrar decisiones duraderas en ADR. Evitar duplicar la planificación en guías locales.

Solo en local, bajo demanda, están las notas de operación en `../PRIVATE_LOCAL.md`, la investigación en `comercio-ia.private.md` y `mercado.private.md`, la financiación en `oss-funding.private.md` y las guías en `guides/`. No publicar datos privados.
