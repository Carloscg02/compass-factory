# AGENTS.md - Router y Politicas de Agente para `compass-factory`

> Enrutador principal de contexto. Lee este archivo al inicio de cada sesion.

---

## 1. Memoria Central del Proyecto
- Consulta siempre [`docs/brain/index.md`](docs/brain/index.md) para el mapa de arquitectura y estado vivo.
- Consulta [`docs/brain/handoff.md`](docs/brain/handoff.md) para retomar el trabajo donde se quedo.

---

## 2. Decisor de Carriles de Ejecucion
- Carril 1: `ANSWER` - Preguntas de orientacion, explicaciones y diseno conceptual sin edicion de ficheros.
- Carril 2: `FTD` (Fix-The-Docs) - Correcciones directas en documentacion, arquitectura o handoff sin codigo de produccion.
- Carril 3: `SDD` (Spec-Driven Development) - Flujo formal en 6 pasos: `spec.md` -> `plan.md` -> `tasks.md` -> `TDD Implementation` (Builder) -> `Independent Audit Gate` (Auditor read-only: `APPROVED` | `REQUEST_CHANGES`) -> `Brain Consolidation & Guide` (Main).

---

## 3. Estrategia de Modelos y Delegacion
- Delegacion en Subagentes Ligeros (`subagent-fast`) - Triada de roles:
  1. Main Agent (Orquestador / Arquitecto / Mentor): Contexto principal y coordinacion.
  2. Builder Subagent (Constructor TDD): Modelo rapido (`flash` / fast tier) para el ciclo RED-GREEN-REFACTOR.
  3. Auditor Subagent (Auditor Adversarial): Estrictamente read-only (`flash` por defecto, `pro` bajo demanda). Reporte por severidad y veredicto formal (`APPROVED` | `REQUEST_CHANGES`).

---

## 4. Catalogo de Skills Instaladas
- [project-architect](.compass/skills/project-architect/SKILL.md): Negociacion de arquitectura y diagnostico de proyecto.
- [sdd-workflow](.compass/skills/sdd-workflow/SKILL.md): Flujo formal de especificacion, Seams y verificacion proporcional.
- [tdd](.compass/skills/tdd/SKILL.md): Ciclo estricto red-green-refactor y testing en seams publicos.
- [mentor-guide](.compass/skills/mentor-guide/SKILL.md): Generacion de guias educativas bajo demanda.
- [ui-design](.compass/skills/ui-design/SKILL.md): Gobernanza de diseno UI/Frontend, entrevista guiada y reglas Anti-Slop.

---

## 5. UI / Frontend Gate (Just-In-Time Design & Agent Eyes)
- Antes de planificar o tocar UI (también en arreglos FTD, SDD y ODD; en portátil, VPS con T3 + Harness o Factory), abre `.compass/skills/ui-design/SKILL.md`, consulta `docs/brain/design.md` y verifica Agent Eyes en `docs/brain/architecture.md`. Al crear o rediseñar una web aplica «Dirección web» incluso si ya existe contrato visual.
- Todo cambio de UI visible exige `visual-check` con captura real: captura 1–2 imágenes selectivas de la vista y estado afectados, inspecciónalas y usa la entrega para mostrar al usuario las imágenes seleccionadas.
- En **Prueba Observada** registra vista, viewport, acción y resultado, separando DOM de observaciones en píxeles. Sin acceso visual declara la revisión pendiente y no des el criterio por cumplido.
- Tokens, `ariaSnapshot` o equivalente, `scrollWidth <= clientWidth` y cero errores de consola se registran aparte: por sí solas nunca acreditan el resultado visual. El consejo de ahorrar contexto limita volcados masivos y capturas gigantes sin desaconsejar las selectivas (ver §5.3 de `ui-design`).
