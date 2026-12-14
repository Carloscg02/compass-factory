# Especificación: 24-contexto-operativo-bajo-demanda (Contexto Operativo Bajo Demanda por Proyecto y Entorno)

## 1. Contexto y Justificación

En el incidente de CI/CD del 12 de diciembre de 2026 (`task-e5c1b3b7a6`, documentado en `docs/brain/modules/operational-context.md`), la especificación adoptó como requisito de producción una URL de salud procedente de una guía genérica de ejemplo porque:
1. El worktree limpio de Git no contiene archivos privados locales (`.gitignore` / `PRIVATE_LOCAL.md`).
2. `_load_worktree_decision_context` en `src/compass_factory/core/orchestrator.py` únicamente extrae hasta 2000 caracteres de `docs/brain/decisions/index.md` y `docs/brain/architecture.md`, sin resolución selectiva de fichas operativas por entorno ni contraste frente a fuentes autorizadas de la instalación.
3. No existía trazabilidad de qué hechos operativos se usaron en Discovery ni comprobación de vigencia/contradicciones antes de fijar la spec o ejecutar el plan.

Con la integración de la **Spec 10 (`10-operational-context-contract`)** en `compass-harness`, existe ya el contrato portable versionado en `docs/brain/operations/index.md` y fichas temáticas bajo `docs/brain/operations/`. Esta especificación implementa el lado consumidor y resolutor en `compass-factory`: seleccionar solo las fichas pertinentes por repositorio, entorno, tarea y etapa, combinarlas de forma segura con configuración operativa y sondas de solo lectura autorizadas únicamente a nivel de instalación (global), aplicar higiene epistémica (ejemplo vs declarado vs observado vigente/vencido/contradictorio), redactar/bloquear cualquier fuga de secretos o rutas privadas, e inyectarlo en Discovery, `spec`/`explore`, `build`/`implement` y Auditor limpio con **0 llamadas LLM adicionales** y **100 % retrocompatibilidad** con `factory.db`, recibos históricos y repositorios sin fichas.

---

## 2. Requerimientos Funcionales y Criterios de Aceptación (CA)

### CA-1: Parseo y selección determinista por repositorio, entorno, tarea y etapa (`core/operational_context.py`)
- Leer el sub-índice `docs/brain/operations/index.md` siguiendo el contrato de `compass-harness` (`| Tema | Tareas aplicables | Entorno | Ficha |`, aceptando encabezados equivalentes en español/inglés e ignorando cercas de código y filas de marcador de ejemplo como `*(ejemplo-servicio)*`).
- Resolver enlaces relativos de fichas **estrictamente dentro** de `<workspace>/docs/brain/operations/`; cualquier intento de *path traversal* (`..`, enlaces simbólicos fuera del directorio o referencia a `PRIVATE_LOCAL.md` / `*.private.md` / `.env*`) debe ser rechazado/omitido con aviso explícito (`PATH_BLOCKED`) y nunca leído.
- Seleccionar únicamente las fichas pertinentes cruzando:
  - **Entorno** efectivo de la tarea (explícito mediante etiqueta `[env:<nombre>]` en título/brief o `operational_context.default_environment`, respetando fichas con entorno `all`/`*`/`todos`, sin mezclar entornos distintos como `staging` y `production`).
  - **Relevancia temática determinista** (0 llamadas LLM): coincidencia de tokens normalizados entre el texto de la tarea (título, brief/idea inicial y último mensaje en Discovery) y `Tema` / `Tareas aplicables` de cada fila del índice (más soporte opcional a etiqueta explícita `[ops:<tema>]`).
- Una tarea puramente UI, de tipografía o refactor sin necesidad de infraestructura selecciona **0 fichas**, **no inyecta** bloque operativo ni ejecuta sondas — incluso cuando el texto o copy de interfaz mencione términos ambiguos como `«estado del servicio»` o `health`.
- Repositorios sin `docs/brain/operations/` (o sin fichas válidas) completan el flujo sin errores, avisos innecesarios ni cambios de comportamiento respecto a versiones previas.
- **Vehículo**: `new-seam-test`.

