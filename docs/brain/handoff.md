# Handoff — `compass-factory`

## Ficha 3.2a · Spec 33 (cerrada en rama, pendiente de aprobación de fusión)
- [Spec 33](../../specs/33-vinculo-discovery-tarea-backlog/spec.md) implementada, verificada y re-auditada (`VERDICT: APPROVED`) en `codex/33-vinculo-discovery` (sobre `1b0f7e1`, 0 solapamientos con `master` en `83d78d1`). **Sin fusionar, sin push y sin desplegar.**
- Resueltos los 4 controles de [relevo](../../specs/33-vinculo-discovery-tarea-backlog/relevo.md) (Fase, Poda, Dos vías, Móvil `375px`) y el `[MAJOR]` de auditoría R1 (`start_discovery_from_item`/`BacklogDetail` sobre sesión `CONFIRMED`), más `[MINOR]` #2–#7 y `[NIT]` #8–#12.
- Pruebas finales: `.venv/bin/pytest` (`768 passed`), `.venv/bin/ruff check` OK, Vitest (`114 passed`), `typecheck`/`lint`/`check:tokens` (`0` violaciones), Playwright E2E (`89 passed, 1 skipped`), `compass check` OK ([`tasks.md`](../../specs/33-vinculo-discovery-tarea-backlog/tasks.md)).
- Mantener el despliegue de 3.2a y la ejecución de `factory backlog repair-link --apply` en producción como decisiones separadas tras aprobar la fusión.

## Estado previo · 3.2 (Spec 32)
- La corrección de despliegue de 3.2 se integró en `master` como `83d78d1` (PR 8). No relanzar `task-b78432e682` ni crear otra tarea para 3.2.
- En producción la ficha se importó como `DONE` y la sesión `CONFIRMED` conserva la referencia al intento histórico `FAILED`; no se modificaron datos reales durante el desarrollo de Spec 33.

## Decisiones para los bloques 3 y 4 · 22 de diciembre de 2026
- El [backlog](backlog.md) recoge trabajo pendiente. El operador debe aprobar expresamente la fusión de cada automejora de Factory o Harness.
- [Orden de estabilización](ejecucion-bloques-3-4.md): **3.2a** lista para revisión/fusión → seguir con **3.1 → 3.5b → 3.2b → 3.2c → 4.1 → 3.3 → 3.3b**.
- El corte de 400 líneas sigue vigente (**3.6**, **3.7**, **3.9b**). Cerrar con los ensayos reproducibles de **3.10** y **4.3–4.4**.

## Monetización · Próxima sesión de investigación
- Retomar por `docs/brain/comercio-ia.private.md` (local) y `investigar-comercio-asistentes` en el [backlog](backlog.md). Sin compra, contactos ni proyecto aprobados.
