# Arquitectura de `compass-factory`

## 1. Estilo Arquitectonico
Arquitectura Hexagonal (Puertos y Adaptadores) orientada a **Core Engine / Queue-First + Modo Dual**:
- **Motor Python puro (`compass_factory`)**: `core/`, `ports/` y `adapters/` forman un SDK/motor desacoplado gobernado por la cola persistente en SQLite WAL (`factory.db`).
- **Modo Dual sobre el mismo nucleo**:
  - *One-Shot* (Fase 1 local / CI): `factory run`, `factory resume`, `factory config`, `factory status`.
  - *Daemon / Worker* 24/7 (Fase 2+ en VPS): `factory worker` consumiendo la cola y despertando tareas en `PAUSED_COOLDOWN` al vencer `retry_after`, junto a Telegram y Webhooks de GitHub.
- Dominio puro en el nucleo sin dependencias de I/O o librerias de infraestructura.
- Puertos (interfaces y seams publicos) para conectar logica de negocio y el mundo exterior.
- Adaptadores de entrada (CLI *thin client* `factory`, futuro worker daemon / bot Telegram / webhooks) y salida (persistencia SQLite WAL, runners de agentes CLI/Docker, Git worktrees, GitHub CLI).

### Puertos y Componentes Clave (Fase 1)
- **Dominio (`core/`)**: Maquina de estados SDD (`TaskState`, transiciones y checkpoints), `RiskGate` determinista (reglas por ruta y tamano de diff) y modelos de configuracion.
- **Puertos (`ports/`)**:
  - `AgentRunner`: ejecuta turnos headless (`run(workspace_dir, prompt, timeout_sec) -> RunResult`) con deteccion de cooldown (`429`).
  - `TaskStore`: persistencia transaccional de tareas, pasos, tokens y costes.
  - `WorktreeManager`: gestion de `git worktree` y ramas `factory/<task-id>`.
  - `ConfigLoader`: resolucion en cascada (`factory.yaml` global -> `docs/brain/architecture.md` -> `factory.yaml` por repo).
  - `DeterministicChecker`: ejecucion de `test_command`, `lint_command` y `compass check --path <worktree>`.
- **Adaptadores (`adapters/`)**:
  - CLI `factory` (`cli.py` con Typer/Rich).
  - `SqliteTaskStore` (`factory.db` en modo WAL).
  - `GitWorktreeManager` y `GhPrDelivery`.
  - `AgyCliRunner` (`agy -p --output-format json --dangerously-skip-permissions`) y `OpenCodeCliRunner` (`opencode run --format json --auto`).
  - `CascadeConfigLoader`, `SubprocessChecker` y `DockerChecker`.

### Estructura Objetivo del Repositorio (`src/` layout)
```text
compass-factory/
├── AGENTS.md
├── pyproject.toml                 # Paquete `compass_factory` y script `factory`
├── docs/brain/                    # Memoria viva del proyecto
├── specs/                         # Especificaciones SDD (01, 02, 03...)
├── guides/                        # Guias educativas locales bajo demanda (excluidas en .gitignore)
├── src/
│   └── compass_factory/
│       ├── __init__.py
│       ├── cli.py                 # Adaptador de entrada CLI (`factory`)
│       ├── core/                  # Dominio puro: FSM, RiskGate, modelos, orquestador
│       ├── ports/                 # Protocolos / ABCs de infraestructura
│       └── adapters/              # SQLite WAL, Git worktree, Agy/OpenCode, ConfigLoader
└── tests/                         # Suite TDD sobre seams publicos
```

### Reglas de Codigo
1. **Layout `src/`**: todo el paquete vive en `src/compass_factory/`.
2. **Tipado explicito**: todas las funciones y puertos publicos llevan *type hints* estrictos.
3. **TDD en Seams**: ningun modulo de `core/` o `adapters/` se implementa sin su test previo en `tests/`, usando fakes/temporales reales en disco (`tmp_path`, repos Git reales) y limitando mocks a CLIs externos.
4. **Zero Personal Hardcoding (Open-Source by Design)**: prohibido hardcodear en `src/` o `tests/` rutas de usuario (`/home/<user>`), IPs, nombres de proyectos personales o modelos fijos dentro del dominio (`core/`). Toda configuracion personal entra por `factory.yaml`, `.env` o flags CLI.
5. **Routing Agnostico por Rol (`Role -> Runner + Model`)**: `core/` solo invoca roles abstractos (`spec_writer`, `builder`, `auditor`) resueltos via registro de `AgentRunner` desde `factory.yaml`. En el MVP solo se implementan los adaptadores reales usados por el autor (`AgyCliRunner` y `OpenCodeCliRunner`), dejando trivial anadir otros futuros (`claude -p`, `codex`, APIs directas) sin tocar `core/`.
6. **Thin Client CLI (`cli.py`)**: prohibido alojar logica de negocio, SQL ni orquestacion en `cli.py`. El CLI solo parsea flags, delega en el SDK (`core/` + `adapters/`) y formatea salidas para que el daemon `factory worker`, Telegram y Webhooks compartan exactamente el mismo motor.
7. **Extensibilidad Abierta (Metodologias, Validadores y Proveedores No Fijos)**: ningun componente del nucleo (`core/`) debe cerrar el sistema a una lista fija de metodologias (`SDD`, `ODD`), validadores o proveedores (`agy`, `opencode`). Toda nueva capacidad de ejecucion, validacion o flujo debe enchufarse a traves de puertos (`ports/`), registros o perfiles declarativos de configuracion para que el producto pueda ampliarse continuamente sin reescribir el motor.

---

## 2. Verification Commands
Comandos oficiales de verificacion ejecutados por el subagente constructor en cada ciclo:

- **Unit & Integration Tests (In-Loop TDD)**: `pytest`
  Ejecutado en cada iteracion red-green-refactor sobre los seams publicos.
- **Static / Lint Gate**: `ruff check`
  Ejecutado como barrera de calidad estatica y tipado.
- **Frontend Unit (web/)**: `npm --prefix web run test`
  Tests unitarios y de integracion frontend (Vitest + Testing Library + MSW).
- **Frontend Static (web/)**: `npm --prefix web run typecheck && npm --prefix web run lint && npm --prefix web run check:tokens`
  Verificacion de tipos TypeScript, ESLint y cumplimiento estricto de tokens de diseno.
- **E2E / Browser UI Tests (Agent Eyes)**: `npm --prefix web run test:e2e`
  Ejecutado al completar features que toquen interfaz de usuario (Playwright: `ariaSnapshot`, 0 overflow horizontal en 375x812/1280x800 y 0 errores de consola).
