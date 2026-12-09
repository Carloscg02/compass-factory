# Cerebro del Proyecto: `compass-factory`

> Mapa central de contexto del proyecto (Nivel 1). Consulta los documentos de Nivel 2 segun necesidad.

---

## 1. Identidad del Proyecto
- **Nombre**: `compass-factory`
- **Objetivo**: Software Factory remota autonoma, auditable y de bajo presupuesto alineada con compass-harness y centro de control personal
- **Stack Tecnologico**: `Python 3.12, SQLite (WAL), Git Worktrees, Docker ARM64, Telegram Bot, Antigravity CLI (agy) / OpenCode / DeepSeek`
- **Dominio**: Autonomous AI Software Factories, Multi-Agent Orchestration & Distributed Systems

---

## 2. Documentos Centrales (Nivel 2)
- **[`../PRODUCT_INTENT.md`](../PRODUCT_INTENT.md)** - Visión de producto (PID), límites de presupuesto (`10–20 €/mes`), seguridad y preguntas abiertas de diseño.
- **[`../RESEARCH_NOTES.md`](../RESEARCH_NOTES.md)** - Investigación técnica (RSC Factory, economía de tokens, `AgentRunner` y benchmarks reales en VPS ARM64).
- **[`../USER_FLOWS.md`](../USER_FLOWS.md)** - Guía operativa de todos los flujos de usuario en Telegram y CLI (`/new`, `/run`, Puerta Semántica ADR, checkpoints, Risk Gate y botones inline).
- **[`architecture.md`](architecture.md)** - Diseno de capas, reglas de codigo y comandos de verificacion.
- **[`handoff.md`](handoff.md)** - Estado del turno actual y siguiente paso inmediato (maximo 30 lineas).
- **[`decisions/index.md`](decisions/index.md)** - Sub-indice de decisiones tecnicas irreversibles (ADRs). Consultar solo ante decisiones arquitectonicas.
- **[`deferred.md`](deferred.md)** - Ideas pospuestas/diferidas (p. ej. *Holdout Scenarios*, `high_risk_checks`). Consultar **solo bajo demanda** cuando el usuario pida retomarlas.
- **`../PRIVATE_LOCAL.md`** *(opcional, solo local en `.gitignore`)* - Datos privados de infraestructura personal (acceso SSH/IP de la VPS, servicios coexistentes, nombres de repositorios personales) e índice de guías locales en `guides/`.

---

