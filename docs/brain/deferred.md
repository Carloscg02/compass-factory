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

## 5. Optimizaciones futuras del CI en VPS (PAYG 4 OCPU, tmpfs, worksteal y top tests lentos)
- **Origen**: Cierre de la Spec 96 (`bl-b1fde58679`, 2027-01-02). Tras bajar la suite en VPS de `868.32 s` (serie `1.0` CPU) a `545.40 s` (`1.5` CPU, `-n 2 --dist loadfile`), quedan cuatro palancas independientes para explorar si la espera de `~9 min` vuelve a molestar.
- **Palancas identificadas**:
  1. **Comprobar cuota PAYG de Oracle (4 OCPU / 24 GB vs 2 OCPU / 12 GB)**: la política pública Always Free cambió en junio de 2026 a `1.500` OCPU-h / `9.000` GB-h al mes (`2` OCPU / `12` GB 24/7), pero algunas cuentas PAYG podrían conservar `3.000` OCPU-h / `18.000` GB-h (`4` OCPU / `24` GB). Antes de probar más de `2` OCPU, configurar una alerta de presupuesto de `1 €` en *Billing → Budgets*.
  2. **`tmpfs` / RAM para `tmp_path` de pytest**: reducir latencia de E/S en pruebas que crean cientos de repositorios Git temporales dentro del contenedor efímero (con 12 GB de RAM disponibles).
  3. **`--dist worksteal`**: probar si el robo de trabajo equilibra mejor el final de la cola que `--dist loadfile` en los dos workers.
  4. **Perfilar los tests más lentos (`pytest --durations=25`)**: reutilizar una plantilla `git` inicializada en vez de ejecutar `git init` repetidamente y recortar `sleep` / subprocesos innecesarios. Inventario actual (`156` archivos, `73.478` líneas, `1.705` `def test_`): principales focos en `test_human_approval_merge.py` (2.973 líneas, 23 `subprocess`, 22 `git`), `test_backlog_store_and_service.py` (2.453 líneas, 21 `git`), `test_verify_image.py` (1.537 líneas, 26 `subprocess`, 7 `sleep`), `test_deploy_workflow_and_scripts.py` (1.232 líneas, 55 `subprocess`) y `test_discovery_service.py` (1.080 líneas, 15 `subprocess`, 18 `git`).
- **Cuándo retomarlo**: Cuando la espera de `verify` (`~9 min`) sea un cuello de botella real en el flujo diario o tras verificar la cuota exacta de la cuenta Oracle PAYG.

---

## 6. Backlog Activo

El backlog comprometido se ha migrado al formato canónico en **[`docs/brain/backlog.md`](backlog.md)** (compatible con `factory backlog import`/`export` y el espacio **Backlog** de la PWA `kband`).
