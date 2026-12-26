# 43 · Contrato del encargo y permisos acordados (3.3)

Un encargo llega a la fábrica como texto. La primera versión de esta spec deducía de ese texto qué se podía cambiar y si quedaba algo por decidir. Tres auditorías encontraron formas de escribir una pregunta o una prohibición que el lector no veía. Esta versión separa las dos cosas: **el texto orienta y solo un contrato estructurado, confirmado por una persona, autoriza.**

El alcance de la ficha 3.3 no cambia. Se entrega en dos partes, A y B.

## Criterios · Entrega A

- CA-1 · new-seam-test · Al encolar se congela un contrato versionado con resultado, criterios, decisiones, alcance permitido, prohibiciones, dependencias, presupuesto y destino de entrega. Ninguna etapa lo modifica. El presupuesto, el destino y la fusión automática que se mostraron son un techo: la configuración posterior puede recortarlos, nunca ampliarlos. Uno ilegible o de otra versión no concede nada.
- CA-2 · new-seam-test · Ningún texto libre concede permisos. El contrato sale de un bloque con campos cerrados. Un campo desconocido o un bloque mal escrito descarta el borrador entero, sin otra llamada al modelo.
- CA-3 · new-seam-test · Discovery entrega el borrador en la misma respuesta. La ficha, Telegram, la terminal y una incidencia siguen pudiendo lanzarse sin contrato, como trabajo asistido.
- CA-4 · new-seam-test · Solo kband, con una persona autenticada, confirma. El servidor comprueba lo mostrado contra su huella y contra la revisión de la ficha y de la conversación. Si algo cambió, no lanza nada. Un texto o un agente que se declare confirmado no lo está.
- CA-5 · new-seam-test · Repetir la misma confirmación, a la vez o tras un reinicio, devuelve la misma tarea. Repetirla con otro contenido, aunque traiga la huella anterior, se rechaza. Si la tarea se canceló, reenviarla no lanza nada: relanzar exige confirmar de nuevo.
- CA-6 · new-seam-test · Confirmar el contrato autoriza a ejecutar, no a fusionar. Un encargo sin confirmar ejecuta el pipeline y prepara la PR, y nunca se fusiona solo. Factory y Harness exigen aprobación humana de la revisión exacta aunque el contrato esté confirmado.
- CA-7 · new-seam-test · En SDD y ODD, un plan que omite un criterio esencial, cambia su enunciado, lo hace opcional o rebaja su prueba no altera lo acordado, y queda anotado.
- CA-8 · new-seam-test · Un cambio fuera del alcance o en una ruta prohibida espera a una persona y nombra el archivo, también si aparece al resolver un conflicto antes de entregar. Aceptarlo cuando ya hubo otra aprobación exige decir qué revisión se ha visto, así que repetir la petición anterior no vale. La aprobación cubre el contenido que tenía el archivo, no cualquier contenido posterior. Lo prohibido prevalece sobre lo permitido y sobre las excepciones de `specs/`, `odd/` y `docs/brain/`, que no cubren rutas protegidas.
- CA-9 · new-seam-test · Con una decisión sin responder no se puede confirmar. Si se lanza así, la tarea se detiene una vez antes de construir, exige respuesta y la entrega a las etapas siguientes.
- CA-10 · new-seam-test · Si el planificador declara que necesita una decisión pero no la explica bien, la tarea se detiene antes de construir y se puede retomar con una respuesta.
- CA-11 · new-seam-test · Hay una sola lectura del contrato efectivo: el original más lo que una persona añadió después. Una ampliación no cambia el original y deja sin valor las comprobaciones hechas antes de ella.
- CA-12 · new-seam-test · Si la ficha cambia después de encolar, el diagnóstico y el detalle de la tarea muestran la diferencia. El reintento usa lo congelado.
- CA-13 · visual-check · kband muestra resultado, criterios, decisiones, alcance, presupuesto y entrega en lenguaje llano. Rutas, identificadores y pruebas quedan en un desplegable editable. Sin decisiones pendientes se confirma y lanza con una acción. A 375 y 1280 px.

## Criterios · Entrega B

