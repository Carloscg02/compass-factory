# ADR 0002: Contrato con `compass-harness`, Pipeline FSM, `AgentRunner` y Persistencia Dual

- **Estado**: Aceptado
- **Fecha**: 2026-11-18
- **Contexto**: Decisiones de diseño consolidadas tras la prueba empírica en VPS Oracle ARM64 y la entrevista `/grill-me`.

---

## 1. Contexto
`compass-factory` debe operar de forma autónoma sobre repositorios locales y remotos manteniendo interoperabilidad bidireccional total con `compass-harness`, tolerancia a cuotas de ventana de 5 horas (`429`), bajo coste inicial (~0 € en MVP local, 10–20 €/mes en VPS) y capacidad para permanecer open-source sin exponer datos personales.

---

## 2. Decisiones Adoptadas

1. **Core Engine / Queue-First + Modo Dual y acoplamiento por contrato con `compass-harness`**:
   - Paquete/SDK Python `compass_factory` gobernado por una cola persistente en SQLite WAL (`factory.db`).
   - El binario **`factory`** funciona como *thin client* en modo dual sobre el mismo núcleo: modo *one-shot* (`factory run`, `factory resume`, `factory config`, `factory status`) para local/CI, y futuro modo *daemon* (`factory worker`) 24/7 en la VPS junto a Telegram y Webhooks de GitHub (`cli.py` no contiene lógica de negocio).
   - Cada paso colabora sobre el mismo `git worktree` leyendo y escribiendo el formato estándar de `compass-harness` (`docs/brain/`, `specs/<id>/{spec,plan,tasks}.md` con `Prueba Observada:`), con hook configurable `worktree_setup_cmd` para dependencias no rastreadas por Git (`.venv`, etc.).
   - La fábrica ejecuta `compass check --path <worktree>` como puerta determinista obligatoria (y `compass init --apply` cuando inicializa un proyecto nuevo).

2. **Pipeline Enchufable de 2 Niveles con Checkpoints en SQLite (`factory.db`)**:
   - **Nivel 1 — `TaskStatus` (7 estados fijos del ciclo de vida en SQLite)**: `QUEUED`, `RUNNING`, `PAUSED_COOLDOWN`, `AWAITING_APPROVAL`, `COMPLETED`, `FAILED`, `CANCELLED`. Ante errores `429` / ventana agotada, pasa de `RUNNING` a `PAUSED_COOLDOWN` guardando `paused_from_stage` y `retry_after` para reanudar con `factory resume` o `factory worker` en la fase exacta.
   - **Nivel 2 — `stages` (fases declarativas en `factory.yaml`)**: cada etapa define `id`, `kind` (`agent` | `command` | `gate`), `enabled`, `role`, `skills`, `commands`, `read_only`, `on_failure_goto`, `on_escalate_goto` y `max_retries`. Las 6 fases SDD base (`spec`, `build`, `check`, `code_audit`, `consolidate`, `risk_gate`) vienen por defecto y permiten insertar o excluir fases nuevas (p. ej. `security_sast`, `security_audit` con `skills` de ciberseguridad) sin tocar código ni migrar SQLite.
   - En Fase 1, `code_audit` ejecuta **1 Auditor Independiente Read-Only** de familia de modelos distinta al Builder; las fases adicionales paralelas o de seguridad se activan declarativamente en fases posteriores.

3. **Puerto `AgentRunner` y Adaptadores CLI ("Genérico en el contrato, personal en el MVP")**:
   - El núcleo (`core/`) y `factory.yaml` resuelven roles abstractos (`spec_writer`, `builder`, `auditor`) mediante un registro agnóstico de `AgentRunner`, sin hardcodear proveedores ni datos personales del autor.
   - En Fase 1 se implementan **únicamente los adaptadores que el autor usa en real** tras la interfaz `AgentRunner` (evitando código muerto especulativo):
     - **`AgyCliRunner`**: `agy -p ... --output-format json --dangerously-skip-permissions` (validado en `aarch64` con `~246 MiB` RSS).
     - **`OpenCodeCliRunner`**: `opencode run --format json --auto -m <modelo>` (validado en `aarch64` con `~774 MiB` RSS).
   - Cualquier otro proveedor futuro (`claude -p`, `codex`, API directa o `K8sJobRunner`) se enchufará como adaptador nuevo sin modificar `core/`.
   - La Fase 1 se valida a ~0 € (Antigravity + modelos gratuitos de OpenCode / API DeepSeek *pay-as-you-go*) antes de contratar planes mensuales.

4. **Configuración en Cascada (`factory.yaml` + `docs/brain/architecture.md`)**:
   - Configuración global en `factory.yaml` (routing de modelos por rol, timeouts, `brain_path`, defaults de riesgo).
   - Por repositorio objetivo: extracción automática de comandos (`test_command`, `lint_command`, `e2e_command`) desde `docs/brain/architecture.md`, sobreescribible mediante un `factory.yaml` opcional en la raíz del proyecto.

5. **Política de `Risk Gate` y Canales**:
   - En Fase 1, salida en rama `factory/<task-id>` dentro de `git worktree` (con `--pr` opcional para Draft PR en GitHub).
   - En Fase 2–3, Telegram Bot + GitHub PR/Draft PR, permitiendo **`auto_merge_low_risk: true` configurable por proyecto** únicamente cuando no haya rutas protegidas ni exceda los límites del `Risk Gate`.

6. **Separación de Persistencia (`factory.db` vs `Factory Brain`)**:
   - `factory.db` (SQLite WAL): estado operacional, checkpoints de la FSM, tokens, costes y trazas técnicas.
   - `Factory Brain` (`brain_path`): repositorio Git privado independiente en Markdown + YAML frontmatter (compatible con Obsidian) para memoria global de proyectos, cola `vps | pc` y futura App de Vida v1, preservando `compass-factory` 100 % open-source.

---

## 3. Consecuencias
- La Fase 1 se descompone en 3 especificaciones SDD verticales:
  1. `01-config-and-task-store`
  2. `02-worktree-and-agent-runners`
  3. `03-sdd-pipeline-orchestrator`
- La primera validación ejecutará *dogfooding* sobre `compass-factory` y la primera tarea externa real sobre un repositorio Python externo de prueba (detalle local en `docs/PRIVATE_LOCAL.md`).
