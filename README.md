# Compass Factory

> **Estado**: Fase de Intención de Producto (*Product Intent*). Documentación inicial lista para arrancar el diseño técnico con `compass-harness`.

## Qué es este repositorio

**Compass Factory** es la evolución de [`compass-harness`](../compass-harness) hacia una **Software & AI Factory remota** alojada en VPS (Oracle Cloud Always Free), combinada con un **Centro de Control personal** (Telegram / App de vida) que mantiene el contexto global de proyectos, estudios y rutinas.

## Documentación inicial

- [`docs/PRODUCT_INTENT.md`](docs/PRODUCT_INTENT.md) — Visión, alcance, jerarquía de cerebros (`Factory Brain` + `Project Brain`), compatibilidad local/remoto, presupuesto, límites técnicos y preguntas abiertas.
- [`docs/RESEARCH_NOTES.md`](docs/RESEARCH_NOTES.md) — Referencia técnica extraída del modelo **RSC Factory**, estrategia de costes bajos con **DeepSeek / GLM (Gentle AI)**, uso remoto de **Antigravity (`agy`)** y hoja de ruta en 4 fases.

## Cómo retomar el proyecto (Día 1)

Cuando vayas a empezar en 1–2 semanas, abre esta carpeta en Antigravity y sigue estos pasos:

1. **Inicializar Compass en este repo**:
   ```bash
   compass init
   ```
2. **Alinear decisiones de diseño** antes de escribir código:
   - Usa `/grill-me` para resolver las preguntas abiertas al final de `docs/PRODUCT_INTENT.md`.
   - Usa `/plan` (en carril `SDD` de Compass) para especificar la **Fase 1** (`compass run` headless local con `git worktree` + routing de modelos).
