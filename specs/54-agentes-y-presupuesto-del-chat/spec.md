# Spec 54 · Elegir agente, y que el chat cuente en el presupuesto

Base: rama `claude/53-adjuntar-capturas`.

## Problema
El chat solo tiene opencode con modelos gratuitos. Conectar un agente de pago hoy gastaría sin límite: el presupuesto de llamadas (3.5b) no ve el chat.

## Solución
Codex y Claude quedan preparados en la misma jaula. Aparecen para elegir cuando la persona los instala y entra en su cuenta. Cada mensaje a un agente de pago gasta una llamada del presupuesto mensual, con una parte propia para el chat.

## Criterios (binarios, observables)

- **CA-1** · Un mensaje a un agente de pago reserva una llamada **antes** de que el agente reciba nada. Cuenta en el total mensual de la 3.5b y en `budget.chat_calls`, el tope del chat. Vehículo: `new-seam-test`.
- **CA-2** · `budget.chat_calls` vale 0 mientras no se configure: sin decisión de la persona, ningún agente de pago contesta. Solo se lee de la configuración global. Vehículo: `new-seam-test`.
- **CA-3** · Repetir un envío no gasta otra llamada. Uno que el chat rechaza sin preguntar al agente, tampoco. Ante la duda, se cuenta. Vehículo: `new-seam-test`.
- **CA-4** · El servicio de chat no pregunta a un agente de pago sin una reserva de kband. El navegador no puede inventarla. Vehículo: `new-seam-test`.
- **CA-5** · Los modelos gratuitos de opencode no gastan. Si opencode tiene una cuenta (`opencode auth login`) o un proveedor puesto en su configuración, cuenta como de pago; si no, se limita a su proveedor gratuito. Vehículo: `new-seam-test`.
- **CA-6** · Un agente solo se ofrece si está instalado y con la cuenta puesta. Codex y Claude arrancan en la jaula en su modo de solo lectura y sin obedecer la configuración del repositorio. Vehículo: `new-seam-test` y `existing-command`, ensayo sin cuenta.
- **CA-7** · Al elegir un agente de pago se ve cuánto queda este mes. Sin saldo no se envía y se dice por qué. Se ve bien a 375 y 1280 px, en claro y oscuro. Vehículo: `visual-check`.
- **CA-8** · Una respuesta real de Codex y de Claude. Vehículo: `manual-only`: necesita la cuenta de la persona.

## Fuera de alcance
Elegir el modelo desde el móvil; límite por tokens o por dinero; agy; la puerta de modelos (ADR 0004, 2.5).

## Registro de Cobertura Pendiente
- Ningún agente de pago ha contestado: falta la cuenta.
- Una cuenta de la consola de opencode (`opencode console login`), puesta a mano en la carpeta del agente, no se detecta y no contaría. Ningún paso documentado la usa.
- El paquete para ARM se descarga con las órdenes de `deploy/README.md`, pero no se ha ejecutado en un servidor ARM. Tampoco se ha medido su memoria.
- Codex conserva un registro técnico propio que puede guardar restos de un hilo borrado hasta que lo recicla.
- La cuenta queda en la carpeta del agente, que él puede leer y tiene salida a Internet. Conviene una clave con tope de gasto.
- Las [condiciones de Anthropic](https://code.claude.com/docs/en/legal-and-compliance) piden clave de API a quien construye su propia aplicación con el Agent SDK. Por eso Claude solo admite clave, no la suscripción.
