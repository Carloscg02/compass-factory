# Spec 32 — Autorización Humana Explícita para Fusionar Automejoras y Superficies de Gobernanza

> **Clave de backlog**: `aprobacion-humana-automejoras` (Bloque 3 · Entrega 3.2)
> **Prerrequisitos verificados en base integrada**: Spec 31 (`specs/31-cuota-fail-fast-y-recuperacion-cancelled/spec.md`, `core/quota.py`, `BudgetConfig.max_cooldown_retries`, recuperación `CANCELLED`). Independiente de 3.1.
> **Principios**: *Fail-closed*, arquitectura hexagonal (`core/` puro sin I/O), `Zero Personal Hardcoding`, 0 llamadas LLM adicionales, 100 % retrocompatibilidad con `factory.db` y cero operaciones sobre producción en pruebas.

---

## 1. Contexto y Objetivo

Antes de habilitar trabajo autónomo sobre `compass-factory` o `compass-harness`, la fábrica debe garantizar que **ningún agente, valor heredado de auto-merge ni cambio del propio candidato pueda autorizar la fusión** de una automejora ni de una superficie de gobernanza en repositorios consumidores.

La fábrica puede diagnosticar, implementar, verificar y abrir o actualizar una PR para revisión, pero toda fusión sobre un objetivo protegido (o de identidad incierta) requiere **autorización humana explícita ligada a la PR y revisión (`HEAD` SHA) concretas**, aplicada de forma uniforme en ejecución normal, reintento de entrega, reanudación, CLI, REST API, `kband` y Telegram, con defensa en profundidad en `GhPrDelivery` y aislamiento de credenciales en los procesos que ejecutan al candidato.

---

## 2. Arquitectura y Seams Propuestos

1. **Política de Gobernanza Pura (`core/merge_governance.py`, sin I/O) y Modelos (`core/models.py`)**:
   - `GovernanceConfig` (global-only en `FactoryConfig`):
     - `protected_repos: tuple[str, ...] = ()`: rutas locales o URLs/slugs canónicos (`host/owner/repo`) de repositorios de fábrica y arnés configurados en el archivo global de confianza.
     - `protected_surfaces: tuple[str, ...] = DEFAULT_PROTECTED_GOVERNANCE_SURFACES`: piso mínimo inamovible de superficies de gobernanza en consumidores: políticas (`AGENTS.md`, `CLAUDE.md`, `factory.yaml`, `.compass/`, `.agents/`, `docs/brain/architecture.md`, `docs/brain/decisions/`, `docs/brain/operations/`), verificadores (`evals/`, `pytest.ini`, `pyproject.toml`, `ruff.toml`, `.ruff.toml`, `tox.ini`, `playwright.config.ts`, `playwright.config.js`, `vitest.config.ts`, `eslint.config.js`, `eslint.config.mjs`), workflows/CI/despliegue (`.github/`, `.gitlab-ci.yml`, `workflows/`, `deploy/`, `scripts/release.py`) y hooks/permisos (`.githooks/`, `.husky/`, `.pre-commit-config.yaml`, `CODEOWNERS`, `SECURITY.md`).
     - `require_verified_repo_identity: bool = True`.
   - `RepoIdentity`, `MergeAuthorization`, `MergeGovernanceEvaluation`, `MergeGovernanceReceipt` (persistido de forma retrocompatible en `VerificationEvidence.merge_governance`) y `MergeAuthorizationError`.
   - `normalize_repo_remote(raw)` normaliza URLs HTTPS/SSH/PR a `host/owner/repo` en minúsculas.
   - Detección de repositorios de fábrica/arnés por: (a) coincidencia canónica con `governance.protected_repos` vía `git_common_dir` (alias, symlinks, worktrees) o `normalized_remote` (clones paralelos del mismo repo), y (b) marcadores estructurales de paquete (`compass-factory` / `compass-harness` o `git_common_dir` del propio runtime), sin ningún hardcoding personal.
   - Detección *fail-closed* de identidad incierta: `repo_path` inválido, `git_common_dir` ausente, desajuste `worktree_common_dir != git_common_dir`, `remote_url` no normalizable/ambigua, contradicción entre `pr_url` y `normalized_remote`, falta de `normalized_remote` cuando existen entradas remotas en `protected_repos` o cuando se solicita fusión remota sin identidad verificada, o `head_sha` ausente / worktree sucio.

