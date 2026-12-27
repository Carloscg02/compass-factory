# Spec 61 · Tareas periódicas en el chat

Base: `master` en `6f004bd`. Pedida por el operador: un hilo por tarea y, de momento, solo lectura.

## Problema
kband está encendido todo el día en el VPS, pero el chat solo contesta cuando la persona escribe. No se le puede pedir «cada mañana a las 7, un resumen de…».

## Solución
Un hilo puede repetir su encargo cada hora, cada día, de lunes a viernes o cada semana. A su hora, kband manda el mensaje, el agente arranca, contesta en ese mismo hilo, llega el aviso y se cierra. Entre una vez y otra no queda ningún proceso.

## Criterios (binarios, observables)

- **CA-1** · Al empezar un hilo se elige si se repite y cuándo. El agente no arranca: queda escrito cuándo será la primera vez. (Hasta el 27-12-2026 se hacía en el momento.) Vehículo: `new-seam-test`.
- **CA-2** · A su hora se manda una vez, aunque kband o el servicio se reinicien o la petición se repita. Vehículo: `new-seam-test`.
- **CA-3** · La hora es la de la zona de la persona, también en los cambios de hora. Vehículo: `new-seam-test`.
- **CA-4** · Si estaba apagado, al volver se hace una sola vez, no tantas como faltaron. Si hay otra respuesta en marcha, espera. Vehículo: `new-seam-test`.
- **CA-5** · Cada vez empieza una sesión nueva con la parte reciente del hilo, para que el gasto no crezca. Vehículo: `new-seam-test`.
- **CA-6** · Lleva el estado de los proyectos y respeta el presupuesto, como un mensaje escrito. Vehículo: `new-seam-test`.
- **CA-7** · Si no se puede hacer (sin cuenta, sin presupuesto), queda dicho en el hilo, llega un aviso y se intenta la vez siguiente. Vehículo: `new-seam-test`.
- **CA-13** · El agente sabe siempre que la tarea ya está programada en kband, también la primera vez. Vehículo: `new-seam-test`.
- **CA-14** · Si el agente falla a su hora, se intenta una vez más al minuto y el aviso de fallo llega solo si vuelve a fallar. Vehículo: `new-seam-test`.
- **CA-15** · «Hacerla ahora» la hace una vez sin esperar, con su estado y su reserva, y no cambia la hora siguiente. Vehículo: `new-seam-test`.
- **CA-8** · Se pausa, se cambia y se quita desde el hilo. Al borrar el hilo desaparece. Vehículo: `new-seam-test`.
- **CA-9** · Un hilo que se repite no puede cambiar código, y uno que lo cambia no se puede repetir. Vehículo: `new-seam-test`.
- **CA-10** · Se ve y se usa bien a 375 y 1280 px, en claro y oscuro. Vehículo: `visual-check`.
- **CA-11** · Con un servicio de chat anterior no se ofrece nada y nada falla. Vehículo: `new-seam-test`.
- **CA-12** · opencode real hace una tarea a su hora dentro de la jaula. Vehículo: `rehearsal`.

## Riesgo aceptado
- El agente lee la web sin nadie delante. Valen los límites de la [spec 59](../59-web-y-chats-generales/spec.md): solo lee, y para lo delicado es mejor un chat general.
- Cada vez gasta cuota del agente elegido.
- Si el servicio se reinicia a mitad de una respuesta, esa vez queda a medias y no se repite sola.

## Fuera de alcance
Cambiar código, varias tareas en un hilo, expresiones cron y tareas que se disparen por algo distinto de la hora.
