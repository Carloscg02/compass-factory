# Spec 51 · Buscar, renombrar y borrar hilos

Base: rama `claude/50-asistente-de-proyectos`.

## Problema
Los hilos se acumulan con el título de su primera frase. No hay forma de encontrar uno antiguo, ponerle un nombre útil ni quitar los que sobran.

## Solución
- **Buscar** por palabras en el título, en la ficha o tarea de la que trata y en lo que se dijo.
- **Renombrar** desde el propio hilo.
- **Borrar**, con confirmación: sus mensajes y también la copia que guarda el agente. Las fichas guardadas desde el hilo siguen en el backlog.

## Criterios (binarios, observables)

- **CA-1** · La búsqueda no distingue mayúsculas ni tildes, encuentra hilos que contienen todas las palabras y muestra el fragmento donde aparecen. No busca en el razonamiento del agente. Vehículo: `new-seam-test`.
- **CA-2** · Buscar no frena una respuesta en curso, y lo que se busca no queda en el registro del servidor. Vehículo: `new-seam-test`.
- **CA-3** · Un nombre nuevo se ve en la lista y en las demás pantallas abiertas, sin cambiar el orden de la lista. Un nombre vacío se rechaza. Vehículo: `new-seam-test`.
- **CA-4** · Borrar quita el hilo, sus mensajes y sus relaciones, sin dejar su texto en `chat.db`, y no toca otros hilos ni fichas. Vehículo: `new-seam-test`.
- **CA-5** · La sesión del agente también se borra, incluida la que un hilo dejó de usar. Si falla, el hilo desaparece igual y se vuelve a intentar al arrancar el servicio. Vehículo: `new-seam-test`.
- **CA-6** · Un hilo que está respondiendo no se borra: se explica que hay que detenerlo antes. Vehículo: `new-seam-test`.
- **CA-7** · Otra pantalla con el hilo abierto dice que ya no existe y deja de reconectar, también si estaba dormida al borrarlo. Vehículo: `new-seam-test`.
- **CA-8** · Tras borrar y reiniciar el servicio, una pantalla dormida se pone al día sin perder mensajes de otros hilos. Vehículo: `new-seam-test`.
- **CA-9** · Todo exige sesión de kband. Vehículo: `new-seam-test`.
- **CA-10** · Buscar, renombrar y borrar se hacen con una mano a 375 px y también a 1280 px, en claro y oscuro, sin desbordes; borrar pide confirmación y dice qué se pierde. Vehículo: `new-seam-test` y `visual-check`.

## Fuera de alcance
Papelera o deshacer; borrar varios a la vez; archivar; carpetas; exportar.

## Registro de Cobertura Pendiente
- opencode marca su espacio como libre, pero sus bytes pueden seguir en su archivo hasta que los reutilice.
- Las copias de seguridad del servidor, si las hay, conservan lo borrado.

## Límites conocidos
- Con un servicio de chat anterior a esta spec, buscar, renombrar y borrar responden con un error en inglés. El orden de despliegue lo evita: primero el servicio.
