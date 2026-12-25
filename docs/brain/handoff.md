# Handoff — `compass-factory`

## Estabilización de la cola · 3.2c
- [Spec 38](../../specs/38-freno-bucles-revision/spec.md) en `claude/38-freno-bucles-revision`, desde `a75c727`. [Freno de revisión](modules/review-breaker.md) y [guía de decisión](../../specs/38-freno-bucles-revision/guia.md). Candidata local, pendiente de aprobación para fusionar y desplegar.
- 4.1 ([Spec 39](../../specs/39-factory-bench-casos-reales/spec.md), [banco](modules/factory-bench.md)) en `claude/39-factory-bench`, sobre la 38. Candidata local.
- 3.3 ([Spec 43](../../specs/43-contrato-de-encargo/spec.md), [contrato](modules/order-contract.md), [guía](../../specs/43-contrato-de-encargo/guia.md)) en `claude/43-contrato-de-encargo`, sobre la 39. Rehecha con un contrato estructurado que se confirma en kband. **No fusionar** antes de la auditoría externa. Estado en sus [tareas](../../specs/43-contrato-de-encargo/tasks.md).
- 3.2b ([Spec 37](../../specs/37-hallazgos-auditoria-verificables/spec.md), [informes](modules/audit-findings.md)) fusionada y desplegada en `a75c727`.
- [Spec 36](../../specs/36-presupuesto-por-encargo/spec.md) añade [reservas de llamadas](modules/call-budget.md). Antes de lanzar tareas autónomas, comprobar la revisión servida y los límites globales del operador. Sin topes el worker se detiene antes de invocar al agente. La [guía](../../specs/36-presupuesto-por-encargo/guia.md) incluye un ejemplo sin aplicar a producción.
- 3.2a y 3.2d desplegadas en `d333df4`. Importación automática de 45 fichas sin conflictos, PWA móvil y escritorio comprobadas.
- [Spec 35](../../specs/35-telemetria-entrega/spec.md) añade [medición local](modules/delivery-telemetry.md). Ensayo de 3.2 sobre copia aislada. El rescate externo solo se anotó en la copia. 3.1 desplegada en `a51637d` con 45 fichas, sin conflictos y con revisión pública y PWA verificadas. No usar costes desconocidos como saldo disponible.
- 3.2 se desplegó en `83d78d1`. No relanzar `task-b78432e682`. Su ficha `bl-bc4c65e8f2` consta como DONE y la sesión `disc-e4255c0e` conserva la relación con el intento FAILED. Usar primero `factory backlog repair-link` en seco. Reparar con `--apply` solo tras aprobación específica.

## Chat con agentes · Specs 40 y 41
- [Módulo](modules/chat.md) y [ADR 0004](decisions/0004-agent-chat-and-model-gateway.md). Integrarlo no lo activa: sin configurar, kband no muestra el Chat. Siguiente paso: instalar el servicio en el VPS y probarlo en un iPhone, con permiso del operador. Lanzar desde un hilo (fase C) espera a la 3.3.

## Decisiones para los bloques 3 y 4 · 22 de diciembre de 2026
- El [backlog](backlog.md) recoge trabajo pendiente. Toda fusión remota, push o despliegue exige aprobación expresa del operador.
- [Orden de estabilización](ejecucion-bloques-3-4.md): 3.2c y 4.1 pendientes de integración. Sigue cerrar **3.3**, de la que dependen 3.3b, 3.4 y 3.5.
- El corte de 400 líneas sigue vigente (**3.6**, **3.7**, **3.9b**). Cerrar con los ensayos reproducibles de **3.10** y **4.3–4.4**.

## Monetización · Próxima sesión de investigación
- Retomar por `docs/brain/comercio-ia.private.md` (local) y `investigar-comercio-asistentes` en el [backlog](backlog.md). Sin compra, contactos ni proyecto aprobados.