## 3. Modulos del Sistema (`modules/`)
Registro de fichas tecnicas de cada modulo implementado en el proyecto.
- **[`modules/config-and-task-store.md`](modules/config-and-task-store.md)** — CLI `factory` (*thin client*), pipeline enchufable de 2 niveles (`TaskStatus` + `PipelineStageConfig`), `CascadeConfigLoader` (`factory.yaml` + `docs/brain/architecture.md`) y cola transaccional `SqliteTaskStore` (WAL).
- **[`modules/worktree-and-agent-runners.md`](modules/worktree-and-agent-runners.md)** — Aislamiento `GitWorktreeManager` (`factory/<task-id>` + `worktree_setup_cmd` con rollback), `RunnerRegistry`, detección `COOLDOWN`/`429` y adaptadores `AgyCliRunner` / `OpenCodeCliRunner`.
- **[`modules/sdd-pipeline-orchestrator.md`](modules/sdd-pipeline-orchestrator.md)** — Orquestador `SddPipelineOrchestrator`, `RiskGate` determinista, `SubprocessChecker`, guardarraíl `read_only` con restauración de snapshot y CLI `factory run`/`resume`/`logs`.
- **[`modules/worker-daemon-and-governance.md`](modules/worker-daemon-and-governance.md)** — Daemon `FactoryWorker` (`concurrency=1`, multi-repo y parada elegante), recuperación `recover_stale_running_tasks`, checkpoints `require_approval`, gobernanza interactiva (`approve`, `feedback`, `cancel`) y puerto `NotifierPort` (`JsonlFileNotifier`).
- **[`modules/remote-delivery-and-telegram-bot.md`](modules/remote-delivery-and-telegram-bot.md)** — Entrega remota GitHub (`PrDeliveryPort` / `GhPrDelivery` sin `--force`, Draft PR en `HIGH_RISK`, `auto_merge_low_risk`), cliente stdlib `UrllibTelegramClient`, `TelegramNotifier` + `CompositeNotifier`, servicio bidireccional `TelegramBotService` (*fail-closed*) y CLI `factory telegram` / `factory worker --telegram-notify` / `factory run --pr`.
- **[`modules/prespec-discovery-session.md`](modules/prespec-discovery-session.md)** — Fase 0 de Discovery multi-turno Pre-Spec (`DiscoveryStorePort` en SQLite WAL con poda > 30 días, `DiscoveryService` `read_only=True` con fallback `discovery -> spec_writer`, inyección de `context_brief`/`pause_after_spec` en `SddPipelineOrchestrator` y comandos/botones `/new`, `/confirm`, `/discard` en Telegram).
- **[`modules/semantic-adr-decision-gate.md`](modules/semantic-adr-decision-gate.md)** — Puerta Semántica de Alto Umbral (*default-PROCEED*) en la etapa `spec` (`decision_gate.py` puro sin I/O, contexto ADR/arquitectura, `pending_decision_json` auto-limpiado en SQLite, `choose_decision_option`, botones de 1 toque `1️⃣`/`2️⃣`/`3️⃣` en `TelegramNotifier`/`TelegramBotService` y `factory decide`).
- **[`modules/docker-agent-runner.md`](modules/docker-agent-runner.md)** — Aislamiento fuerte por turno en contenedores efímeros (`DockerAgentRunner` decorator sobre `CliAgentRunnerProtocol`), límites `--memory`/`--cpus`/`--pids-limit`, montaje `:ro` real, resolución `git worktree` (`resolve_git_common_dir`), denylist de secretos/`docker.sock` y `docker/Dockerfile.runner` multi-arch.
- **[`modules/git-sync-dependencies-and-hygiene.md`](modules/git-sync-dependencies-and-hygiene.md)** — Sincronización remota `git fetch` + base automática en `origin/<default_branch>`, `git merge --no-edit` pre-push sin `--force` con resolución acotada de conflictos y re-checks, dependencias `depends_on_task_id` con cascada transitiva y poda segura (`WorktreeHygieneService` / `factory prune`).
- **[`modules/pluggable-workflows-and-remote-models.md`](modules/pluggable-workflows-and-remote-models.md)** — Perfiles declarativos de workflow (`workflows/sdd.yaml`, `odd.yaml` con ODD + RDD proporcional al riesgo y lentes 4R, `compass-odd.yaml` con alineación completa de cerebro y `compass check`, `odd-no-rdd.yaml` y perfiles custom vía `WorkflowLoaderPort`), orquestador desacoplado de etapas fijas, precedencia `runtime_settings` + presets, métricas comparables (`get_workflow_metrics`) y control remoto (`/workflows`, `/metrics`, `/models`, `/preset`, `/run`).
- **[`modules/verification-harness-and-evidence-loop.md`](modules/verification-harness-and-evidence-loop.md)** — Activación de `e2e_cmd` (Playwright) en los 4 workflows nativos, guardarraíl Anti-Gaming determinista (`core/verification.py` + `inspect_diff_details` escalando a `HIGH_RISK` y 4R sin bloqueos rígidos), grounding *Skeptic* en el Auditor (0 llamadas LLM extra) y recibo `VerificationEvidence` + *Exception Reports* en SQLite, `events.jsonl`, PRs de GitHub, Telegram y CLI (`factory status --json`).
- **[`modules/extra-runners-and-issue-triggers.md`](modules/extra-runners-and-issue-triggers.md)** — Adaptadores headless `ClaudeCliRunner` (`claude -p --output-format json`) y `CodexCliRunner` (`codex exec --json`) integrados en `RunnerRegistry`, `DockerAgentRunner`, `CascadeConfigLoader`, `factory models` y Telegram `/models`; más triggers idempotentes desde GitHub Issues (`IssueTrackerPort`, `GhIssueTracker`, `IssueTriggerService`, migración/deduplicación SQLite, `factory issues sync` y `factory worker --poll-issues`).
- **[`modules/multimedia-evidence-and-artifact-store.md`](modules/multimedia-evidence-and-artifact-store.md)** — Almacén persistente de artefactos (`ArtifactStorePort` / `LocalArtifactStore` anti-*path-traversal* con cuotas y retención de 7 días), inyección `COMPASS_ARTIFACTS_DIR` + recolección agnóstica de PNG/WebP/JPG/MP4/WebM en `PASS`/`FAIL`, `GitWorktreeManager.capture_unified_diff` (`diff.patch`), poda coordinada (`WorktreeHygieneService` + `auto_prune_on_complete`) y CLI `factory artifacts` / `factory status --json`.