### CA-2: Frontera de confianza global vs repositorio y combinación de 3 fuentes (`config_loader.py` + `OperationalProbePort`)
- Ampliar `FactoryConfig` (`core/models.py`) y `CascadeConfigLoader` (`adapters/config_loader.py`) con la sección opcional `operational_context`:
  - **Capa de repositorio (`repo/factory.yaml`)**: solo puede declarar preferencias no privilegiadas (`default_environment`, `max_chars` y `compact_max_chars` acotados por el límite global, o desactivar con `enabled: false` sin poder reactivar si global desactivó). Si intenta declarar o sobrescribir fuentes autorizadas de instalación (`projects`, `facts`, `probes`, `sources`) o timeouts de sonda, `CascadeConfigLoader` debe fallar cerrado con `ConfigLoadError`.
  - **Capa global de instalación (`global_layer=True`)**: autoriza hechos declarados/observados por instalación aislados estrictamente por proyecto (clave de repo resuelta o alias) y entorno, y opcionalmente sondas de solo lectura (`probes`) identificadas por nombre lógico (`authorized_source`), con comando literal (`argv` sin expansión ni wrappers de shell), timeout acotado y límite de salida.
- Un documento versionado en el repositorio (`docs/brain/operations/*.md`) **nunca** concede acceso a máquinas ni autoriza ejecutar comandos que no estén declarados explícitamente en la configuración global de la instalación.
- Definir el puerto `OperationalProbePort` (`ports/operational_context.py`) y el adaptador determinista `SubprocessOperationalProbe` (`adapters/operational_probe.py`) ejecutando sondas únicamente cuando una ficha seleccionada referencia esa `Fuente autorizada` y el dato está ausente, vencido o marcado para verificación:
  - Entorno de ejecución **estrictamente saneado**: sin variables de `SECRET_ENV_DENYLIST` ni credenciales/tokens/claves API del proceso padre.
  - **`cwd` neutro fuera del worktree del candidato** (directorio temporal vacío efímero, con `HOME` y `TMPDIR` apuntando a dicho directorio neutro).
  - **Timeout corto en Discovery** (`<= 10 s`, configurable en `discovery_probe_timeout_sec` dentro de `[1, 10]`) para no bloquear turnos desde el móvil.
  - Degradación limpia a dato no verificado (`PROBE_FAILED`) ante error o timeout sin bloquear la fábrica ni inventar valores.
- Aislar estrictamente proyectos y entornos: ningún hecho ni sonda de Proyecto A o `staging` puede aparecer al resolver contexto para Proyecto B o `production`.
- **Vehículo**: `new-seam-test`.

### CA-3: Niveles de evidencia, detección de ausentes/vencidos/contradictorios y política anti-ejemplo
- Clasificar cada afirmación en uno de los 3 niveles del contrato de `compass-harness`: `example` (**Ejemplo**), `declared` (**Valor declarado**) y `observed` (**Hecho observado** con `source`, `environment`, `observed_at`, `ttl`/`vigencia` y estado de frescura `valid` | `expired` | `unverified`).
- Implementar reglas epistémicas deterministas:
  1. Un `observed` vigente (`valid`) prevalece siempre sobre un `example` de documentación del mismo entorno; si ambos difieren (p. ej. URL de salud en guía genérica vs endpoint observado real), emitir una alerta estructurada (`EXAMPLE_MISMATCH`) indicando explícitamente que el ejemplo **no** debe convertirse en requisito.
  2. Un `observed` cuya vigencia (`observed_at + ttl`) haya expirado respecto al reloj UTC inyectable se marca `EXPIRED`, nunca se presenta como hecho vigente, y dispara comprobación mediante sonda autorizada (si existe) o registra la incertidumbre explícita.
  3. Un hecho decisivo **ausente** (`MISSING`) o en conflicto entre fuentes (`CONTRADICTORY`, p. ej. declarado vs observado o dos fuentes observadas distintas) genera un hallazgo estructurado que obliga a verificar o pedir aclaración antes de fijar la spec cuando sea decisivo.
  4. Un `example` nunca se promueve automáticamente a hecho de producción ni a requisito.
- **Vehículo**: `new-seam-test`.

