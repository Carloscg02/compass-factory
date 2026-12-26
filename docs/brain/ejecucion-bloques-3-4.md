# Cómo ejecutar y cerrar los bloques 3 y 4

El [backlog](backlog.md) define el alcance y las pruebas de cada ficha. Lee la cabecera de su fase y la ficha elegida. Las rutas `core/`, `adapters/` y `cli.py` parten de `src/compass_factory/`. El resto parte de la raíz. Los números identifican entregas, no números de spec ni posiciones en la PWA.

## Por dónde empezar

**No relanzar 3.2.** Se desplegó con la revisión `83d78d1`. Conservar el intento fallido como rescate asistido. 3.2a y 3.2d se verificaron en `d333df4`. 3.1 se verificó en `a51637d`. La base común incorpora [3.5b](../../specs/36-presupuesto-por-encargo/spec.md), 3.2b, 3.2c, 4.1 y 3.3. La [3.3b](../../specs/44-revision-incremental/tasks.md) está implementada con un hallazgo abierto. Al cerrarla, lo siguiente es el primer piloto acotado desde kband. Antes de usar el worker, comprobar los [topes del operador](../../specs/36-presupuesto-por-encargo/guia.md). La reparación del vínculo histórico requiere una decisión independiente.

**Estabilización antes de usar la cola de la PWA.** Trabajar desde Codex o Antigravity con una sola ficha en curso. Usar registros saneados y proveedores simulados para ensayar gasto y decisiones. El primer piloto desde kband será una ficha acotada con tope explícito, apoyado en lo que 3.3b verifica con proveedores simulados: la parada, reanudación, trazabilidad y auditoría profunda de la revisión final.

| Orden sugerido si hay un solo ejecutor | Resultado que desbloquea el siguiente tramo |
|---|---|
| 3.2 → 3.2a → 3.2d → 3.1 | Aprobación por revisión, ficha vinculada, ediciones conservadas y coste por intento |
| 3.5b → 3.2b → 3.2c | Reserva previa, hallazgos completos y parada recuperable al segundo rechazo |
| 4.1 → 3.3 → 3.3b | Repetición sin inferencia del incidente, alcance acotado y auditoría profunda del conjunto |
| 3.5 → 3.5c | Decisiones recuperables y secuencias opcionales |
| 3.4 → 3.4b → 3.6 → 3.7 | Evidencia por criterio y comparación de políticas sin fusionar por predicción |
| 3.8 → 3.9 → 3.9b → 3.10 | Resultados observados, integración comprobada y ensayo de entrega y recuperación |
| 4.2 → 4.3 → 4.4 | Incidente, mejora supervisada y comparación con presupuesto limitado |

Para adelantar una ficha, comprobar su campo **Requiere**. Por ejemplo, 4.2 puede arrancar tras 3.1 y 4.1. Evitar dos ejecuciones de la misma clave o cambios simultáneos en los mismos archivos. La investigación comercial va por separado.

## Desde kband PWA hoy

1. Verificar que el clon que lee el servidor contiene la revisión del backlog. El [despliegue](../../deploy/README.md) intenta refrescar SQLite tras actualizar el clon. Si falta una ficha, seleccionar el repositorio en **Backlog** y pulsar **Importar backlog.md**. La importación lee el servidor. Un cambio local sin integrar no llega por ese botón. Contrastar la ficha con cualquier brief editado en la PWA antes de refrescar.
2. Abrir la **ficha hija** por número y confirmar su clave, requisitos y tarea o Discovery vinculados. Las fases ya están desglosadas. **Discutir y dividir en Discovery** sobre la fase puede crear más fichas.
3. Si hay una decisión pendiente, usar **Discutir en Discovery** en la hija y confirmar desde la sesión una vez resuelta. Si el encargo ya está acordado, usar **Lanzar a fábrica**. Revisar el [contrato mostrado](../../specs/43-contrato-de-encargo/guia.md), las diferencias con la ficha, los criterios, las prohibiciones, las decisiones, el presupuesto y el destino. Usar **Confirmar y lanzar** para autorizar ese encargo o **Lanzar asistida** si falta información. Solo kband confirma contratos y ninguna de esas acciones aprueba una fusión de Factory o Harness.
4. Elegir `sdd`, preset disponible y Auditor independiente. Activar la pausa tras spec solo si interesa revisar ese diseño antes de construir. Revisar **Depende de**. La PWA sugiere una hermana anterior y solo admite una tarea. Quitar una sugerencia ajena o cancelada. Comprobar todos los requisitos en la base antes de lanzar, incluidos los de otra fase.
5. Revisar el hilo, pruebas, diff, PR y revisión exacta antes de autorizar la fusión. Comprobar en la base que el cambio entró y, cuando corresponda, qué revisión sirve el entorno. Repetir con la siguiente ficha. El [servicio actual](modules/backlog-management.md) puede mostrar `DONE` al recibir `COMPLETED` aunque falte la integración.

