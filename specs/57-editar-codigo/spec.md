# Spec 57 · Cambiar código desde el chat

Base: `master` en `6283e6b`.

## Problema
Desde el chat un agente lee y opina, pero no hace. Para cambiar una línea hay que abrir otra app o preparar un encargo para la fábrica.

## Solución
La persona da permiso en un hilo. El agente edita y ejecuta órdenes en una copia del repositorio que es solo de ese hilo. La persona ve los cambios en el móvil y decide: van a un PR o se descartan. kband nunca fusiona.

## Criterios (binarios, observables)

- **CA-1** · Sin permiso, un hilo sigue siendo de solo lectura. El permiso se da al empezar o después, y no se recuerda para el hilo siguiente. Vehículo: `new-seam-test`.
- **CA-2** · Con permiso, el agente escribe y ejecuta órdenes en su copia. El repositorio del servidor no cambia: ni archivos, ni ramas, ni historial. Vehículo: `new-seam-test`.
- **CA-3** · La persona ve todos los cambios respecto al punto de partida, también los que el agente haya guardado en un commit u ocultado a git. Leerlos no ejecuta nada de la copia. Vehículo: `new-seam-test`.
- **CA-4** · Al aceptar se abre un PR con exactamente los cambios vistos; si han cambiado mientras tanto, se rechaza. Aceptar otra vez actualiza el mismo PR sin deshacer lo que otros hayan añadido en GitHub. Vehículo: `new-seam-test`.
- **CA-5** · Descartar borra la copia, y el siguiente mensaje empieza con otra al día. Borrar el hilo también la borra. Vehículo: `new-seam-test`.
- **CA-6** · Desde la jaula no se llega a este servidor ni a su red privada: solo a direcciones públicas por los puertos 80 y 443. Vale para todos los agentes, con permiso o sin él. Vehículo: `new-seam-test`.
- **CA-7** · Sin sitio en el disco no empieza ninguna copia, y la respuesta en marcha se detiene diciendo por qué. Vehículo: `new-seam-test`.
- **CA-10** · Lo que un agente deja en su copia o en su carpeta personal no se ejecuta en otro hilo ni sigue en marcha tras la respuesta. Vehículo: `new-seam-test`.
- **CA-8** · Se ve y se usa bien a 375 y 1280 px, en claro y oscuro. Vehículo: `visual-check`.
- **CA-9** · Un PR real desde el VPS con la cuenta de la persona. Vehículo: `manual-only`.

## Riesgo aceptado
Un agente con permiso puede leer su propia cuenta y tiene salida a la web: un repositorio malicioso podría intentar sacarla. Usarlo solo con repositorios de confianza. La pantalla lo dice.

De la copia solo vuelven a la cuenta común los códigos que renueva el programa. No se puede comprobar del todo de quién son, ni en Claude ni en Codex: un agente malicioso podría dejar en su lugar los de otra cuenta, y las conversaciones siguientes, también las de otros repositorios, irían a ella hasta conectar la propia otra vez. No le permite ejecutar nada en otros hilos.

## Fuera de alcance
Fusionar desde kband; pasar la conversación a la fábrica (espera a la 3.3); aceptar solo una parte de los cambios; vista previa de una web en marcha.
