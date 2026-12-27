# Compass Factory

> **Software Factory autónoma, auditable, multi-metodología y multi-modelo** diseñada para operar en local o en una VPS económica (x86_64 y ARM64), con aislamiento en `git worktree` y Docker, cola persistente en SQLite WAL, verificación Anti-Gaming, entrega por Pull Request, triggers desde GitHub Issues y gobernanza remota vía CLI o Telegram.

---

## Qué es y cómo funciona

Consulta [Evals y entrega de kband](docs/EVALS-Y-ENTREGA.md) para interpretar la evidencia desde el móvil y distinguir una tarea completada de una versión ya desplegada.

La [aceptación funcional opcional](docs/brain/modules/deterministic-acceptance.md) comprueba resultados con escenarios reproducibles en SDD y ODD. Prueba los [despliegues simulados](examples/acceptance/README.md) o el [arranque de la PWA móvil](examples/acceptance-pwa/README.md) con `factory evals`.

Compass Factory transforma el flujo interactivo de [`compass-harness`](docs/brain/decisions/0002-factory-architecture-and-pipeline.md) en un motor desacoplado (*Queue-First* + Arquitectura Hexagonal) que ejecuta tareas de desarrollo de principio a fin sin intervención manual en pasos mecánicos, reservando al humano para decisiones de arquitectura, riesgos elevados o aprobaciones explícitas.

```text
Trigger (CLI / Telegram /new / GitHub Issue 'send-to-factory')
  └─> Cola SQLite WAL (`factory.db`, dependencias `--depends-on`, cooldown `429`)
        └─> `git worktree` aislado (`factory/<task-id>`) + `git fetch`
              └─> Pipeline declarativo (ej. `sdd`, `odd`, `compass-odd` o custom YAML)
                    ├─ Etapa exploración / spec (`read_only` snapshot + Puerta Semántica ADR)
                    ├─ Etapa build / implement (en contenedor Docker efímero `:rw` o host)
                    ├─ Etapa verificación (`test_cmd`, `lint_cmd`, `e2e_cmd`, `compass check` + Anti-Gaming)
                    ├─ Etapa auditoría independiente (`read_only` + grounding Skeptic + lentes 4R)
                    └─ `RiskGate` determinista
                          ├─ `LOW_RISK` + `auto_merge_low_risk: true` -> Merge automático con `## Verification Evidence`
                          └─ `HIGH_RISK` o Anti-Gaming `FLAGGED` -> Draft PR + alerta en Telegram (`AWAITING_APPROVAL`)
```

---

## Qué puedes configurar (`factory.yaml` y cascada de precedencia)

La configuración se resuelve automáticamente en **3 capas en cascada** (cada capa sobrescribe solo lo que declara sobre la anterior):

1. **Global**: `~/.config/compass-factory/factory.yaml` (o `--global-config <ruta>`).
2. **Contrato del repo (`docs/brain/architecture.md`)**: lee automáticamente `test_cmd`, `lint_cmd` y `e2e_cmd` (Playwright / *Agent Eyes*) definidos bajo `## 2. Verification Commands`.
3. **Por repositorio**: `<repo>/factory.yaml` (reglas de riesgo, ramas, overrides de etapas, triggers de issues o comandos propios).

Puedes usar [`factory.example.yaml`](factory.example.yaml) como plantilla base e inspeccionar la configuración efectiva en cualquier momento con `factory config --repo <ruta>`.

### 1. Metodologías y Workflows declarativos (`workflow`, `workflows_dir`, `stage_overrides`)

No estás atado a un único flujo de trabajo. Selecciona un perfil por configuración global, por repositorio, por tarea (`--workflow`) o desde Telegram (`/run --workflow <name>`):

| Perfil | Etapas | Cuándo usarlo |
| :--- | :--- | :--- |
| **[`sdd`](src/compass_factory/workflows/sdd.yaml)** *(por defecto)* | `spec -> build -> check -> code_audit -> consolidate -> risk_gate` | Features complejas o críticas con especificación formal (`spec`/`plan`/`tasks`) y auditoría estricta. |
| **[`odd`](src/compass_factory/workflows/odd.yaml)** | `explore -> implement -> verify -> review [4R] -> risk_gate` | *Organic-Driven Development* + **RDD** proporcional al riesgo (`PASSIVE` omite revisor, `MEDIUM` aplica `reliability`, `HIGH` aplica las 4 lentes `risk, resilience, readability, reliability`). |
| **[`compass-odd`](src/compass_factory/workflows/compass-odd.yaml)** | `explore -> implement -> verify [+ compass check] -> review [4R] -> consolidate -> risk_gate` | Combina la agilidad y ahorro de ODD con `compass check` y consolidación automática de `docs/brain/`. |
| **[`odd-no-rdd`](src/compass_factory/workflows/odd-no-rdd.yaml)** | `explore -> implement -> verify -> risk_gate` | Tareas muy acotadas y de bajo riesgo sin revisión LLM posterior. |

