# Plan Técnico — Spec 24: Contexto Operativo Bajo Demanda (`24-contexto-operativo-bajo-demanda`)

**Spec**: [spec.md](spec.md)  
**Estado**: En ejecución

---

## 1. Alineación Arquitectónica y Puertas de Gobernanza

- **Arquitectura Hexagonal (`docs/brain/architecture.md`)**:
  - **Dominio puro (`core/`)**:
    - `core/models.py`: tipos de valor para niveles de afirmación (`OperationalFactLevel`), frescura (`OperationalFreshness`), incidencias (`OperationalIssueKind`), configuración en cascada (`OperationalContextConfig`, `ProjectOperationalConfig`, `InstallationOperationalFact`, `OperationalProbeConfig`), resultado de resolución (`OperationalSheetRef`, `OperationalFact`, `OperationalIssue`, `OperationalOmission`, `OperationalProbeResult`, `OperationalContextReceipt`, `OperationalContextBundle`), más campos opcionales `FactoryConfig.operational_context` y `VerificationEvidence.operational_context`.
    - `core/operational_context.py`: parser de `docs/brain/operations/index.md` y fichas temáticas compatible con `compass-harness` (Spec 10), selector determinista anti-falsos-positivos, motor epistémico (vigencia por TTL, `EXAMPLE_MISMATCH`, `EXPIRED`, `MISSING`, `CONTRADICTORY`), redactor anti-fugas (`sanitize_operational_text`), formateador presupuestado (`max_chars` / `compact_max_chars`) con trazabilidad de omisiones y serializador compacto de traza para Discovery.
    - `core/verification.py`: serialización/deserialización 100 % retrocompatible de `VerificationEvidence.operational_context` y resumen en `format_pr_evidence_markdown`.
    - `core/discovery.py`: inyección selectiva de contexto operativo en `build_discovery_prompt` y `DiscoveryService` (sondas acotadas a `discovery_probe_timeout_sec <= 10`) más traza en `_synthesize_context_brief`.
    - `core/orchestrator.py`: resolución bajo demanda en etapas de planificación (`spec`/`explore`), implementación (`build`/`implement`) y auditoría limpia (`code_audit`/`review`), preservando `consolidate` limpio, principio `default-PROCEED` de Spec 07, `attempt_counts` sin alteración para `runner="operational_context"`, y retención de `operational_context` tras `_run_command_stage` y `_run_gate_stage`.
  - **Puertos (`ports/`)**:
    - `ports/operational_context.py`: protocolo `OperationalProbePort` para ejecutar sondas de solo lectura declaradas por instalación.
  - **Adaptadores (`adapters/` y `cli.py`)**:
    - `adapters/operational_probe.py`: `SubprocessOperationalProbe` con entorno estrictamente saneado (`build_sanitized_probe_env`), `cwd` neutro en directorio temporal efímero fuera del worktree del candidato, `HOME`/`TMPDIR` neutralizados, `shell=False`, truncado de bytes y redacción anti-fugas.
    - `adapters/config_loader.py`: parseo en cascada de `operational_context` impidiendo en capa de repositorio declarar/sobrescribir `projects`, `facts`, `probes`, `sources` o `discovery_probe_timeout_sec` (`ConfigLoadError`).
    - `cli.py`: cableado de `SubprocessOperationalProbe()` en `_build_orchestrator`, `telegram_command` y `serve_command`.
- **ADR Gate (`docs/brain/decisions/index.md`)**:
  - Revisado contra `0001-initial-architecture.md`, `0002-factory-architecture-and-pipeline.md` y `0003-control-center-pwa-and-multimedia-evidence.md`.
  - Mantiene 0 cambios en el esquema de `factory.db` (usa `verification_evidence_json` y `step_runs` existentes), 0 llamadas LLM extra y separación estricta entre repositorios públicos e información privada de instalación. No requiere ADR nuevo.
- **UI / Frontend Gate**:
  - Esta especificación no crea ni modifica archivos en `web/`. No requiere cambios UI ni Playwright.
- **Zero Personal Hardcoding**:
  - Cero rutas personales reales, IPs ni nombres de repos personales en `src/` o `tests/`. Las pruebas de redacción utilizan únicamente valores sintéticos en `tmp_path`.

---

## 2. Diseño Detallado de Contratos y Flujo

### 2.1. Esquema YAML de `operational_context` (`config_loader.py`)
- **Nivel global (`global_layer=True`)**:
  ```yaml
  operational_context:
    enabled: true
    default_environment: staging
    max_chars: 2400
    compact_max_chars: 1400
    discovery_probe_timeout_sec: 10   # entero estricto en [1, 10]
    projects:
      demo-api:
        repo_path: /srv/repos/demo-api  # opcional; si falta se resuelve por alias o clave
        facts:
          - key: health_url
            value: http://10.20.30.40:8787/api/health
            topic: ci-cd-deploy
            environment: production
            level: observed          # example | declared | observed
            source: install:systemd-unit
            observed_at: "2026-12-14T10:00:00Z"
            ttl: 24h
        probes:
          - id: probe:health-bind
            command: ["python3", "-c", "..."]  # prohibido sh -c / bash -c
            environment: production
            topic: ci-cd-deploy
            fact_key: health_url
            ttl: 12h
            timeout_sec: 5
            max_output_bytes: 4096
            verify_on_resolve: false
  ```