### CA-4: Seguridad, redacción anti-fugas, presupuesto de tamaño y trazabilidad de omisiones
- Prohibido leer, copiar o exponer `PRIVATE_LOCAL.md`, archivos `*.private.md`, archivos `.env*`, variables en `SECRET_ENV_DENYLIST` o archivos ajenos al contrato `docs/brain/operations/` y a la configuración global autorizada.
- Aplicar un filtro determinista de redacción (`sanitize_operational_text`) sobre toda ficha, valor de instalación, salida de sonda, bloque inyectado en prompts, log y recibo persistido, alineado con los patrones de `compass-harness` (`-----BEGIN ... PRIVATE KEY-----`, tokens `ghp_`/`github_pat_`/`sk-`/`AKIA`/`xox*`, asignaciones literales de credenciales `password`/`token`/`api_key`/`secret`/`bearer`, y rutas privadas `/home/<user>/`, `/Users/<user>/`, `C:\Users\<user>\`).
- Aplicar presupuesto estricto de caracteres por etapa (`max_chars`, por defecto `2400` en Discovery y planificación `spec`/`explore`, y `compact_max_chars` por defecto `1400` en implementación `build`/`implement` y auditoría `code_audit`/`review`), priorizando alertas (`CONTRADICTORY`/`MISSING`/`EXPIRED`) y hechos `observed` vigentes sobre ejemplos.
- Incluir en el bloque resuelto y en la trazabilidad un resumen explícito de qué se omitió y por qué (p. ej. fichas irrelevantes para la tarea, fichas de otro entorno, ejemplos descartados por vigencia o truncado por presupuesto).
- **Vehículo**: `new-seam-test`.

### CA-5: Integración en Discovery, SDD (`spec`/`build`/`code_audit`) y ODD (`explore`/`implement`/`review`) con 0 llamadas LLM extra
- **Discovery (`core/discovery.py`)**:
  - Resolver contexto operativo al iniciar y responder turnos (`start_session`, `_execute_reply`) acotando cualquier sonda autorizada a `discovery_probe_timeout_sec <= 10 s`, inyectándolo en `build_discovery_prompt` únicamente cuando haya fichas o incidencias pertinentes, sin consumir llamadas LLM adicionales.
  - Registrar en el brief sintetizado (`_synthesize_context_brief`) un bloque compacto y libre de secretos con los hechos operativos usados, su fuente, entorno, fecha y vigencia para poder contrastar cambios al ejecutar la tarea.
- **Planificación (`spec` en SDD, `explore` en ODD — vía predicado `is_decision_gate_stage`)**:
  - Resolver contexto operativo antes de ejecutar la etapa e inyectarlo como bloque separado (`Operational Context (On-Demand):`) sin recortar el presupuesto de `Decision & Architecture Context` (ADR/arquitectura).
  - Si en `context_brief` constan hechos usados durante Discovery que hayan vencido o cambiado, señalar explícitamente la diferencia al planificador.
  - Preservar el principio **`default-PROCEED` de la Spec 07**: instruir explícitamente al planificador para mantener `SPEC_DECISION: PROCEED` por defecto y emitir `SPEC_DECISION: NEEDS_HUMAN_DECISION` **únicamente** cuando un dato `MISSING`, `EXPIRED` o `CONTRADICTORY` sea decisivo para la tarea actual y no pueda resolverse con hechos observados vigentes.
  - En ODD, preservar íntegro el traspaso `explore -> implement` (`handoff_output`).
- **Implementación (`build` / `implement`)**:
  - Transmitir únicamente los hechos operativos relevantes vigentes y alertas activas para esa tarea/entorno (sin ejemplos obsoletos ni contexto global permanente); excluir la etapa `consolidate` para evitar volcado operativo en `docs/brain/handoff.md`.
- **Auditoría limpia (`code_audit` / `review` — vía predicado `expects_audit_verdict`)**:
  - Inyectar únicamente el bloque limpio de hechos operativos vigentes, su procedencia y posibles inconsistencias, preservando el aislamiento total del Auditor (sin informes de auditorías previas ni conversación del constructor).
- **Persistencia y retrocompatibilidad (`core/models.py`, `core/verification.py`)**:
  - Añadir el campo opcional `operational_context: OperationalContextReceipt | None = None` en `VerificationEvidence`, omitido en JSON cuando es `None` y deserializado con seguridad como `None` en recibos históricos de `factory.db` (0 migraciones destructivas en SQLite).
  - Cuando una tarea resuelva contexto operativo no vacío, registrarlo en un `step_run` sin LLM (`runner="operational_context"`) sin consumir contadores de reintento (`attempt_counts`) y en `VerificationEvidence.operational_context` (visible de forma compacta en PR Markdown y `factory status --json`), preservándolo tras las etapas de verificación y `risk_gate`.
- **Vehículo**: `new-seam-test`.

### CA-6: Suite TDD de regresiones y aislamiento multi-proyecto / multi-entorno
- Cubrir mediante tests deterministas en costuras públicas (`pytest`, repos temporales reales y fakes de runners/sondas sin red ni credenciales reales):
  1. Dos proyectos simulados (`project-a` y `project-b`) y dos entornos (`staging` y `production`), verificando selección exacta y aislamiento cruzado total.
  2. Endpoint documentado como ejemplo distinto del hecho observado vigente (inspirado en el incidente CI/CD sin tocar ni relanzar `task-e5c1b3b7a6`), comprobando prevalencia del hecho observado y alerta `EXAMPLE_MISMATCH`.
  3. Dato observado caducado (`EXPIRED`), dato ausente (`MISSING`) y dato contradictorio (`CONTRADICTORY`), verificando intento de sonda autorizada (con entorno saneado, `cwd` neutro y timeout corto en Discovery) y escalado `default-PROCEED` solo cuando es decisivo.
  4. Tarea UI/tipografía sin necesidad de infraestructura **y** test negativo específico de tarea UI que mencione términos como `«estado del servicio»` o `health` en texto de interfaz: 0 fichas cargadas, 0 sondas ejecutadas y 0 ruido en prompts.
  5. Redacción/bloqueo de `PRIVATE_LOCAL.md`, `*.private.md`, *path traversal*, secretos, tokens, rutas privadas y rechazo en `CascadeConfigLoader` si un `factory.yaml` de repositorio intenta declarar fuentes o sondas privilegiadas.
  6. Recorte determinista por `max_chars` con explicación explícita de omisiones.
  7. Ejecución end-to-end en flujos **SDD** (`spec` -> `build` -> `check` -> `code_audit` -> `consolidate` -> `risk_gate`) y **ODD** (`explore` -> `implement` -> `verify` -> `review` -> `risk_gate`), verificando trazabilidad en Discovery/recibo, traspaso `explore -> implement`, independencia del Auditor limpio y retrocompatibilidad con recibos históricos y repos sin fichas.
- Mantener en verde toda la suite previa (`pytest`, `ruff check src tests` y `compass check`).
- **Vehículo**: `new-seam-test` + `existing-test`.

---

## 3. Costuras Públicas de Prueba (*Seams*)

- `compass_factory.core.operational_context`:
  - `parse_operations_index(content: str) -> tuple[OperationalSheetRef, ...]`
  - `parse_operation_sheet(rel_path: str, content: str) -> OperationalSheetDocument`
  - `resolve_operational_context(...) -> OperationalContextBundle`
  - `format_operational_context_for_stage(bundle: OperationalContextBundle, stage_role: str, max_chars: int) -> str | None`
  - `sanitize_operational_text(text: str) -> tuple[str, tuple[str, ...]]`
  - `format_operational_trace_block(bundle: OperationalContextBundle) -> str | None`
  - `parse_operational_trace_block(text: str | None) -> OperationalTraceSnapshot | None`
- `compass_factory.ports.operational_context.OperationalProbePort`
- `compass_factory.adapters.operational_probe.SubprocessOperationalProbe` / `build_sanitized_probe_env`
- `compass_factory.adapters.config_loader.load_factory_config` / `CascadeConfigLoader.load`
- `compass_factory.core.discovery.DiscoveryService` y `build_discovery_prompt`
- `compass_factory.core.orchestrator.SddPipelineOrchestrator` y `build_stage_prompt`
- `compass_factory.core.verification`: `serialize_verification_evidence`, `deserialize_verification_evidence`, `format_pr_evidence_markdown`

---

## 4. Registro de Cobertura Pendiente

- Ningún criterio `manual-only` en esta especificación: todos los criterios `CA-1`..`CA-6` quedan cubiertos de forma determinista mediante `pytest` sobre costuras públicas, `ruff check` y `compass check`, sin llamadas LLM adicionales ni acceso a infraestructura de producción.