---

## 4. Hoja de Ruta (`Fase 1`, `Fase 2` y `Fase 3`)
- [x] **Spec 01 (`01-config-and-task-store`)**: CLI `factory`, configuracion en cascada (`factory.yaml` + `docs/brain/architecture.md`), pipeline enchufable de 2 niveles y almacen SQLite WAL (`factory.db`) ([Spec](../../specs/01-config-and-task-store/spec.md)).
- [x] **Spec 02 (`02-worktree-and-agent-runners`)**: Gestor `git worktree` (`factory/<task-id>`) + puerto `AgentRunner` (`AgyCliRunner` y `OpenCodeCliRunner`) con `PAUSED_COOLDOWN` y timeouts ([Spec](../../specs/02-worktree-and-agent-runners/spec.md)).
- [x] **Spec 03 (`03-sdd-pipeline-orchestrator`)**: Orquestador SDD end-to-end (`factory run` / `factory resume`), `compass check` gate, Auditor Read-Only y `Risk Gate` determinista ([Spec](../../specs/03-sdd-pipeline-orchestrator/spec.md)).
- [x] **Spec 04 (`04-worker-daemon-and-governance`)**: Daemon `factory worker` (`concurrency=1`), recuperación de tareas huérfanas, checkpoints interactivos (`--pause-after-spec`), gobernanza con feedback (`factory approve`/`feedback`/`cancel`) y `NotifierPort` ([Spec](../../specs/04-worker-daemon-and-governance/spec.md)).
- [x] **Spec 05 (`05-remote-delivery-and-telegram-bot`)**: Entrega remota GitHub PR (`GhPrDelivery` con Draft PR en `HIGH_RISK` y `auto_merge_low_risk`), cliente Telegram stdlib (`UrllibTelegramClient`), alertas con botones inline (`factory worker --telegram-notify`) y bot bidireccional `factory telegram` con whitelist *fail-closed* ([Spec](../../specs/05-remote-delivery-and-telegram-bot/spec.md)).
- [x] **Spec 06 (`06-prespec-discovery-session`)**: Sesión conversacional Pre-Spec multi-turno en Telegram (`/new`, texto libre, botones `🚀 Lanzar` / `⏸️ Lanzar + pausa Spec` / `🗑️ Descartar`), `DiscoveryService` `read_only=True`, inyección de `context_brief` y poda automática de sesiones cerradas (> 30 días) ([Spec](../../specs/06-prespec-discovery-session/spec.md)).
- [x] **Spec 07 (`07-semantic-adr-decision-gate`)**: Puerta Semántica de Alto Umbral en etapa `spec` (`decision_gate.py`, *default-PROCEED*, consulta en lenguaje humano ante ADRs/arquitectura, botones de 1 toque en Telegram y `factory decide`) ([Spec](../../specs/07-semantic-adr-decision-gate/spec.md)).

