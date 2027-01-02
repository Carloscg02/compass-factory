# Arquitectura de `compass-factory`

## 1. Estilo Arquitectonico

Seguimos la [arquitectura hexagonal](decisions/0001-initial-architecture.md) y el [motor por etapas](decisions/0002-factory-architecture-and-pipeline.md). El dominio define reglas, los casos de uso coordinan y los adaptadores traducen entre el producto y el exterior. Se permite que una función pura reciba datos sin crear una interfaz nueva.

| Responsabilidad | Dónde mirar en src/compass_factory | Regla |
|---|---|---|
| Interfaces de usuario y composición | cli.py, adapters/web_api.py, Telegram, web/ en la raíz | Validar entrada, conectar dependencias y presentar resultados |
| Casos de uso | core/orchestrator.py, core/backlog.py | Coordinar etapas, decisiones y persistencia a través de puertos |
| Dominio | core/contract.py, core/risk_gate.py, core/verification.py | Decidir con datos explícitos, sin depender de un servicio |
| Puertos | ports/task_store.py, ports/agent_runner.py, ports/pr_delivery.py | Definir contratos con modelos internos |
| Infraestructura | adapters/sqlite_store.py, adapters/gh_pr_delivery.py, runners | Ejecutar efectos, convertir respuestas y errores |

### Diagnóstico en 51deb6c

La inspección estática de imports Python en core y ports no encontró dependencias directas de adapters, SQLite, FastAPI ni subprocess. Esto no demuestra aislamiento en ejecución. En core conviven reglas y coordinación. Por ejemplo, orchestrator.py lee el backlog del worktree, criteria.py lee archivos para extraer criterios, backlog.py importa y exporta Markdown y operational_context.py consulta el disco. El orquestador concentra 5.777 líneas. La longitud señala dónde investigar, sin imponer un máximo.

### Primer cambio en 3.4

1. Caracterizar el contrato público de `build_verification_evidence`. Hecho en la [spec 65](../../specs/65-auditoria-y-vacio/spec.md): sin comprobaciones `all_checks_passed` es falso, `check_outcome` distingue pendiente, ausente, fallo y éxito, y `evidence_gap` impide fusionar sin intervención.
2. Probar en memoria pendiente → éxito, fallo, omisión, ausencia y revisión obsoleta. Distinguir “pasaron los comandos ejecutados” de “quedó demostrado el requisito”. Cubrir SDD y ODD, recibos anteriores y ausencia de autorizaciones nuevas.
3. Separar la decisión pura en el módulo de verificación. Dejar lectura de informes al adaptador y pasar resultados al caso de uso. Extraer acceso a disco solo en el recorrido que se toque. Crear un puerto si hay que sustituir una dependencia externa. Mantener el orquestador como coordinador.
4. Si se repite una infracción, añadir una prueba de arquitectura o una regla de lint con un ejemplo válido y otro prohibido. Antes de endurecer una regla inventariar excepciones y arreglar el patrón que se copia. Revisar por separado refactor y cambio de comportamiento.

### Reglas de Codigo
1. **Layout `src/`**: todo el paquete vive en `src/compass_factory/`.
2. **Tipado explicito**: todas las funciones y puertos publicos llevan *type hints* estrictos.
3. **TDD en Seams**: ningun modulo de `core/` o `adapters/` se implementa sin su test previo en `tests/`, usando fakes/temporales reales en disco (`tmp_path`, repos Git reales) y limitando mocks a CLIs externos.
4. **Zero Personal Hardcoding (Open-Source by Design)**: prohibido hardcodear en `src/` o `tests/` rutas de usuario (`/home/<user>`), IPs, nombres de proyectos personales o modelos fijos dentro del dominio (`core/`). Toda configuracion personal entra por `factory.yaml`, `.env` o flags CLI.
5. **Routing Agnostico por Rol (`Role -> Runner + Model`)**: `core/` solo invoca roles abstractos (`spec_writer`, `builder`, `auditor`) resueltos via registro de `AgentRunner` desde `factory.yaml`.
6. **Thin Client CLI (`cli.py`)**: prohibido alojar logica de negocio, SQL ni orquestacion en `cli.py`. El CLI solo parsea flags, delega en el SDK (`core/` + `adapters/`) y formatea salidas para que el daemon `factory worker`, Telegram y Webhooks compartan exactamente el mismo motor.
7. **Extensibilidad Abierta (Metodologias, Validadores y Proveedores No Fijos)**: ningun componente del nucleo (`core/`) debe cerrar el sistema a una lista fija de metodologias (`SDD`, `ODD`), validadores o proveedores (`agy`, `opencode`). Toda nueva capacidad de ejecucion, validacion o flujo debe enchufarse a traves de puertos (`ports/`), registros o perfiles declarativos de configuracion para que el producto pueda ampliarse continuamente sin reescribir el motor.

---

## 2. Verification Commands
Comandos oficiales de verificacion ejecutados por el subagente constructor en cada ciclo:

- **Unit & Integration Tests (In-Loop TDD)**: `pytest`
  Ejecutado en cada iteracion red-green-refactor sobre los seams publicos.
- **Static / Lint Gate**: `ruff check`
  Ejecutado como barrera de calidad estática.
- **Frontend Unit (web/)**: `npm --prefix web run test`
  Tests unitarios y de integracion frontend (Vitest + Testing Library + MSW).
- **Frontend Static (web/)**: `npm --prefix web run typecheck && npm --prefix web run lint && npm --prefix web run check:tokens`
  Verificacion de tipos TypeScript, ESLint y cumplimiento estricto de tokens de diseno.
- **E2E / Browser UI Tests (Agent Eyes)**: `npm --prefix web run test:e2e`
  Ejecutado al completar features que toquen interfaz de usuario (Playwright: `ariaSnapshot`, 0 overflow horizontal en 375x812/1280x800 y 0 errores de consola).
- **Captura visual local (web/)**: `npm --prefix web run visual:capture -- <spec> --labels=etiqueta[,etiqueta] --project=mobile --project=desktop`
  Limpia y recrea solo `web/test-results/visual/` al inicio (ignorada por Git, sin historial ni subcarpetas), aísla `COMPASS_ARTIFACTS_DIR`/`COMPASS_EVIDENCE_LABELS` y verifica PNG locales con cabecera y dimensiones `375x812`/`1280x800` (1–2 combinaciones por invocación).