2. **Frontera de Configuración de Confianza (`adapters/config_loader.py`)**:
   - La sección `governance` se acepta únicamente en la capa global (`global_layer=True`); cualquier intento de definirla en `<repo>/factory.yaml` lanza `ConfigLoadError`.
   - Un cambio del candidato en `<repo>/factory.yaml` (p. ej. `risk_policy.auto_merge_low_risk: true`, `risk_policy.protected_paths: []` o `delivery.merge_on_human_approval: true`) ni los valores heredados en configuración previa pueden levantar el veto sobre objetivos protegidos o de identidad incierta.

3. **Inspección de Identidad en Git (`ports/worktree_manager.py`, `adapters/git_worktree.py`)**:
   - Nuevo método `inspect_repo_identity(repo_path, worktree_path=None, remote="origin", existing_pr_url=None) -> RepoIdentity` que resuelve `git_common_dir`, `worktree_common_dir`, URL remota, `HEAD` SHA, suciedad del worktree y marcadores estructurales de forma determinista y sin mutar Git.

4. **Cumplimiento Uniforme en Orquestador (`core/orchestrator.py`, `core/risk_gate.py`, `core/verification.py`)**:
   - `_run_gate_stage`, `_finalize_completed`, reintento solo de entrega (`delivery_only`), reanudaciones (`run_task` / `run_next_from_queue` / `FactoryWorker`) y `approve_task` evalúan la misma política `evaluate_merge_governance`.
   - Cualquier objetivo protegido (incluida una automejora de 1 línea o una PR mixta con 1 fichero de gobernanza) o de identidad incierta:
     - Nunca habilita `auto_merge`, fuerza pausa en `AWAITING_APPROVAL` tras abrir/actualizar la PR con `auto_merge=False`, y persiste `MergeGovernanceReceipt` (`classification`, `target_repo_identity`, `candidate_head_sha`, `candidate_digest`, `pr_url`, `triggered_reasons`).
     - Confirmar Discovery, aprobar una etapa intermedia (`spec`/`explore`/`budget_breaker`/`decide`), elegir «Solo aprobar» (`merge=False`) o emitir `approve` sin `merge=True` (incluso con `delivery.merge_on_human_approval=True`) nunca otorga permiso de fusión.
     - Fusionar exige `merge=True`, identidad de operador humano válida (`approved_by` no vacía y no agente), identidad del repo verificada, worktree limpio y coincidencia exacta de `head_sha` y `pr_url` (tanto antes como después de `_sync_before_push`).
     - Si cambia el candidato (`HEAD` SHA o `candidate_digest` o `headRefOid` remoto o tras `feedback`/`retry`/`git_sync`), toda autorización anterior se invalida explícitamente y se registra la invalidación, exigiendo nueva aprobación del operador.
   - Registro auditable en `step_runs`, `VerificationEvidence.merge_governance`, `events.jsonl` y `ApprovalSummary` (`explain_risk_rule` para códigos `governance:*`).

5. **Defensa en Profundidad en `GhPrDelivery` (`ports/pr_delivery.py`, `adapters/gh_pr_delivery.py`)**:
   - Extensión retrocompatible de `deliver_pr(..., merge_authorization=None, require_explicit_merge_authorization=False)`.
   - Con `require_explicit_merge_authorization=True`:
     - Rechaza `auto_merge=True` (*fail-closed* con `PrDeliveryError`) si falta `merge_authorization`, falta `approved_by`/`head_sha`/`pr_url` o el actor es un agente.
     - Comprueba `headRefOid` actual de la PR mediante `gh pr view --json url,isDraft,state,headRefOid`; si no coincide con `merge_authorization.head_sha`, aborta sin ejecutar `gh pr merge`.
     - Ejecuta `gh pr merge <pr_url> --match-head-commit <head_sha> ...` y **prohíbe el fallback `--auto`** (nunca solicita merge automático en GitHub sobre objetivos protegidos).
   - Con `auto_merge=False`, nunca invoca `gh pr merge` (ni directo ni `--auto`).

