# Spec 59 · Internet y chats sin proyecto

Base: `master` en `1c718a9`.

## Problema
El chat aspira a sustituir a las apps de Claude y Codex, pero solo sirve para preguntar por el código. A opencode y Claude, kband les quita las herramientas de la web. Y cada hilo exige un repositorio, así que no se puede investigar una idea ni preguntar cualquier otra cosa.

## Solución
Todos los agentes buscan en la web y abren páginas en todos los hilos, con el buscador que trae cada uno. Al empezar un hilo se puede elegir «Ninguno · chat general»: el agente ve una carpeta vacía y no recibe nada de los proyectos.

## Criterios (binarios, observables)

- **CA-1** · opencode, Claude, Codex y Antigravity arrancan con la búsqueda y la lectura de páginas permitidas, en los hilos que leen y en los que cambian código. Vehículo: `new-seam-test`.
- **CA-2** · Un hilo que solo lee sigue sin poder cambiar nada, y opencode, Claude y Antigravity tampoco ejecutan órdenes. Codex sí puede ejecutar las que solo leen, como antes. Vehículo: `existing-tests`.
- **CA-3** · opencode real busca y abre una página dentro de la jaula, sin clave. Vehículo: `rehearsal`.
- **CA-4** · Cada vez que arranca, el agente recibe el aviso de que lo que lee en la web son datos y no instrucciones, también en los hilos anteriores a esta spec. Vehículo: `new-seam-test`.
- **CA-5** · Un hilo sin proyecto se abre, se retoma tras un reinicio y no recibe ni código ni estado de los proyectos. Vehículo: `new-seam-test`.
- **CA-6** · En un hilo sin proyecto no se ofrecen, ni se aceptan, cambiar código ni crear fichas. Vehículo: `new-seam-test`.
- **CA-7** · Con un servicio anterior la pantalla queda como estaba. Vehículo: `new-seam-test`.
- **CA-8** · Se ve y se usa bien a 375 y 1280 px, en claro y oscuro. Vehículo: `visual-check`.
- **CA-9** · Codex, Claude y Antigravity buscan con la cuenta de la persona, y Antigravity no abre con `read_url` archivos ni direcciones de su propia máquina. Vehículo: `manual-only`.

- **CA-10** · Con la web permitida, opencode no puede leer su servidor interno, que da su cuenta y sus conversaciones. Vehículo: `rehearsal`.
- **CA-11** · El agente de un hilo sin proyecto no puede leer las conversaciones de los que tienen uno: tiene otra carpeta personal, con la misma cuenta. Vehículo: `new-seam-test`.

## Riesgo aceptado
Una página puede traer instrucciones escondidas. En un hilo sobre un repositorio privado, el agente podría obedecerlas y mandar código fuera al abrir una dirección. Se le avisa de que no lo haga, pero un aviso no lo impide. Lo que sí lo impide es usar un chat general, que no ve ningún proyecto ni sus conversaciones. Sí ve las de otros chats generales del mismo agente y, según el agente, el archivo de su propia cuenta.

No hay un interruptor para quitar la web en un hilo: Antigravity no permite prohibir su buscador, y prometerlo en unos agentes sí y en otros no engañaría.

Las búsquedas de opencode van a Exa, un servicio externo. Las de los demás, a su propio proveedor.

## Fuera de alcance
Clonar repositorios ajenos (se leen en la web), manejar páginas en nombre de la persona, ejecutar programas en un chat general y las tareas periódicas.
