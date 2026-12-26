# Handoff — `compass-factory`

## Estabilización de la cola · 3.2b
- [Spec 37](../../specs/37-hallazgos-auditoria-verificables/spec.md) en `codex/37-hallazgos-auditoria`, desde `d972ec7`. [Informes por revisión](modules/audit-findings.md) y [consulta local](../../specs/37-hallazgos-auditoria-verificables/guia.md). Cambio independiente del Hilo en `add36a5`, comprobado a 375 y 1280 px. La candidata queda pendiente de aprobación para fusionar y desplegar.
- Al iniciar la ficha se comprobó en lectura que el worker, la API y Telegram servían `d972ec7` con 3.5b. La cola estaba libre. Sin lanzamientos reales ni cambios de topes.
- [Spec 36](../../specs/36-presupuesto-por-encargo/spec.md) añade [reservas de llamadas](modules/call-budget.md). Antes de lanzar tareas autónomas, comprobar la revisión servida y los límites globales del operador. Sin topes el worker se detiene antes de invocar al agente. La [guía](../../specs/36-presupuesto-por-encargo/guia.md) incluye un ejemplo sin aplicar a producción.
- 3.2a y 3.2d desplegadas en `d333df4`. Importación automática de 45 fichas sin conflictos, PWA móvil y escritorio comprobadas.
- [Spec 35](../../specs/35-telemetria-entrega/spec.md) añade [medición local](modules/delivery-telemetry.md). Ensayo de 3.2 sobre copia aislada. El rescate externo solo se anotó en la copia. 3.1 desplegada en `a51637d` con 45 fichas, sin conflictos y con revisión pública y PWA verificadas. No usar costes desconocidos como saldo disponible.
- 3.2 se desplegó en `83d78d1`. No relanzar `task-b78432e682`. Su ficha `bl-bc4c65e8f2` consta como DONE y la sesión `disc-e4255c0e` conserva la relación con el intento FAILED. Usar primero `factory backlog repair-link` en seco. Reparar con `--apply` solo tras aprobación específica.

## Chat con agentes · Specs 40, 41, 42 y 50 a 57
- [Módulo](modules/chat.md) y [ADR 0004](decisions/0004-agent-chat-and-model-gateway.md). Encendido en el VPS desde el 24 de diciembre de 2026 con `deploy/chat.sh`.
- En `master` desde el 26 de diciembre: [estado de los proyectos](../../specs/50-asistente-de-proyectos/spec.md), [buscar, renombrar y borrar hilos](../../specs/51-gestionar-conversaciones/spec.md), [avisos](../../specs/52-avisos-del-chat/spec.md), [capturas](../../specs/53-adjuntar-capturas/spec.md), [presupuesto](../../specs/54-agentes-y-presupuesto-del-chat/spec.md), [conectar Codex, Claude y Antigravity](../../specs/55-conectar-agentes/spec.md) y [sin tope y con elección de modelo](../../specs/56-sin-limite-y-modelos/spec.md).
- [Cambiar código desde el chat](../../specs/57-editar-codigo/spec.md) (spec 57) en `claude/57-editar-codigo`, **solo en local**: el operador la entregará cuando termine de unificar lo anterior. Antes de instalar, copiar al servidor `deploy/kband-chat.service`: cambia la memoria del servicio de 1,5 a 2,5 GB. Toca lo mínimo de la fábrica: `gh_pr_delivery.state`, el registro de la ruta en `web_api.py` y, en `parseUnifiedDiff.ts` y `DiffFile.tsx`, los nombres con espacios y el aviso de enlaces y ejecutables.
- **Falta la persona**: conectar sus cuentas desde el móvil y probar los avisos en un iPhone.
- Falta también verlo mientras la fábrica trabaja. Lanzar desde un hilo (fase C) espera a la 3.3.
- Si cambia algo del servicio, actualizarlo con `deploy/chat.sh install` antes de desplegar kband.

## Decisiones para los bloques 3 y 4 · 22 de diciembre de 2026
- El [backlog](backlog.md) recoge trabajo pendiente. Toda fusión remota, push o despliegue exige aprobación expresa del operador.
- [Orden de estabilización](ejecucion-bloques-3-4.md): 3.2b pendiente de integración. **3.2c → 4.1 → 3.3 → 3.3b** siguen sin iniciar.
- El corte de 400 líneas sigue vigente (**3.6**, **3.7**, **3.9b**). Cerrar con los ensayos reproducibles de **3.10** y **4.3–4.4**.

## Monetización · Próxima sesión de investigación
- Retomar por `docs/brain/comercio-ia.private.md` (local) y `investigar-comercio-asistentes` en el [backlog](backlog.md). Sin compra, contactos ni proyecto aprobados.