- CA-14 · new-seam-test · Discovery divide por resultados comprobables. Cada parte cita los criterios que conserva y la fábrica copia su contenido. Si un criterio esencial queda sin parte, no se crea nada y se dice cuál. Discovery puede añadir términos a la ficha. Si cambia o quita alguno, la división se detiene y lo nombra hasta que una persona lo guarde o pida mantenerlo. El `resultado` no cuenta, porque cada parte tiene el suyo.
- CA-15 · new-seam-test · Las partes heredan prohibiciones y decisiones abiertas, y su alcance no supera el del original. Nacen sin confirmar.
- CA-16 · new-seam-test · Cada parte guarda su encargo de origen en un campo que el texto no puede cambiar. La división es atómica, repetirla no duplica partes y no se aplica si la ficha o la conversación cambian a la vez. Repetir un título con otro contenido se rechaza.
- CA-17 · new-seam-test · El informe de entrega suma por origen tareas, llamadas, coste conocido y riesgo más alto, incluye la conversación que lo dividió, y distingue lo que no se conoce y lo que falta por lanzar.

## Decisiones

- **Una sola representación.** El bloque `contrato` de una ficha, la respuesta de Discovery y la petición de kband usan los mismos campos. Viaja dentro del Markdown, sin columnas nuevas para borradores.
- **Borrador no es permiso.** Lo no confirmado puede restringir (alcance, prohibiciones, decisiones abiertas), nunca conceder.
- **Presupuesto y entrega los pone la fábrica.** Salen de la configuración vigente, se muestran y forman parte de la huella, igual que la política de fusión automática. No se editan aquí ni cambian los topes. Más llamadas exigen `factory budget-grant`, y otro destino, un contrato nuevo.
- **Ejecutar y fusionar son permisos distintos.** Confirmar no concede fusión. El contrato solo recuerda si la política la permitía al mostrarlo, para que activarla después no afecte a lo ya confirmado. La política vigente y la gobernanza siguen decidiendo. Activar otra corresponde a la 3.9b.
- **Las prohibiciones de la ficha se mantienen** aunque Discovery las omita, igual que sus preguntas sin responder. Lo demás que cambie el agente se avisa.
- **Aviso, no permiso.** Si el texto parece contener una pregunta, kband lo señala. Ese aviso ni concede ni bloquea.
- **Canales.** La lista de canales que confirman es un dato del dominio. Hoy solo contiene kband.

## Registro de Cobertura Pendiente

- Si una persona confirma sin ver una pregunta escrita en la prosa, la fábrica no lo garantiza. La mitigan el aviso y las preguntas del planificador.
- La confirmación acredita una sesión de kband, no a una persona concreta. Los agentes no reciben el token web. Un agente ejecutado sin contenedor con el mismo usuario del sistema podría alterar la base de datos.
- `Dependencias` se congela y llega a los agentes. La fábrica no comprueba que estén terminadas (3.5c).
- Un flujo que empieza por construir no tiene dónde preguntar. Con decisiones abiertas queda asistido.
- Una prohibición con comodines o absoluta impide confirmar. En un encargo asistido no coincide con ningún archivo, y kband lo señala solo si se abre allí.
- Repetir el Risk Gate después de sincronizar puede pedir aprobación por archivos que fusionaron otros. También se pide otra vez si otros cambian en la rama principal un archivo ya aprobado.
- La primera aprobación de una tarea en un repositorio sin proteger puede no decir qué revisión se vio.
- El techo de lo mostrado cubre las llamadas del encargo, la rama de destino, si hay PR y la fusión automática. El tope mensual, el remoto de Git y `merge_on_human_approval` siguen la configuración vigente.
- Los encargos lanzados sin ver el contrato (Telegram, terminal, incidencias) siguen la configuración vigente y nunca se fusionan solos.
- En un repositorio protegido, si la rama principal avanza y falla la entrega durante la aprobación, solo se puede aprobar sin fusionar. Ya ocurría antes.
- Las aprobaciones de límites caducan al construir otra vez con el rol `builder`. Un flujo propio que construya con otro rol las conservaría.
- La calidad de los contratos que propone un modelo real no está medida.
- La relación entre criterio y prueba ejecutada corresponde a la 3.4.
- Ampliar alcance o presupuesto con la tarea en marcha corresponde a la 3.5. Aquí solo existe la respuesta a una decisión abierta.