- **Workflows propios**: coloca cualquier `<nombre>.yaml` en `<repo>/workflows/`, `<workflows_dir>/` o `~/.config/compass-factory/workflows/`.
- **Ajustes parciales (`stage_overrides`)**: desactiva o ajusta reintentos/roles de una etapa concreta sin redefinir todo el pipeline (p. ej. desactivar `consolidate` en un repo sin cerebro Compass).
- **Métricas comparables**: `factory metrics` (y `/metrics` en Telegram) agregan tasa de éxito, duración media, pasos y tokens por workflow en `factory.db`.

### 2. Runners, Roles, Catálogo y Presets (`roles`, `model_catalog`, `presets`, `active_preset`)

Cada rol del pipeline (`discovery`, `spec_writer`, `builder`, `auditor`) es agnóstico de proveedor y puede mezclarse libremente entre los **4 runners CLI integrados**:

| Runner | CLI subyacente | Flags de solo lectura / escritura | Detección de métricas y cooldown |
| :--- | :--- | :--- | :--- |
| **`agy`** | `agy -p --output-format json` | `--mode plan` vs `--dangerously-skip-permissions` | Tokens `in/out/cached`, coste y `429` |
| **`opencode`** | `opencode run --format json` | `--auto` + snapshot/restore `read_only` | Tokens `in/out/cached`, coste y `429` |
| **`claude`** | `claude -p --output-format json` | `--permission-mode plan` vs `--dangerously-skip-permissions` | Objeto JSON o lista de eventos, `cache_read` + `cache_creation`, coste y `429` |
| **`codex`** | `codex exec --json` | `--sandbox read-only` vs `--sandbox workspace-write --full-auto` | NDJSON (`item.completed`, `turn.completed`), cached tokens, coste y `429` |

**Precedencia efectiva de modelos** (de menor a mayor prioridad):
1. `roles:` base en `factory.yaml`
2. `active_preset:` resuelto (`factory.yaml` < override en SQLite `runtime_settings` global < por repo)
3. Overrides de rol persistidos vía `factory models --set` o Telegram `/models set`
4. Overrides puntuales por tarea (`--preset` y `--model role=runner:model`)

### 3. Verificación determinista, Anti-Gaming y `RiskGate` (`commands`, `risk_policy`)

- **Comandos (`commands`)**:
  - `worktree_setup_cmd`: comando opcional tras crear el worktree (ej. crear venv o instalar deps; `"N/A"` para omitir).
  - `test_cmd`, `lint_cmd`, `e2e_cmd`: resueltos desde `factory.yaml` o `docs/brain/architecture.md`. Cuando `e2e_cmd` es distinto de `"N/A"` (p. ej. Playwright / *Agent Eyes*), se ejecuta automáticamente en `check`/`verify`.
- **Guardarraíl Anti-Gaming (0 tokens, sin bloqueos rígidos)**:
  - Inspecciona el `git diff` real del worktree (`analyze_test_tampering`): detecta borrado de tests preexistentes, ediciones destructivas (`deleted_lines > 0`) en tests existentes, nuevos marcadores `skip`/`xfail` y creación/modificación/borrado de configs de verificación (`pytest.ini`, `ruff.toml`, `vitest.config.*`, `playwright.config.*`, etc.).
  - Si salta una alerta (`FLAGGED`), **no** rompe el build con bucles estériles: inyecta la alerta al Auditor (junto a los checks reales y la regla *Skeptic*), sube RDD a `HIGH` (`4R`) y fuerza `HIGH_RISK` en `RiskGate` para impedir cualquier auto-merge silencioso.
- **Política de Riesgo (`risk_policy`)**:
  - `protected_paths`: lista de rutas/archivos sensibles (ej. `AGENTS.md`, `pyproject.toml`, `.github/`, `migrations/`, `auth/`).
  - `max_diff_lines`: umbral de tamaño del diff (por defecto `400`).
  - `auto_merge_low_risk`: `false` por defecto; cuando es `true`, las tareas `LOW_RISK` limpias se mergean solas tras pasar checks y auditoría.