6. **Superficies de Operador (CLI, REST API, `kband`, Telegram)**:
   - **CLI (`cli.py`)**: `factory approve` acepta `--revision` y `--approved-by` (si se indica, debe coincidir con `cli:<usuario>` de la cuenta efectiva del sistema), propaga errores de autorización con código de salida no cero y aplica la misma regla en `run`, `resume` y `retry`.
   - **REST API (`adapters/web_api.py`)**: `POST /api/tasks/{id}/approve` acepta `expected_revision` y `expected_pr_url`, asigna `approved_by` desde la sesión autenticada (`web:operator`) y mapea `MergeAuthorizationError` a HTTP `409`/`403`; `GET /api/tasks/{id}` expone `merge_governance` y reglas explicadas.
   - **PWA `kband` (`web/src/features/attention/AttentionBlock.tsx`, `web/src/api/*`, `web/src/hooks/useTasks.ts`)**: muestra aviso de protección/revisión candidata (`candidate_head_sha`) cumpliendo estrictamente `docs/brain/design.md` (tokens semánticos y Anti-Carditis), envía `expected_revision` y `expected_pr_url` al pulsar `Aprobar y mergear`, y mantiene `Solo aprobar` con `merge: false`.
   - **Telegram (`adapters/notifiers.py`, `core/telegram_bot.py`)**: incluye la revisión corta en alertas y enlaza `approve_merge:<task_id>:<short_sha>` (retrocompatible); pasa `approved_by=telegram:<chat_id>` y `expected_revision`; `/approve` sin `--merge`, `approve:` y `approve_only:` nunca fusionan objetivos protegidos.

7. **Aislamiento de Credenciales del Candidato (`adapters/runner_common.py`, `adapters/subprocess_checker.py`, `adapters/git_worktree.py`, `adapters/docker_runner.py`, `adapters/docker_checker.py`)**:
   - Denylist unificada de variables de entorno capaces de eludir la gobernanza (`GH_TOKEN`, `GITHUB_TOKEN`, `GH_ENTERPRISE_TOKEN`, `GITHUB_ENTERPRISE_TOKEN`, `GH_HOST`, `GH_CONFIG_DIR`, `GIT_ASKPASS`, `SSH_ASKPASS`, `COMPASS_WEB_TOKEN`, `COMPASS_TELEGRAM_BOT_TOKEN`, `TELEGRAM_BOT_TOKEN`, `GITLAB_TOKEN`, `GL_TOKEN`, más saneamiento de `GIT_CONFIG_KEY_*`, `GIT_CONFIG_VALUE_*`, `GIT_CONFIG_COUNT`, `GIT_CONFIG_PARAMETERS`, `GIT_TERMINAL_PROMPT=0` y aislamiento de `GH_CONFIG_DIR` en subprocesos locales de agentes, checks y `worktree_setup_cmd`).
   - En Docker (`DockerAgentRunner` y `DockerChecker`), bloqueo también de montajes de almacenes de credenciales (`.config/gh`, `hosts.yml`, `.git-credentials`, `.netrc`, `.ssh`).

---

## 3. Criterios de Aceptación Observables (`CA-1`..`CA-7`)

### CA-1 · Configuración de confianza, clasificación de repos/superficies y bloqueo de automejora de 1 línea y PR mixta
- **Criterio**: `CascadeConfigLoader` rechaza `governance` en `<repo>/factory.yaml` con `ConfigLoadError`; `evaluate_merge_governance` y `SddPipelineOrchestrator` protegen repos de fábrica/arnés (incluyendo una automejora de 1 línea) y superficies de gobernanza en consumidores (verificadores, políticas, workflows, CI, hooks, permisos y PR mixta), abriendo PR con `auto_merge=False` y pausando en `AWAITING_APPROVAL` incluso cuando `risk_policy.auto_merge_low_risk=True`, `delivery.merge_on_human_approval=True` o el candidato modifica su propio `factory.yaml`.
- **Vehículo**: `new-seam-test` (`tests/test_human_approval_merge.py`)
- **Esencial**: `sí`

### CA-2 · Alias del mismo repositorio e identidad incierta en modo *fail-closed*
- **Criterio**: Un alias local (symlink, ruta alternativa o clon separado con el mismo remoto normalizado) de un repo protegido recibe exactamente el mismo veto que el repo canónico; un destino con identidad incierta (remoto ausente cuando aplica política remota, remoto ambiguo/no normalizable, worktree desajustado o `pr_url` contradictoria) falla de forma segura bloqueando `auto_merge` y rechazando cualquier intento de fusión.
- **Vehículo**: `new-seam-test` (`tests/test_human_approval_merge.py`)
- **Esencial**: `sí`

