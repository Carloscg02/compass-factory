# Ideas Pospuestas / Diferidas (`deferred.md`)

> **Regla de lectura (O(1) bajo demanda)**: NO cargar este archivo en sesiones rutinarias. Consultar **únicamente** cuando el usuario pida explícitamente retomar o evaluar alguna idea archivada/pospuesta.

---

## 1. Holdout Scenarios (Pruebas Externas Invisibles al Builder)
- **Origen**: Exploración de *Verification Engineering* previa a la Spec 11 (2026-12-05; referencias StrongDM Software Factory / Addy Osmani).
- **Qué es**: Mantener una carpeta de escenarios de aceptación críticos **fuera del repositorio** (`holdout_dir` + `holdout_cmd` en `factory.yaml`, nunca montada durante `build` en `DockerAgentRunner`) ejecutada solo durante `check`/`verify` con feedback conductual saneado, para impedir que el Builder haga *overfitting* leyendo los tests del repo.
- **Por qué se pospone**: Requiere mantenimiento humano paralelo de tests fuera del Git del proyecto. Solo compensa en proyectos críticos de alto impacto o cuando se quiera operar `auto_merge_low_risk: true` con muy alta autonomía.
- **Cuándo retomarlo**: Cuando exista al menos un repositorio real de negocio crítico en producción operado por `compass-factory` donde los tests in-repo + Anti-Gaming + Auditor 4R no basten.

## 2. Checks Condicionales al Riesgo y Políticas de Bloqueo Estricto (`high_risk_checks` / `tampering_policy: block`)
- **Origen**: Diseño exploratorio de la Spec 11 (2026-12-05).
- **Qué es**: Añadir `high_risk_checks` declarativos (p. ej. *mutation testing* acotado al diff como `mutmut` solo en cambios `HIGH_RISK`, o *property-based testing* pesado) y un modo estricto `tampering_policy: block` con escape hatch `--allow-check-edits`. *(Nota: `extra_checks` ya se entregó en Spec 29 y la protección dirigida de controles obligatorios se sigue como incremento **C** en `3.5`.)*
- **Por qué se pospone**: Evitar sobreingeniería y perillas de configuración prematuras antes de observar patrones reales de fallo en proyectos externos (Spec 12).
- **Cuándo retomarlo**: Si tras varias semanas de *dogfooding* en repos reales se detectan regresiones recurrentes que `test_cmd` + `lint_cmd` + `e2e_cmd` + Anti-Gaming (`HIGH_RISK`) + Auditor no atrapen.

---

## 3. Fábrica Reactiva en Modo Borrador y Conexión con Agentes Persistentes Externos (Fase 5)
- **Parte hecha**: la puerta MCP está en la [spec 63](../../specs/63-conector-mcp/spec.md). Siguen pospuestos los triggers reactivos.
- **Origen**: Revisión estratégica de agentes persistentes (*always-on*: OpenAI Dots, Meta Muse, xAI Grok Bot) y mantenimiento autónomo reactivo (2026-12-14).
- **Qué es**: Evolucionar la fábrica desde ejecución puramente bajo demanda hacia **triggers reactivos ligeros** (logs/errores de VPS, GitHub Issues, dependencias) que ejecuten `Discovery`/diagnóstico en solo lectura y dejen propuestas listas en `Backlog`/`Atención`, junto a una **puerta de entrada estándar (webhook / MCP)** para que cualquier agente persistente externo (Dots, Muse, Grok Bot, Slack) pueda encolar trabajo en borrador sin acoplar el motor a sus plataformas cerradas ni saltarse `RiskGate`/pruebas.
- **Por qué se pospone**: Primero hay que cerrar verificación por criterio, contexto operativo, `factory retry`, calibración `WOULD_AUTO_MERGE` y `factory bench` (Bloques 2–4). Añadir entrada reactiva antes de blindar la autonomía solo multiplicaría ruido en el móvil.
- **Cuándo retomarlo**: Cuando los Bloques 2–4 estén estables en producción con baja tasa de intervención humana y se quiera pasar a mantenimiento continuo semi-autónomo (Fase 5).

---

## 4. Validación comercial y primer encargo de pago
- **Estado**: en pausa por decisión registrada en [`ejecucion-bloques-3-4.md`](ejecucion-bloques-3-4.md) (las entradas `phase-validacion-comercial` y `validar-primer-encargo` quedan `[ARCHIVED]` en [`docs/brain/backlog.md`](backlog.md)).
- **Cuándo retomarlo**: cuando los Bloques 3 y 4 estén estabilizados con entregas reales y se decida abrir un experimento comercial acotado.

---

## 5. Backlog Activo

El backlog comprometido se ha migrado al formato canónico en **[`docs/brain/backlog.md`](backlog.md)** (compatible con `factory backlog import`/`export` y el espacio **Backlog** de la PWA `kband`).