- **Recibo de Evidencia (`VerificationEvidence`) y *Exception Reports***:
  - Todas las ejecuciones guardan el recibo estructurado en `factory.db`, en `events.jsonl` (`evidence`), en la tabla `## Verification Evidence` del PR de GitHub y en `factory status <id> [--json]`. Si una tarea agota reintentos, emite un **Exception Report** compacto a Telegram con etapa, causa y checks fallidos.

### 4. Aislamiento por Turno en Docker (`docker` + `docker/Dockerfile.runner`)

Cuando `docker.enabled: true`, cada turno de agente (`agy`, `opencode`, `claude`, `codex`) corre dentro de un contenedor efímero aislado (`--cap-drop=ALL`, límites de `--memory`, `--cpus` y `--pids-limit`, montaje `:ro` real en etapas `read_only`, denylist de variables secretas y rechazo de `docker.sock`):

```bash
# Construir imagen multi-arch (x86_64 / ARM64) con soporte para compass-harness y el UID/GID del host
docker build -f docker/Dockerfile.runner \
  --build-arg RUNNER_UID=$(id -u) --build-arg RUNNER_GID=$(id -g) \
  --build-arg INSTALL_COMPASS=true \
  --build-arg COMPASS_INSTALL_CMD="/opt/compass-venv/bin/pip install --no-cache-dir git+https://github.com/Carloscg02/compass-harness.git" \
  -t compass-factory-runner:latest docker
```

- Usa `extra_mounts` en `factory.yaml` para montar binarios CLI y cachés de sesión OAuth sin copiar secretos en la imagen.
- Si un agente agota `timeouts.agent_timeout_sec`, el adaptador ejecuta `docker rm -f` para no dejar contenedores huérfanos.

### 5. Sincronización Git, Dependencias e Higiene (`git_sync`)

- `fetch_before_worktree: true`: actualiza `origin` y crea cada `factory/<task-id>` sobre `origin/<default_branch>`.
- `merge_before_push: true`: antes de hacer push (siempre sin `--force`), integra `origin/<default_branch>` con `git merge --no-edit`; si hay conflicto, realiza hasta `max_conflict_resolve_attempts` intentos de resolución acotada y vuelve a ejecutar las etapas `command`.
- **Dependencias**: `--depends-on <task_id>` encadena tareas en orden y propaga fallos/cancelaciones en cascada transitiva.
- **Limpieza**: activa `auto_prune_after_complete: true` o ejecuta `factory prune` para eliminar worktrees terminales respetando worktrees activos, recientes o con cambios sin commitear (`dirty_worktree`).

### 6. Entrega en GitHub PR y Triggers desde Issues (`delivery`, `issues`)

- **Pull Requests (`delivery`)**:
  - Usa `git push` estándar + `gh pr`.
  - Si `draft_on_high_risk: true`, cualquier tarea `HIGH_RISK` (o marcada por Anti-Gaming) abre Draft PR y espera aprobación humana (`AWAITING_APPROVAL`); al aprobar (`factory approve` o botón Telegram), lo promociona a Ready.
- **Triggers desde GitHub Issues (`issues`)**:
  - Configura `trigger_label` (por defecto `send-to-factory`) y `queued_label` (`factory-queued`).
  - `factory issues sync` (o `factory worker --poll-issues`) lista issues abiertos con `gh`, inyecta título + cuerpo en `context_brief`, garantiza **deduplicación idempotente en SQLite** (`source_issue_number` único por repo) y actualiza etiqueta + comentario en el issue.

### 7. Gobernanza Remota por Telegram (`telegram`)

Bot *fail-closed* por `allowed_chat_ids` (sin abrir puertos entrantes, usando Long Polling sobre stdlib `urllib`):
- **Pre-Spec Discovery**: `/new <alias> <idea>` (o `/discover`), conversación *read-only*, `/confirm [--pause-after-spec]` o `/discard` con botones inline.
- **Puerta Semántica ADR**: en etapa `spec`/`explore`, solo interrumpe si hay impacto arquitectónico o de ADRs (`SPEC_DECISION: NEEDS_HUMAN_DECISION`), enviando botones `1️⃣` / `2️⃣` / `3️⃣` y `/decide`.
- **Operación completa desde el móvil**: `/run`, `/status [limit | task_id]`, `/logs <task_id>`, `/workflows`, `/metrics`, `/models`, `/preset`, `/approve`, `/feedback`, `/cancel` y `/abort`.

