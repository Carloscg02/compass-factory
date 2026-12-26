# Spec 56 · Chat sin tope de mensajes y con elección de modelo

Base: `master` en `5d91130`.

## Problema
El chat aspira a sustituir a las apps de Claude y Codex. Hoy no contesta con las cuentas de la persona si no se le asignan llamadas al mes, y usa modelos y niveles bajos elegidos para ahorrar. El tope nació para frenar a la fábrica, que gasta sola; en el chat cada mensaje lo escribe la persona y su suscripción ya tiene límite.

## Solución
Sin configurar nada, el chat no tiene tope ni gasta las llamadas de la fábrica. En cada hilo se eligen el modelo y el nivel de razonamiento entre los que anuncia el agente, también a mitad de conversación. Si no se elige, se usan los que el proveedor da por defecto.

## Criterios (binarios, observables)

- **CA-1** · Sin `budget.chat_calls`, un agente con cuenta contesta, no aparece ningún saldo y las llamadas de la fábrica no cambian. Vehículo: `new-seam-test`.
- **CA-2** · Con `budget.chat_calls` mayor que 0, el tope sigue funcionando como hasta ahora. Vehículo: `existing-tests`.
- **CA-3** · Al empezar un hilo se elige modelo y razonamiento entre los que anuncia ese agente, y la respuesta los usa. Vehículo: `new-seam-test`.
- **CA-4** · En un hilo empezado se pueden cambiar: vale desde el mensaje siguiente, conserva la conversación y sobrevive a un reinicio. Vehículo: `new-seam-test`.
- **CA-5** · No se puede elegir nada que el agente no anuncie, ni cambiar por esta vía su modo o sus permisos. Vehículo: `new-seam-test`.
- **CA-6** · Si el modelo elegido deja de existir, el hilo lo dice y se puede elegir otro. Vehículo: `new-seam-test`.
- **CA-7** · Se ve y se usa bien a 375 y 1280 px, en claro y oscuro. Vehículo: `visual-check`.
- **CA-8** · Con las cuentas reales en el VPS. Vehículo: `manual-only`: necesita la cuenta de la persona.

## Fuera de alcance
Editar código y ejecutar órdenes (spec 57); avisar de cuánta cuota queda en cada proveedor.
