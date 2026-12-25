# Contrato del encargo

`core/contract.py` congela lo acordado cuando se encola una tarea. Se guarda en `tasks.contract_json` y ninguna etapa lo modifica. [Spec 43](../../../specs/43-contrato-de-encargo/spec.md) y [guía de uso](../../../specs/43-contrato-de-encargo/guia.md).

- **Una representación.** El bloque `contrato` de una ficha, la respuesta de Discovery y la petición de kband usan los mismos campos cerrados (`parse_terms`, `dump_terms`). Un campo desconocido descarta el bloque entero. El resto del Markdown nunca es un término.
- **Borrador.** `draft_contract` lo calcula desde la ficha o la sesión activa. Discovery no puede quitar prohibiciones ni preguntas de la ficha. Lo que amplía o cambia sale en `notes`.
- **Confirmación.** `POST /api/contracts/preview` devuelve términos, huella (`digest`) y revisión de origen (`source_rev`). `seal` rehace el borrador al lanzar y rechaza con 409 cualquier diferencia. Solo confirma un canal de `CONFIRMING_CHANNELS` (hoy `web`) con una persona. La huella incluye título, términos, presupuesto y entrega.
- **Repetición.** La misma confirmación devuelve la misma tarea, también a la vez o tras un reinicio. Otra distinta da 409.
- **Asistido.** Sin confirmar, la tarea trabaja igual y prepara la PR, con la regla `contract:assisted`, que quita la fusión automática. Aquí entran Telegram, la terminal, las incidencias de GitHub y las tareas anteriores.
- **Ejecutar no es fusionar.** El contrato no tiene campo de fusión. Deciden `auto_merge_low_risk` y la gobernanza. Factory y Harness exigen aprobación de la revisión exacta.
- **Alcance.** `contract:forbidden:<ruta>` manda sobre lo permitido y sobre todo lo demás. `contract:outside-scope:<ruta>` avisa de lo que queda fuera. Los documentos `.md` de `specs/`, `odd/` y `docs/brain/` se permiten salvo prohibición o superficie protegida. Ambas reglas se aplican también sin confirmar.
- **Antes de entregar.** `_recheck_contract` repite las reglas tras sincronizar con la rama principal, en la entrega y al aprobar. Lo que nadie haya aprobado se publica sin fusionar, se nombra y espera. Cada aprobación anota en `step_runs` (`contract_limits`) los límites que la tarea mostraba, y una construcción posterior la deja sin efecto. Que un fallo de entrega los dejara detectados no cuenta como aprobarlos. Compara contra la rama principal recién descargada, así que lo que otros fusionaron no cuenta como de la tarea. Si el Risk Gate se repite después de sincronizar, sí puede nombrar archivos ajenos: pide aprobación de más, nunca de menos.
- **Criterios.** `protect_criteria` conserva los esenciales aunque el plan los omita, cambie o rebaje. Queda un paso `order_contract` con estado `restored`.
- **Contrato efectivo.** `effective_contract` es la única lectura que usan las etapas: el original más lo que una persona añadió después. Hoy solo existe la respuesta a decisiones abiertas. Cada ampliación cambia `revision`, que se guarda en la evidencia (`contract_revision`). Una evidencia de otra revisión queda obsoleta.
- **Decisiones abiertas.** Se preguntan una vez antes del Builder, junto con lo que pregunte el plan. Cuenta solo la respuesta inmediata y con texto.
- **Cambios posteriores.** `order_change` compara la ficha actual con la congelada. Solo informa.

Las versiones de contrato anteriores a la 2 no llegaron a publicarse y se tratan como inexistentes.
