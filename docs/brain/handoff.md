# Handoff — `compass-factory`

## Entrega 1 · Base común del 26 de diciembre de 2026
- Integrados los bloques hasta `451a35e` sobre el chat publicado en `6283e6b`. La consulta `factory budget` conserva la cuenta mensual del chat y el máximo confirmado de cada encargo. Para comprobar qué versión sirve kband, contrastar `/revision.txt` con GitHub y las fichas con el [backlog](backlog.md).
- **3.2c** · El [freno de revisión](modules/review-breaker.md) pausa al segundo rechazo y ofrece [salidas acotadas](../../specs/38-freno-bucles-revision/guia.md).
- **4.1** · El [banco de regresiones](modules/factory-bench.md) compara seis incidentes con `factory bench` sin llamadas a modelos. El riesgo por tamaño sigue pendiente de calibración.
- **3.3** · [Contrato confirmado en kband](modules/order-contract.md) y [guía](../../specs/43-contrato-de-encargo/guia.md). Auditoría externa aprobada tras corregir seis hallazgos. Confirmar congela el encargo y sus topes. Factory y Harness siguen exigiendo aprobación de la revisión exacta para fusionar.
- 3.2b ([Spec 37](../../specs/37-hallazgos-auditoria-verificables/spec.md), [informes](modules/audit-findings.md)) fusionada y desplegada en `a75c727`.
- [Spec 36](../../specs/36-presupuesto-por-encargo/spec.md) añade [reservas de llamadas](modules/call-budget.md). Antes de lanzar tareas autónomas, comprobar la revisión servida y los límites globales del operador. Sin topes el worker se detiene antes de invocar al agente. La [guía](../../specs/36-presupuesto-por-encargo/guia.md) incluye un ejemplo sin aplicar a producción.
- [Spec 35](../../specs/35-telemetria-entrega/spec.md) añade [medición local](modules/delivery-telemetry.md). Ensayo de 3.2 sobre copia aislada. El rescate externo solo se anotó en la copia. 3.1 desplegada en `a51637d` con 45 fichas, sin conflictos y con revisión pública y PWA verificadas. No usar costes desconocidos como saldo disponible.
- 3.2 se desplegó en `83d78d1`. No relanzar `task-b78432e682`. Su ficha `bl-bc4c65e8f2` consta como DONE y la sesión `disc-e4255c0e` conserva la relación con el intento FAILED. Usar primero `factory backlog repair-link` en seco. Reparar con `--apply` solo tras aprobación específica.

## Chat con agentes · Specs 40, 41, 42 y 50 a 57
- [Módulo](modules/chat.md) y [ADR 0004](decisions/0004-agent-chat-and-model-gateway.md). Encendido en el VPS desde el 24 de diciembre de 2026 con `deploy/chat.sh`.
- En `master` desde el 26 de diciembre: [estado de los proyectos](../../specs/50-asistente-de-proyectos/spec.md), [buscar, renombrar y borrar hilos](../../specs/51-gestionar-conversaciones/spec.md), [avisos](../../specs/52-avisos-del-chat/spec.md), [capturas](../../specs/53-adjuntar-capturas/spec.md), [presupuesto](../../specs/54-agentes-y-presupuesto-del-chat/spec.md), [conectar Codex, Claude y Antigravity](../../specs/55-conectar-agentes/spec.md) y [sin tope y con elección de modelo](../../specs/56-sin-limite-y-modelos/spec.md).
- [Cambiar código desde el chat](../../specs/57-editar-codigo/spec.md) integrado en `986e3af` sobre `e77e77d`, incluido el ajuste de Antigravity (58). Auditoría independiente de la integración aprobada. Cada hilo empieza en lectura. El permiso de editar se da por hilo y solo para repositorios de confianza. Revisar el diff antes de proponer un PR. Su fusión requiere otra decisión.
- [Operación del chat](../../deploy/README.md#cambiar-código-desde-el-chat) · La unidad de la 57 eleva la memoria a 2560 MiB y el máximo de tareas del servicio a 512. Instalar el chat por separado antes de activar la PWA. Confirmar la revisión de ambos servicios y registrar el resultado operativo en la guía local.
- Comprobaciones personales pendientes en el móvil: conversación con Antigravity, conectar Codex y Claude y probar los avisos en iPhone. La prueba de PR real de la 57 (CA-9) quedó hecha en el PR 12 de `compass-sandbox`.
- Sigue pendiente lanzar tareas de fábrica desde un hilo. Reutilizar la confirmación del contrato de 3.3 y su presupuesto. El permiso de editar una copia solo afecta a ese hilo.

## Próxima sesión · Bloques 3 y 4
- El [backlog](backlog.md) recoge trabajo pendiente. Toda fusión remota, push o despliegue exige aprobación expresa del operador.
- **3.3b** · [Revisión por cambio y auditoría final](modules/incremental-review.md), [spec 44](../../specs/44-revision-incremental/spec.md). El Auditor recibe solo la corrección cuando es seguro. El alto riesgo y las automejoras exigen una auditoría completa del candidato exacto. Auditoría independiente aprobada a la cuarta ronda. Sin probar aún con agentes reales. Leer su [cobertura pendiente](../../specs/44-revision-incremental/spec.md) antes de la 3.9b.
- **Primera ficha real desde kband** · `task-5a99005c99` ([spec 45](../../specs/45-revision-legible-pwa-threadtab/spec.md)). La fábrica construyó el cambio y falló en `check`: la suite no cabía en los 300 s del VPS y cuatro pruebas del chat exigían `bwrap`, que no está en la imagen de `verify`. Se recuperó a mano. Corregido todo, junto con los cortes por tiempo que se anotaban como `cooldown` ([lectura de límites](modules/worktree-and-agent-runners.md)). Los topes del proyecto viven en el `factory.yaml` del clon del VPS, fuera de Git. Falta que una ficha real llegue sola hasta la aprobación.
- **Lanzar** · Basta una frase ([spec 60](../../specs/60-lanzar-sin-formulario/spec.md)). Falta comprobar con un encargo real que la spec completa bien los huecos.
- Borradores locales apilados sobre `e5d4806` con el contrato anterior. Recuperar por separado 3.5 (`2a0a2da`) y 3.4 (`d10c253`, parcial). Adaptar cada uno sobre la base integrada y auditarlo antes de fusionar.
- El corte de 400 líneas sigue vigente (**3.6**, **3.7**, **3.9b**). Cerrar con los ensayos reproducibles de **3.10** y **4.3–4.4**.

## Monetización · Próxima sesión de investigación
- Retomar por `docs/brain/comercio-ia.private.md` (local) y `investigar-comercio-asistentes` en el [backlog](backlog.md). Sin compra, contactos ni proyecto aprobados.