### CA-3 · Aprobación explícita ligada a PR/revisión, exclusión de acciones no autorizantes e invalidación ante nueva revisión
- **Criterio**: Confirmar Discovery, aprobar una etapa intermedia (`pause_after_spec`, `decide`, `budget_breaker`), elegir «Solo aprobar» (`merge=False`) o invocar `approve` sin `merge=True` sobre un objetivo protegido no otorga permiso de fusión; la fusión solo procede con `merge=True`, identidad humana válida (`approved_by` no agente) y revisión exacta; si cambia el candidato tras aprobar (nuevo commit, `feedback`/`retry`, cambio en `git_sync` o `headRefOid` remoto distinto) la autorización se invalida y se bloquea la fusión; la decisión, identidad del operador, identidad del repo y revisión quedan registradas en `step_runs` y `VerificationEvidence.merge_governance`.
- **Vehículo**: `new-seam-test` (`tests/test_human_approval_merge.py`)
- **Esencial**: `sí`

### CA-4 · Coherencia en reintento solo de entrega, reanudación, CLI, REST API y Telegram
- **Criterio**: El mismo veto e invalidación por revisión se aplican en reintento solo de entrega (`retry_task(..., target_stage="delivery")`), reanudación tras pausa/cooldown, CLI (`factory approve`), REST API (`POST /api/tasks/{id}/approve`) y Telegram (`TelegramBotService` / `TelegramNotifier`), impidiendo la fusión sin autorización explícita vigente y permitiendo fusionar exactamente la revisión autorizada cuando el operador la confirma.
- **Vehículo**: `new-seam-test` (`tests/test_human_approval_merge.py`)
- **Esencial**: `sí`

### CA-5 · Defensa en profundidad en `GhPrDelivery` sin solicitud de merge automático
- **Criterio**: `GhPrDelivery.deliver_pr` nunca invoca `gh pr merge` cuando `auto_merge=False`; cuando `require_explicit_merge_authorization=True` rechaza fusiones sin `MergeAuthorization` humana válida o ante `headRefOid` divergente sin llamar a `gh pr merge`, usa `--match-head-commit <sha>` cuando la revisión coincide y nunca invoca `--auto` ni como fallback ante checks pendientes.
- **Vehículo**: `new-seam-test` (`tests/test_human_approval_merge.py`)
- **Esencial**: `sí`

### CA-6 · Aislamiento de credenciales en procesos que ejecutan al candidato
- **Criterio**: Los procesos que ejecutan agentes CLI locales (`runner_common.execute_subprocess` / `run_cli_command`), checks locales (`SubprocessChecker`), `worktree_setup_cmd` (`GitWorktreeManager`) y contenedores (`DockerAgentRunner` / `DockerChecker`) no reciben variables de entorno (`GH_TOKEN`, `GITHUB_TOKEN`, `GH_ENTERPRISE_TOKEN`, `GITHUB_ENTERPRISE_TOKEN`, `COMPASS_WEB_TOKEN`, `COMPASS_TELEGRAM_BOT_TOKEN`, `TELEGRAM_BOT_TOKEN`, `GIT_ASKPASS`, `SSH_ASKPASS`, `GIT_CONFIG_KEY_*`/`VALUE_*`) ni montajes de credenciales (`.config/gh`, `hosts.yml`, `.git-credentials`, `.netrc`, `.ssh`) capaces de eludir la decisión de fusión.
- **Vehículo**: `new-seam-test` (`tests/test_human_approval_merge.py`)
- **Esencial**: `sí`

### CA-7 · Superficie `kband` alineada con `design.md` y verificación semántica/responsive
- **Criterio**: `AttentionBlock` en `kband` muestra el estado de protección y la revisión candidata (`candidate_head_sha`) usando únicamente tokens de `docs/brain/design.md` (`0` violaciones de tokens, `0` errores de consola y `0` overflow horizontal en `375x812` y `1280x800`), envía `expected_revision` y `expected_pr_url` en `Aprobar y mergear`, mantiene `Solo aprobar` sin fusión y presenta error recuperable si la revisión cambió (`409`).
- **Vehículo**: `visual-check` (`web/tests/unit/AttentionBlock.test.tsx`, `web/tests/e2e/`)
- **Esencial**: `sí`

---

## 4. Registro de Cobertura Pendiente

- Ningún criterio esencial queda en `manual-only`: todos los criterios (`CA-1`..`CA-7`) quedan cubiertos por pruebas automatizadas en seams públicos (`new-seam-test`) y verificación visual/DOM en `kband` (`visual-check`).
- Nota de aislamiento operativo: el despliegue real en producción por CI/CD tras una fusión aprobada no se ejecuta durante las pruebas (requisito explícito: «Sin operaciones sobre producción en pruebas»); la compatibilidad del contrato con CI/CD queda preservada al mantener intacto el flujo de fusión estándar de GitHub sobre la revisión aprobada y verificada.
