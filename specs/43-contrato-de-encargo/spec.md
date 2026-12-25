# 43 · Contrato del encargo y permisos acordados (3.3)

Un encargo llega a la fábrica como texto. Cada etapa lo interpreta, y hoy basta con que el plan repita un identificador para rebajar un criterio esencial. Esta entrega congela lo acordado al encolar y lo usa como referencia hasta la entrega.

## Criterios

- CA-1 · new-seam-test · Al encolar se congela un contrato versionado con resultado esperado, criterios, decisiones tomadas y abiertas, superficies permitidas, dependencias, destino de entrega, presupuesto y texto del encargo. Ninguna etapa lo modifica.
- CA-2 · new-seam-test · El mismo encargo confirmado en Discovery, lanzado desde la ficha o encolado con un archivo local produce el mismo contrato y la misma huella, y conserva clave y requisitos.
- CA-3 · new-seam-test · Un contrato incompleto explica qué falta y permite trabajar. Sin contrato completo, o si procede de una incidencia de GitHub, no hay fusión automática.
- CA-4 · new-seam-test · En SDD y ODD, un plan que omite un criterio esencial, cambia su enunciado, lo declara opcional o cambia una prueba automática por una visual o manual no altera lo acordado. El criterio se conserva y, si el plan lo cambiaba, queda anotado.
- CA-5 · new-seam-test · Un cambio fuera de las superficies permitidas exige aprobación humana y nombra el archivo. Declarar más superficies en el plan no las autoriza, y mencionar una ruta fuera de ese apartado, o tras una palabra que no sea una ruta, tampoco.
- CA-6 · new-seam-test · Un encargo bien definido llega al Builder sin consultas. Una decisión abierta detiene la tarea tras la especificación y antes del Builder, una sola vez, aunque el plan pregunte a la vez. La respuesta es obligatoria y llega a las etapas siguientes. Ninguna forma de escribir la pregunta dentro de su apartado la hace desaparecer.
- CA-7 · new-seam-test · Si la ficha cambia después de encolar, el diagnóstico de recuperación y el detalle de la tarea muestran la diferencia. El reintento sigue usando lo congelado.
- CA-8 · new-seam-test · Discovery propone dividir por resultados comprobables. También se puede dividir una ficha suelta. Si la división deja sin cubrir un criterio esencial del original, o el original tiene criterios que no se pueden comprobar, se rechaza indicando cuál.
- CA-9 · new-seam-test · Las partes conservan el encargo de origen, y el informe de entrega suma sus tareas, llamadas, coste conocido y riesgo más alto.
- CA-10 · visual-check · Al lanzar una ficha, kband indica si el contrato está completo o qué le falta, y qué rutas podrá cambiar. Una decisión abierta se responde con texto. A 375 y 1280 px.

## Decisiones

- **Un solo punto.** Todas las vías pasan por `enqueue_task`, así que el contrato se construye ahí y no en cada canal.
- **Trabajo asistido, no bloqueo.** Las fichas actuales no declaran superficies. Siguen funcionando y nunca se fusionan solas.
- **Entrada no es permiso.** La línea «Entrada» de una ficha orienta la lectura. Solo «Superficies permitidas» concede alcance.
- **Solo rutas en superficies.** Una frase como «`app.py`, nunca `auth.py`» no se interpreta. Se avisa y no concede nada.
- **Destino propio, decisión propia.** Si la ficha declara un destino de entrega, la fusión la decide una persona.
- **Superficies del proceso.** `specs/`, `odd/` y `docs/brain/` están siempre permitidas, salvo `architecture.md` y `decisions/`, porque el propio flujo escribe ahí.
- **Restaurar en vez de preguntar.** Preguntar al operador ante cada reformulación corresponde a la 3.5.
- **Dividir una ficha suelta.** Crea fichas hermanas y archiva la original, que se puede reabrir.

## Registro de Cobertura Pendiente

- Un flujo propio que empieza directamente por construir no tiene dónde preguntar. Sus decisiones abiertas no detienen la tarea, que tampoco se fusiona sola.
- Dividir una ficha cuyo Discovery ya se confirmó sigue bloqueado por la protección de la Spec 33.
- `Requiere` se congela y llega a los agentes, pero la fábrica no comprueba que esa dependencia esté terminada.
- La división no es atómica. Una caída a mitad deja partes creadas y la original sin archivar.
- El informe suma las tareas de las partes. No incluye la conversación de Discovery que propuso la división.
- La calidad de las divisiones y de los términos que propone un modelo real no está medida.
- La relación entre criterio y prueba ejecutada corresponde a la 3.4.