**3.5c es trabajo pendiente.** Hasta integrarlo, el orden y los requisitos de estas fichas orientan al operador. No existe un botón para lanzar los dos bloques completos ni el texto **Requiere** bloquea la cola. Aun con secuencias, cada fusión de Factory o Harness necesita autorización individual.

## Desde Codex o Antigravity

Usar este encargo cambiando el número o la clave. En un checkout limpio partir de la base integrada, siguiendo [AGENTS.md](../../AGENTS.md). Si hay trabajo activo en la PWA, continuar allí o acordar el relevo antes de abrir otra rama.

> Ejecuta la ficha 3.5 (`autonomia-excepciones-presupuesto`) de docs/brain/backlog.md. Lee el cerebro, la fase y docs/brain/ejecucion-bloques-3-4.md. Comprueba los requisitos contra la base y busca trabajo previo antes de gastar cuota. Aplica SDD, TDD y auditoría independiente. Resuelve lo verificable dentro del alcance y detente si necesitas una decisión nueva. Deja los resultados, riesgos y revisión candidata para mi aprobación. No fusiones ni despliegues.

Registrar el relevo en el handoff con clave, base, rama o tarea, último check observado y siguiente acción. Si el agente local carece de acceso al servidor, indicar que el estado remoto está sin comprobar. Una ejecución local no crea por sí misma una tarea en SQLite. Tras integrar la rama, contrastar el refresco por clave y evitar relanzar lo entregado.

## Si existe una tarea anterior, especialmente en 3.7

En `FAILED` o `CANCELLED`, examinar el [diagnóstico de recuperación](modules/task-retry.md), el worktree, la base y el coste. La ficha de 3.7 puede seguir ligada a `task-a1859b4dfb` (`bl-2635d0f264`). Actualizar Markdown no modifica el brief ya encolado. Hasta integrar los requisitos de 3.7, dejar esa tarea en reposo.

| Situación al retomar | Acción |
|---|---|
| La tarea sigue activa | Abrir **Ver tarea** y revisar su estado. Evitar una segunda ejecución local o remota. |
| El trabajo es compatible y falta ajustar los criterios | Usar **Reintentar tarea**, volver a la etapa de planificación si está disponible y escribir el cambio en **Nota para el reintento**. Para 3.7 exigir comparación en sombra y cero fusiones por predicción. Confirmar que la planificación recoge los criterios actuales antes de reutilizar evidencia. |
| Se resolvió en Codex o Antigravity | Tras comprobar la corrección integrada, vincular el commit mediante resolución manual de la tarea recuperable. Desmarcar **Limpiar worktree local y rama temporal** si hay trabajo que conservar. Registrar la intervención en el relevo. |
| La base o el alcance son incompatibles | Conservar el trabajo previo y acordar el relevo. No marcar como resuelto sin corrección comprobada ni reintentar solo la entrega. |

## Cierre

- Seguir los [comandos del proyecto](architecture.md#2-verification-commands) y el contrato de [criterios observables](modules/criteria-contract.md). Para interfaz, aplicar la guía de diseño y Playwright. Exigir prueba de éxito y de bloqueo, revisión del Auditor y evidencia vigente. Mantener el comentario de clave al consolidar la ficha en la rama candidata. No marcar otras fichas ni cerrar la fase por conteo.
- **Bloque 3** se cierra con todas sus entregas integradas y el ensayo de 3.10. Diferenciar consumidor simulado, automejora con aprobación y excepción recuperable. La política anterior de 400 líneas sigue siendo efectiva hasta sustituirla y activar la nueva. Una predicción favorable en 3.7 nunca equivale a permiso.
- **Bloque 4** se cierra con todas sus entregas integradas, el incidente reproducido y corregido de 4.3 y el ensayo de coste de 4.4. No hace falta contratar otro plan ni abrir un producto externo. Registrar como desconocido lo que no se pudo medir.
- Al verificar cada cierre, anotar en el cerebro la revisión integrada, los comandos repetibles, los resultados y las limitaciones. Actualizar el estado de la fase conservando su clave. Si falta evidencia, mantenerla abierta con el siguiente paso concreto.