- **Nivel repositorio (`global_layer=False`)**:
  - Permitidos únicamente: `enabled` (solo `false`, o `true` si el global ya era `true`; nunca reactiva si global es `false`), `default_environment`, `max_chars` (entero `> 0` y `<= prev.max_chars`) y `compact_max_chars` (entero `> 0` y `<= prev.compact_max_chars`).
  - Prohibidos con `ConfigLoadError` inmediato: `projects`, `facts`, `probes`, `sources`, `discovery_probe_timeout_sec`, y cualquier clave desconocida.

### 2.2. Resolución Selectiva, Relevancia y Anti-Falsos-Positivos (`core/operational_context.py`)
1. Si `not config.enabled` o no existe `docs/brain/operations/index.md` ni hechos/incidencias relevantes configurados para el proyecto: devolver bundle vacío sin efectos secundarios.
2. **Entorno objetivo**: etiqueta explícita `[env:<nombre>]` en el texto de tarea/brief; si no existe, `config.default_environment`; si tampoco existe, `None` (solo seleccionará fichas `all`/`*`/`todos` o aquellas sin conflicto de entorno si la tarea nombra explícitamente un entorno).
3. **Filtro anti-falsos-positivos para tareas UI**:
   - Extrae y elimina texto entrecomillado (`«...»`, `"..."`, `'...'`, `` `...` ``) antes de extraer tokens de tarea.
   - Si detecta señales UI/presentación (`ui`, `frontend`, `interfaz`, `tipografia`, `copy`, `cabecera`, `componente`, `css`, `tailwind`, `web/`, `.tsx`, `pantalla`, `movil`, `tokens`, etc.) y **ninguna** señal operativa fuerte (`deploy`, `despliegue`, `ci/cd`, `systemd`, `caddy`, `docker`, `vps`, `servidor`, `puerto`, `firewall`, `ssl`, `dns`, `proxy`, `infra`, `production`, `staging`, `migracion`, `rollback`, `daemon`, `endpoint`, `url`, `ssh`, `github actions`, etc.) ni etiqueta `[ops:<tema>]` ni `[env:<entorno>]`, se omite la selección operativa (`irrelevant_ui_task`) y no se ejecuta ninguna sonda.
4. **Lectura confinada de fichas**:
   - Solo se leen archivos `.md` cuyo `resolve()` esté estrictamente dentro de `(workspace_dir / "docs" / "brain" / "operations").resolve()` y cuyo nombre no sea `PRIVATE_LOCAL.md`, `*.private.md` ni `.env*`. Cualquier desvío emite `OperationalIssue(PATH_BLOCKED, ...)`.
5. **Reglas epistémicas**:
   - Comparar por `(environment, key)` los hechos de fichas seleccionadas + hechos de instalación del proyecto coincidente (`repo_path` resuelto o `repo_alias`) + resultado de sonda autorizada (si `probe.id == sheet.authorized_source` y el dato está `MISSING`/`EXPIRED` o `probe.verify_on_resolve`).
   - Emitir alertas tipadas: `EXAMPLE_MISMATCH`, `EXPIRED`, `MISSING`, `CONTRADICTORY`, `PROBE_FAILED`, `PATH_BLOCKED`.
6. **Sanitización y presupuesto**:
   - Pasar cada contenido por `sanitize_operational_text` antes de ensamblar prompts o recibos.
   - Respetar estrictamente `len(formatted) <= max_chars`, priorizando: cabecera, `Changed Since Discovery`, alertas, hechos `observed` vigentes, `declared` y resumen `Omitted:`.

### 2.3. Integración en Discovery y Orquestador
- **Discovery**: `DiscoveryService` inyecta el bloque formateado en `build_discovery_prompt` (usando `discovery_probe_timeout_sec <= 10`) y, al confirmar (`confirm_session`), anexa `---OPERATIONAL_CONTEXT_TRACE---` en `context_brief` solo si `bundle.has_content`.
- **Orquestador (`SddPipelineOrchestrator`)**:
  - Resuelve contexto en etapas `planner` (`is_decision_gate_stage`), `builder` (`not read_only and stage.id != "consolidate"`) y `auditor` (`expects_audit_verdict`).
  - `planner` recibe además deltas frente al trace de Discovery y la instrucción `default-PROCEED` de Spec 07.
  - `auditor` limpio recibe únicamente el bloque operativo vigente/trazabilidad (sin historial de auditorías previas ni conversaciones del builder).
  - `_run_command_stage` y `_run_gate_stage` preservan `prior_evidence.operational_context` al construir o actualizar `VerificationEvidence`.
  - `_execute_stage_loop` y `_fail_task` excluyen `runner == "operational_context"` de `attempt_counts`.

---

## 3. Costuras Públicas de Prueba (*Seams*)
- `tests/test_operational_context_core.py`: motor puro `core/operational_context.py`.
- `tests/test_operational_probe_and_config.py`: `SubprocessOperationalProbe` + frontera global/repo en `CascadeConfigLoader`.
- `tests/test_operational_context_integration.py`: flujo completo Discovery + SDD + ODD + `VerificationEvidence` + retrocompatibilidad.