### Fase 3 — Endurecimiento, Multi-Metodología y Validación Visual
- [x] **Spec 08 (`08-docker-agent-runner`)**: `DockerAgentRunner` (Decorator genérico sobre `CliAgentRunnerProtocol`), contenedores efímeros endurecidos (`--cap-drop=ALL`, `--memory`/`--cpus`/`--pids-limit`, `:ro` real), soporte `git worktree`, denylist de secretos/`docker.sock`, limpieza `docker rm -f` en timeout e imagen multi-arch `docker/Dockerfile.runner` ([Spec](../../specs/08-docker-agent-runner/spec.md)).
- [x] **Spec 09 (`09-git-sync-dependencies-and-hygiene`)**: Sincronización `git fetch origin` + base automática en `origin/<default_branch>`, `git merge origin/main` seguro previo al push (cero `--force`, con resolución acotada si hay conflicto), dependencias `depends_on_task_id` y limpieza de worktrees (`factory prune`) ([Spec](../../specs/09-git-sync-dependencies-and-hygiene/spec.md)).
- [x] **Spec 10 (`10-pluggable-workflows-and-remote-models`)**: Perfiles de metodología declarativos (`workflows/` desacoplando el orquestador de `spec`/`build` fijos: `sdd`, `odd` + RDD proporcional 4R de Gentle AI, `compass-odd` con consolidación de cerebro y `odd-no-rdd` con métricas comparables en `factory.db`), más selección remota de modelos/presets desde Telegram (`/models`, `/preset`, overrides por tarea) ([Spec](../../specs/10-pluggable-workflows-and-remote-models/spec.md)).
- [x] **Spec 11 (`11-verification-harness-and-evidence-loop`)**: *Verification Harness* ligero y recibo de evidencia (`e2e_cmd`/Playwright conectado en los 4 workflows, guardarraíl Anti-Gaming determinista escalando a `HIGH_RISK`/4R sin bloqueos rígidos, grounding *Skeptic* en Auditor, y `VerificationEvidence` + *Exception Reports* en SQLite, `events.jsonl`, PRs, Telegram y CLI `status --json`, dejando `artifacts` listo para capturas/vídeos en Fase 4 PWA) ([Spec](../../specs/11-verification-harness-and-evidence-loop/spec.md)).
- [x] **Spec 12 (`12-extra-runners-and-issue-triggers`)**: Adaptadores adicionales de runner (`ClaudeCliRunner`, `CodexCliRunner`) con soporte completo en `RunnerRegistry`/`DockerAgentRunner`/`factory models`/Telegram `/models`, y triggers idempotentes desde GitHub Issues (`IssueTrackerPort`/`GhIssueTracker`, `IssueTriggerService`, deduplicación SQLite, `factory issues sync` y `factory worker --poll-issues`) ([Spec](../../specs/12-extra-runners-and-issue-triggers/spec.md)).

### Fase 4 — Compass Control Center (PWA) y Validación Visual Multimedia
- [x] **Spec 13 (`13-multimedia-evidence-and-artifact-store`)**: Almacén persistente de artefactos (`ArtifactStorePort` en `<state_dir>/artifacts/<task_id>/`, retención 7 días + `auto_prune_on_complete`), recolección agnóstica de PNG/WebP/JPG/MP4/WebM tras `e2e_cmd` (`COMPASS_ARTIFACTS_DIR` + rutas estándar de Playwright/`e2e.com`), población real de `VerificationEvidence.artifacts`, snapshot acotado del *unified diff* (`diff.patch`), poda coordinada en `WorktreeHygieneService` y CLI `factory artifacts` / `status --json` ([Spec](../../specs/13-multimedia-evidence-and-artifact-store/spec.md)).
- [ ] **Spec 14 (`14-control-center-api-and-streaming`)**: Adaptador Web API + SSE (`factory serve`, extra opcional `.[web]` con FastAPI/Uvicorn en `127.0.0.1:8787`), auth *fail-closed* (`COMPASS_WEB_TOKEN` / cookie `HttpOnly`), eventos de etapa + streaming incremental opcional del runner, servicio de artefactos con HTTP `Range` (`206`), visor de diffs, `DiscoveryService` multi-hilo, tarjetas de aprobación/ADR y métricas/modelos.
- [ ] **Spec 15 (`15-control-center-pwa-ui`)**: UI Design Gate (`docs/brain/design.md` + `e2e_cmd` Playwright) y PWA instalable en `web/` (React + Vite + TypeScript + Tailwind v4 compilado a estáticos servidos por `factory serve`): chat Discovery/Feedback, tarjetas limpias de progreso en vivo, tarjetas ADR/aprobación, visor de diffs coloreados, galería PNG/MP4 y selector de repo/workflow/modelo.

*(Bloque posterior — Fase 4B / Fase 5: empaquetado open-source + web pública/branding en VPS o Cloudflare Pages + concurrencia `> 1` escalando OCI hasta 4 OCPUs / 24 GB gratis + `Factory Brain` / App de Vida en Vault privado).*

---

## 5. Guías de Aprendizaje Locales (`guides/` — excluidas de GitHub)
Las guías educativas extensas generadas bajo demanda residen en el directorio local `guides/` (excluido en `.gitignore` para no mezclar material de estudio personal ni notas operativas de despliegue con el repositorio público) y quedan indexadas en `docs/PRIVATE_LOCAL.md` cuando el entorno local está presente.
