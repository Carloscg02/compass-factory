# Spec 55 · Conectar tus agentes desde el móvil

Base: rama `claude/54-agentes-y-presupuesto`, ya en `master`.

## Problema
Elegir otro agente exige entrar por SSH para dar la cuenta. Claude solo admite una clave de API, que se paga aparte, y Antigravity no está. La persona ya paga esas suscripciones y quiere usarlas como en la fábrica: conectarlas una vez.

## Solución
kband enseña qué agentes hay instalados y deja conectar cada uno con su cuenta desde el navegador: abrir un enlace del proveedor y, si lo pide, pegar un código. Claude pasa a ser el programa oficial, sin modificar, con la suscripción. Se añade Antigravity.

## Criterios (binarios, observables)

- **CA-1** · Desde Chat se ve qué agentes están instalados y cuáles conectados. Conectar enseña el enlace del proveedor y el código, o pide el que da el proveedor, y dice si ha salido bien. Vehículo: `new-seam-test`.
- **CA-2** · Solo se enseñan enlaces del proveedor de ese agente. Lo demás que escriba el programa no sale del servidor ni queda en los registros. Vehículo: `new-seam-test`.
- **CA-3** · Un intento se puede cancelar, caduca solo y no deja procesos. Empezar otro sustituye al anterior. Vehículo: `new-seam-test`.
- **CA-4** · Desconectar borra la cuenta del servidor. Los hilos se conservan. Vehículo: `new-seam-test`.
- **CA-5** · Claude contesta con el programa oficial, solo con herramientas de lectura: conversación seguida, imágenes, detener y borrar. Vehículo: `new-seam-test` y ensayo con el programa real y una API simulada.
- **CA-6** · Antigravity contesta en la jaula sin escribir, sin terminal y sin ejecutar lo que configure el repositorio. Vehículo: `new-seam-test` y ensayo con el programa real.
- **CA-7** · La cuenta del chat es suya: no usa ni toca la de la fábrica. Vehículo: `new-seam-test`.
- **CA-8** · Se ve y se usa bien a 375 y 1280 px, en claro y oscuro. Vehículo: `visual-check`.
- **CA-9** · Conectar cada cuenta de verdad y recibir una respuesta en el VPS. Vehículo: `manual-only`: necesita la cuenta de la persona.

## Fuera de alcance
Elegir el modelo desde el móvil; varias cuentas por agente; subir `budget.chat_calls` desde la web; editar código.

## Condiciones de los proveedores
- **Antigravity** permite usar el programa sin modificar desde otra interfaz mediante ACP ([condiciones](https://antigravity.google/terms), apartado 6). No permite usar su credencial fuera del programa ni compartirla.
- **Claude** permite entrar con la suscripción en el programa sin modificar, para uso normal e individual ([condiciones](https://code.claude.com/docs/en/legal-and-compliance)). Quien ofrezca kband a otras personas debe usar claves de API.
