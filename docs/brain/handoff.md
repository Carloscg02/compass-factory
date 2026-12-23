# Handoff — `compass-factory`

## Estado actual · 3.2a y 3.2d integradas en `master` local (sin push ni despliegue)
- **Relevo completo**: [`specs/33-vinculo-discovery-tarea-backlog/relevo.md`](../../specs/33-vinculo-discovery-tarea-backlog/relevo.md) (con SHAs, verificación y decisiones pendientes).
- **3.2d · [Spec 34](../../specs/34-importacion-conserva-ediciones/spec.md)** (`importacion-conserva-ediciones`): auditada `VERDICT: APPROVED` e integrada en `master` local (`aac9276`, commits `c7316be` + fix menor `4c8b038`). **Sin push a `origin/master` (`83d78d1`) ni despliegue.**
- Añade columnas `import_base_*` (migración idempotente), reconciliación pura de 3 vías (`core/backlog_import.py`) dentro de `BEGIN IMMEDIATE` (con guarda `current.kind == BacklogItemKind.FEATURE` para `parent_id`), y aviso no bloqueante de conflictos en CLI/API/PWA (`BacklogView.tsx`, barra envolvente `375px`).
- Pruebas finales: `.venv/bin/pytest` (`793 passed`), `.venv/bin/ruff check` OK; frontend en `c7316be` sin cambios posteriores: Vitest (`115 passed`), `typecheck`/`lint`/`check:tokens` (`0` violaciones), Playwright E2E (`91 passed, 1 skipped`), `compass check` OK ([`tasks.md`](../../specs/34-importacion-conserva-ediciones/tasks.md)).
- Riesgo en 1.ª importación tras desplegar: toda ficha pre-migración (`import_base_* = NULL`) cuyo `title`/`details_md`/`priority` en SQLite difiera del `backlog.md` conservará `kband` y se listará como conflicto (aviso no bloqueante hasta alinear ambos).

## Estado previo · 3.2 y 3.2a
- `3.2` desplegada en `origin/master` como `83d78d1` (PR 8). No relanzar `task-b78432e682`.
- `3.2a` ([Spec 33](../../specs/33-vinculo-discovery-tarea-backlog/spec.md)) auditada `VERDICT: APPROVED` e integrada en `master` local (`2f15928`, commit `8b8845f`). `factory backlog repair-link --apply` en producción sigue siendo una decisión separada.

## Decisiones para los bloques 3 y 4 · 22 de diciembre de 2026
- El [backlog](backlog.md) recoge trabajo pendiente. Toda fusión remota, push o despliegue exige aprobación expresa del operador.
- [Orden de estabilización](ejecucion-bloques-3-4.md): `3.2a` y `3.2d` integradas en `master` local → seguir con **3.1 → 3.5b → 3.2b → 3.2c → 4.1 → 3.3 → 3.3b**.
- El corte de 400 líneas sigue vigente (**3.6**, **3.7**, **3.9b**). Cerrar con los ensayos reproducibles de **3.10** y **4.3–4.4**.

## Monetización · Próxima sesión de investigación
- Retomar por `docs/brain/comercio-ia.private.md` (local) y `investigar-comercio-asistentes` en el [backlog](backlog.md). Sin compra, contactos ni proyecto aprobados.