---

## Instalación y Quickstart

```bash
# 1. Instalar en entorno virtual (Python >= 3.12)
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"

# 2. Copiar plantilla de configuración y verificar cascada + perfiles
cp factory.example.yaml ~/.config/compass-factory/factory.yaml
factory config --repo /ruta/a/tu-repo
factory workflows --repo /ruta/a/tu-repo

# 3. Ejecutar una tarea puntual en local (modo one-shot)
factory run --repo /ruta/a/tu-repo --workflow compass-odd --task "Añadir endpoint /health con tests"

# 4. O levantar el daemon 24/7 + bot de Telegram (con polling opcional de GitHub Issues)
export COMPASS_TELEGRAM_BOT_TOKEN="..."
export GH_TOKEN="..."
factory worker --repo /ruta/a/tu-repo --poll-issues --telegram-notify --events-file ./events.jsonl
factory telegram --repo /ruta/a/tu-repo --events-file ./events.jsonl
```

---

## Referencia rápida de CLI (`factory`)

| Grupo | Comandos | Propósito |
| :--- | :--- | :--- |
| **Config & Workflows** | `factory config`, `factory workflows`, `factory models`, `factory preset` | Inspeccionar cascada, listar perfiles, cambiar presets o overrides (`--set`, `--reset`, `--json`). |
| **Ejecución & Cola** | `factory run`, `factory resume`, `factory status`, `factory logs` | Encolar/ejecutar tareas (`--workflow`, `--preset`, `--model`, `--depends-on`, `--pause-after-spec`, `--pr`, `--json`), reanudar `PAUSED_COOLDOWN`, consultar evidencias. |
| **Gobernanza** | `factory approve`, `factory feedback`, `factory decide`, `factory cancel` | Aprobar Draft PRs/checkpoints, pedir cambios, resolver decisiones ADR o cancelar tareas. |
| **Daemons & Triggers** | `factory worker`, `factory telegram`, `factory issues sync` | Loop `concurrency=1` (`--poll-issues`, `--telegram-notify`), bot Telegram bidireccional y sincronización manual de issues (`--dry-run`, `--json`). |
| **Observabilidad & Higiene** | `factory metrics`, `factory prune` | Comparar métricas de workflows en `factory.db` y podar worktrees seguros (`--dry-run`). |

---

## Estado del proyecto y documentación

- **Fases 1, 2 y 3 completadas (`Specs 01–12`)**: motor core, runners (`agy`, `opencode`, `claude`, `codex`), orquestador desacoplado multi-workflow, daemon + Telegram bidireccional, Discovery Pre-Spec, Puerta Semántica ADR, aislamiento Docker multi-arch, Git sync + dependencias + prune, Verification Harness + Anti-Gaming + Evidence Loop, y triggers desde GitHub Issues.
- **Fase 4 (en roadmap)**: **Compass Control Center (PWA)** con streaming en tiempo real y revisión visual multimedia (capturas PNG / vídeos MP4 vía Playwright / *Agent Eyes* sobre `VerificationEvidence.artifacts`) + *Factory Brain*.

### Mapa de documentación
- [`docs/brain/index.md`](docs/brain/index.md) — Mapa vivo del proyecto, fichas técnicas de módulos (`docs/brain/modules/`) y hoja de ruta.
- [`docs/brain/architecture.md`](docs/brain/architecture.md) — Capas hexagonales, reglas de código y comandos de verificación.
- [`docs/PRODUCT_INTENT.md`](docs/PRODUCT_INTENT.md) — Visión de producto, límites de coste/infraestructura y decisiones de diseño.
- [`docs/USER_FLOWS.md`](docs/USER_FLOWS.md) — Guía operativa paso a paso de flujos en Telegram y CLI.
- [`docs/CONECTAR-MUSE.md`](docs/CONECTAR-MUSE.md) — Conectar Muse a kband por MCP, con un nivel de permiso por proyecto.
- [`docs/RESEARCH_NOTES.md`](docs/RESEARCH_NOTES.md) — Investigación técnica y benchmarks reales en VPS ARM64.
- [`specs/`](specs/) — Especificaciones SDD, planes técnicos y tareas verificadas (`01` a `12`).
- *(Solo local, excluidos en `.gitignore`)*: `docs/PRIVATE_LOCAL.md` y `guides/` mantienen datos privados de infraestructura y guías de estudio fuera de GitHub.
