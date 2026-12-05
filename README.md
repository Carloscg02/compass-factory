# Compass Factory

> Orquestador autónomo multi-metodología y multi-modelo para ingeniería asistida por agentes, con aislamiento en `git worktree` / Docker, cola persistente en SQLite WAL, entrega por Pull Request y control remoto vía CLI o Telegram.

## Capacidades Principales

- **Arquitectura Hexagonal + Pipeline Declarativo en YAML**:
  - Perfiles empaquetados en [`src/compass_factory/workflows/`](src/compass_factory/workflows/):
    - [`sdd.yaml`](src/compass_factory/workflows/sdd.yaml): *Spec-Driven Development* completo (`spec -> build -> check -> code_audit -> consolidate -> risk_gate`).
    - [`odd.yaml`](src/compass_factory/workflows/odd.yaml): *Organic-Driven Development* + **RDD (*Receipt-Driven Development*)** proporcional al riesgo con lentes **4R** (`explore -> implement -> verify -> review -> risk_gate`).
    - [`compass-odd.yaml`](src/compass_factory/workflows/compass-odd.yaml): Perfil híbrido ODD + RDD con verificación `compass check` y consolidación del cerebro `docs/brain/handoff.md`.
    - [`odd-no-rdd.yaml`](src/compass_factory/workflows/odd-no-rdd.yaml): Perfil ODD sin etapa de revisión RDD.
- **Aislamiento y Seguridad de Ejecución**:
  - Aislamiento por tarea en `git worktree` (`factory/<task-id>`), guardarraíl `read_only` con snapshots deterministas, `DockerAgentRunner` en contenedores efímeros endurecidos (`docker/Dockerfile.runner`) y `RiskGate` con Draft PR para rutas protegidas o cambios amplios.
- **Enrutamiento Multi-Modelo y Presets**:
  - Roles agnósticos (`spec_writer`, `builder`, `auditor`, `discovery`) combinables entre runners (`agy`, `opencode`, etc.), presets globales/por repo, overrides en `runtime_settings` y métricas comparables por workflow en SQLite (`factory metrics`).
- **Control Remoto y Thin CLI**:
  - Subcomandos CLI (`factory run`, `factory worker`, `factory telegram`, `factory workflows`, `factory metrics`, `factory models`, `factory preset`, `factory decide`, `factory approve`, `factory feedback`, `factory prune`) y bot de Telegram *fail-closed* con sesión de discovery Pre-Spec (`/new`), Puerta Semántica ADR (`/decide`) y botones inline.

## Configuración y Primeros Pasos

1. Copia [`factory.example.yaml`](factory.example.yaml) como `factory.yaml` en tu repositorio o en `~/.config/compass-factory/factory.yaml` (no subas secretos ni tokens al control de versiones; usa variables de entorno o `.env` fuera de Git).
2. Instala en entorno virtual:
   ```bash
   python3 -m venv .venv
   .venv/bin/pip install -e ".[dev]"
   ```
3. Verifica la configuración y perfiles disponibles:
   ```bash
   factory config
   factory workflows
   ```
4. Consulta la memoria y especificaciones del proyecto:
   - [`docs/brain/index.md`](docs/brain/index.md) — Mapa del proyecto, arquitectura ([`architecture.md`](docs/brain/architecture.md)) y módulos.
   - [`docs/PRODUCT_INTENT.md`](docs/PRODUCT_INTENT.md) · [`docs/RESEARCH_NOTES.md`](docs/RESEARCH_NOTES.md) · [`docs/USER_FLOWS.md`](docs/USER_FLOWS.md) — Visión de producto, investigación técnica y flujos operativos.
   - [`specs/`](specs/) — Especificaciones SDD, planes técnicos y tareas verificadas.
   - *(Opcional en entorno local)*: [`docs/PRIVATE_LOCAL.md`](docs/PRIVATE_LOCAL.md) y `guides/` están excluidos de Git mediante `.gitignore` para mantener datos personales y guías de estudio fuera del remoto.
