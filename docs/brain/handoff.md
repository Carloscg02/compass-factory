# Handoff — `compass-factory`

## Estabilización de la cola · 3.2a y 3.2d
- [Spec 33](../../specs/33-vinculo-discovery-tarea-backlog/spec.md) enlaza ficha, sesión y tarea. [Spec 34](../../specs/34-importacion-conserva-ediciones/spec.md) conserva ediciones de kband al importar. El [relevo de Antigravity](../../specs/33-vinculo-discovery-tarea-backlog/relevo.md) describe la entrega local previa a la revisión conjunta.
- Verificar la revisión en `/revision.txt` y contrastar el refresco del backlog con el diario de entrega. Una ficha anterior a la migración conserva sus campos locales en caso de discrepancia y avisa hasta que coincidan.
- 3.2 se desplegó en `83d78d1`. No relanzar `task-b78432e682`. Su ficha `bl-bc4c65e8f2` consta como DONE y la sesión `disc-e4255c0e` conserva la relación con el intento FAILED. Usar primero `factory backlog repair-link` en seco. Reparar con `--apply` solo tras aprobación específica.

## Decisiones para los bloques 3 y 4 · 22 de diciembre de 2026
- El [backlog](backlog.md) recoge trabajo pendiente. Toda fusión remota, push o despliegue exige aprobación expresa del operador.
- [Orden de estabilización](ejecucion-bloques-3-4.md): tras comprobar 3.2a y 3.2d, seguir con **3.1 → 3.5b → 3.2b → 3.2c → 4.1 → 3.3 → 3.3b**.
- El corte de 400 líneas sigue vigente (**3.6**, **3.7**, **3.9b**). Cerrar con los ensayos reproducibles de **3.10** y **4.3–4.4**.

## Monetización · Próxima sesión de investigación
- Retomar por `docs/brain/comercio-ia.private.md` (local) y `investigar-comercio-asistentes` en el [backlog](backlog.md). Sin compra, contactos ni proyecto aprobados.
