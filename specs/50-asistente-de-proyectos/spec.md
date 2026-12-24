# Spec 50 · El chat sabe cómo van los proyectos

Base: rama `claude/42-chat-en-vps` con `origin/master` (`a75c727`).

## Problema
El chat lee código y fichas, pero no sabe qué hace la fábrica. Preguntas como «¿cómo va todo?», «¿por qué falló esta tarea?» o «¿qué hago ahora?» acaban en una respuesta inventada o en «no lo sé».

## Solución
- Con cada mensaje, kband prepara un **estado breve**: lo que espera una decisión, lo que se detuvo y por qué, lo que está en curso o en cola, lo último terminado, las llamadas que quedan y las siguientes fichas del backlog. El agente lo recibe solo si es nuevo para él.
- Desde una tarea, **Preguntar en el chat** abre un hilo que además conoce su historial, el motivo del fallo, los hallazgos abiertos, cómo recuperarla y sus cambios.
- El hilo nuevo ofrece las tres preguntas habituales con un toque, y los enlaces a tareas y fichas de una respuesta se abren dentro de kband.

El estado es texto calculado por kband, sin gastar llamadas ni pedir al modelo que use herramientas: sirve igual para uno pequeño. El agente sigue sin poder lanzar, aprobar ni cambiar nada.

## Criterios (binarios, observables)

- **CA-1** · En un hilo cualquiera, el agente recibe el estado de todos los proyectos junto al primer mensaje: decisiones pendientes con sus opciones, tareas detenidas con su motivo, en curso, en cola, terminadas, llamadas restantes y fichas abiertas por prioridad, con sus requisitos hechos o pendientes. Vehículo: `new-seam-test`.
- **CA-2** · Si nada ha cambiado, el siguiente mensaje no repite el estado. Si cambió, el agente perdió la sesión o su última respuesta no terminó, lo recibe de nuevo. Vehículo: `new-seam-test`.
- **CA-3** · El estado cabe en 7.500 caracteres, instrucciones incluidas, con cualquier cantidad de tareas, fichas y textos largos, y dice cuánto se ha dejado fuera. Las decisiones pendientes entran antes que lo demás. Vehículo: `new-seam-test`.
- **CA-4** · «Terminada» nunca se presenta como fusionada ni desplegada. Una tarea apartada no se cuenta como fallo pendiente. Un saldo que no se conoce se dice, no se estima. Vehículo: `new-seam-test`.
- **CA-5** · Un hilo abierto desde una tarea recibe además su encargo, etapas, error, hallazgos abiertos, recuperación recomendada y cambios, siempre los de ese momento. Vehículo: `new-seam-test`.
- **CA-6** · Si el estado no se puede preparar, el mensaje se envía igual y se dice que falta. El navegador no puede escribir el estado. Vehículo: `new-seam-test`.
- **CA-7** · El hilo muestra cuándo leyó el agente el estado. Ni su texto ni los cambios de la tarea se guardan en `chat.db`. Vehículo: `new-seam-test`.
- **CA-8** · Un `chat.db` de la spec 42 se abre sin perder nada, y kband nuevo funciona con el servicio de chat anterior, solo que sin estado. Vehículo: `new-seam-test`.
- **CA-9** · Una tarea sin hilos ofrece abrir uno; con hilos, seguir el último. Las tres preguntas se envían con un toque. Los enlaces internos de una respuesta navegan dentro de kband y los externos no cambian. Sin desbordes a 375 ni 1280 px, en claro y oscuro. Vehículo: `new-seam-test` y `visual-check`.
- **CA-10** · Con opencode real y datos de ejemplo, las tres preguntas se responden con los datos del estado. Vehículo: `manual-only`.

## Fuera de alcance
Lanzar, aprobar o reintentar desde el chat; estado de despliegues; avisar sin que se pregunte; que el agente consulte kband por su cuenta con herramientas.

## Registro de Cobertura Pendiente
- Un modelo flojo puede interpretar mal el estado. Los enlaces llevan al dato original.
- El estado incluye títulos y errores de todos los proyectos, aunque el hilo sea sobre uno: los verá el proveedor del agente elegido.
