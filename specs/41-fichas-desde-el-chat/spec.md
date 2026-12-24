# Spec 41 · Discutir, crear y actualizar fichas desde el chat (fase B)

Base: Spec 40 (misma rama). Recorridos acordados en `labs/chat/INTEGRACION.md` de la rama `claude/chat-lab`.

## Problema
Una ficha del backlog solo se puede discutir en Discovery, que no muestra avance y admite una conversación por ficha. Lo que se decide en el chat hay que copiarlo a mano al backlog.

## Solución
- En una ficha, **Discutir en el chat** abre un hilo que ya la conoce.
- En cualquier hilo, **Crear ficha**: el agente la redacta con lo hablado, la persona la revisa y guarda.
- En un hilo sobre una ficha, **Actualizar ficha**: el agente propone el texto nuevo, la persona ve qué cambia, lo corrige si quiere y guarda.

El agente propone; solo la persona guarda. El servicio de chat no conoce el backlog: kband le da el texto de la ficha y es quien escribe.

## Criterios (binarios, observables)

- **CA-1** · Un hilo abierto desde una ficha da al agente la ficha, su fase y el contexto vivo del repositorio en el primer mensaje, y otra vez si el agente pierde la sesión. Vehículo: `new-seam-test`.
- **CA-2** · Una ficha puede tener varios hilos y un hilo trata de una ficha como mucho. Discutir una ficha no cambia su estado. Vehículo: `new-seam-test`.
- **CA-3** · Pedir una ficha produce una propuesta con título, resumen, prioridad y detalles. Si el agente no la escribe completa, por formato, corte o cancelación, no hay nada que guardar y se dice. Vehículo: `new-seam-test`.
- **CA-4** · Nada se escribe en el backlog hasta que la persona guarda, y se guarda exactamente lo que ha revisado. Vehículo: `new-seam-test`.
- **CA-5** · Guardar dos veces la misma propuesta, incluso a la vez o tras un corte entre los dos servicios, deja una sola ficha. Vehículo: `new-seam-test`.
- **CA-6** · Si el texto o la prioridad de la ficha cambiaron por otro lado, guardar no los pisa: avisa y muestra la diferencia con lo que hay ahora. Un cambio de estado no cuenta como conflicto. Vehículo: `new-seam-test`.
- **CA-7** · Actualizar una ficha ya lanzada o hecha cambia solo su texto y su prioridad: ni su estado, ni su tarea, ni el encargo en marcha. Importar `backlog.md` después conserva lo guardado. Vehículo: `new-seam-test`.
- **CA-8** · La ficha creada queda enlazada en el hilo y, desde la ficha, se ve ese hilo. Vehículo: `new-seam-test`.
- **CA-9** · Con el chat sin configurar o caído, el backlog funciona igual que antes. Vehículo: `new-seam-test`.
- **CA-10** · Las pantallas nuevas cubren sus estados, no pierden lo editado al fallar un guardado y no desbordan a 375 ni 1280 px, en claro y oscuro. Vehículo: `new-seam-test` y `visual-check`.
- **CA-11** · Con opencode real: discutir una ficha, actualizarla y crear otra. Vehículo: `manual-only`.

## Fuera de alcance
Lanzar desde el hilo y retirar Discovery (C), dividir una fase de una vez (sigue en Discovery; desde el chat se crean de una en una), coste por ficha, escribir `docs/brain/backlog.md`, Telegram, cambiar el estado o borrar fichas desde el chat.

## Registro de Cobertura Pendiente
- El hilo no se entera de que la ficha cambió por otro lado hasta que se pide **Actualizar ficha**, que siempre parte del texto vigente.
- Un modelo flojo puede no respetar el formato de la propuesta. Se avisa y se puede repetir.
- Una ficha que contiene las marcas del formato no se puede actualizar desde el chat; se edita en el backlog.
- El coste de los turnos de un hilo no se suma todavía a su ficha (3.1).
