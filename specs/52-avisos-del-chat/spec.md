# Spec 52 · Avisar en el móvil cuando el chat responde

Base: rama `claude/51-gestionar-conversaciones`.

## Problema
Una respuesta puede tardar. Hoy hay que quedarse mirando o volver a comprobar. Las tareas de la fábrica ya avisan por Telegram; el chat no avisa de ninguna forma.

## Solución
Avisos del sistema (Web Push) en cada dispositivo donde se activen: si una respuesta termina y nadie está mirando ese hilo, llega un aviso que lo abre. Sin aplicación nueva, sin cuentas y sin dependencias añadidas.

## Criterios (binarios, observables)

- **CA-1** · Una respuesta que termina, bien o mal, sin ninguna pantalla visible en su hilo manda un aviso a cada dispositivo activado. Con el hilo a la vista, o si la persona la detuvo, no. Un móvil que pierde la red mientras mira también recibe el aviso. Vehículo: `new-seam-test`.
- **CA-2** · El aviso viaja vacío: ni el título ni la respuesta pasan por Apple, Google o Mozilla. El móvil pide el título a kband con su sesión y, si no puede, enseña un texto general. La respuesta nunca aparece en el aviso. Vehículo: `new-seam-test`.
- **CA-3** · Los envíos van firmados según RFC 8292 y con lo que exige Apple (`TTL`, `Urgency`, firma de menos de un día y no renovada más de una vez por hora). Vehículo: `new-seam-test`.
- **CA-4** · Solo se admiten direcciones de los servicios de avisos conocidos. Un dispositivo que ya no existe se olvida. Un envío que falla o tarda no afecta a la respuesta. Vehículo: `new-seam-test`.
- **CA-5** · Se activa y desactiva por dispositivo. Al activar llega un aviso de prueba. Vehículo: `new-seam-test`.
- **CA-6** · Tocar el aviso abre ese hilo, en la ventana del chat que ya hubiera; otra página de kband no se mueve. Vehículo: `new-seam-test`.
- **CA-7** · Si el permiso está bloqueado, el navegador no sirve o es un iPhone sin kband en la pantalla de inicio, se explica qué hacer. Sin soporte en el servidor no se ofrece nada. Vehículo: `new-seam-test`.
- **CA-8** · Al ocultar kband se cierra el canal en vivo y al volver se recupera sin perder ni repetir nada. Vehículo: `new-seam-test`.
- **CA-9** · Se ve bien a 375 y 1280 px, en claro y oscuro. Vehículo: `visual-check`.
- **CA-10** · Llega un aviso real a un iPhone. Vehículo: `manual-only`, pendiente de la persona.

## Fuera de alcance
Avisos de tareas de la fábrica (Telegram); sonido propio; contador en el icono; avisar de una respuesta cortada por reiniciar el servicio; reenviar tras reiniciarlo un aviso que no salió.

## Registro de Cobertura Pendiente
- Ningún servicio de avisos real se prueba aquí: haría falta un dispositivo y kband publicado.
- Cerrar sesión no desactiva los avisos del dispositivo: sin sesión solo enseña un texto general.
- Si el navegador cambia por su cuenta la dirección del dispositivo, deja de recibir avisos hasta que se activen otra vez.
- La dirección pública de kband va dentro de la firma, como contacto que Apple exige.
