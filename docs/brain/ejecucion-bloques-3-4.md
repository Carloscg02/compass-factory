# De un encargo a una entrega comprobada

El [backlog](backlog.md) define los criterios de cada objetivo. Este documento explica cómo elegir el siguiente cambio y cómo reconocer una entrega útil. El [relevo](handoff.md) indica dónde retomar.

## Qué hace kband hoy

1. **Chat** sirve para explorar una idea, investigar, programar conversaciones o editar una copia y proponer una PR. Ese permiso pertenece al hilo. Para ejecutar el motor usa **Backlog** o **Discovery**.
2. **Discovery** fija resultado, límites y decisiones. Puedes [lanzar con una frase](../../specs/60-lanzar-sin-formulario/spec.md). Si dejas las rutas vacías la tarea puede trabajar en cualquier archivo. Un contrato incompleto impide la fusión automática. Para limitar cambios, confirma rutas y prohibiciones explícitas.
3. **Fábrica** reserva presupuesto, prepara una copia aislada y ejecuta el flujo elegido. ODD explora, implementa, verifica y revisa. SDD detalla antes el diseño. Ambos pueden detenerse para pedir una decisión. En **Hilo** consulta la etapa y su salida antes de reintentar. Un fallo del entorno puede requerir repetir solo la verificación.
4. **Entrega** exige contrastar comportamiento, pruebas, diff, PR y base. En Factory y Harness apruebas cada revisión exacta. Después comprueba integración, versión servida, salud y función afectada. Una tarea COMPLETED o una ficha DONE por sí solas no acreditan el despliegue.

## Cómo elegir un incremento

Primero fiabilidad y arquitectura. Luego autonomía, entrega comprobada y aprendizaje a partir de fallos reales. Las fases orientan la prioridad y los seis objetivos permiten medir el resultado. Se puede simplificar un punto del motor entre dos entregas de una misma ficha. Mantener ODD, RDD y el refutador opcional. Validar en encargos reales de Factory, Harness o proyectos personales. La búsqueda de un producto comercial queda en pausa.

En el equipo local Codex acota un cambio y comprueba el diff y las pruebas. DeepSeek implementa con TDD. Claude audita en lectura. Como máximo dos rondas de corrección delegadas antes de acotar o resolver el problema. Registrar el coste conocido y la intervención manual. Carlos aprueba la revisión exacta antes de integrar.

Para que el cambio se entienda meses después, explicar en el módulo afectado qué hace el usuario, qué debería observar, dónde se decide y qué prueba lo demuestra. Incluir un caso que debe fallar. Si el mismo error se repite, buscar una restricción o prueba automática antes de añadir instrucciones.

## Preparación y aprendizaje sin nuevas fases

Harness debería conseguir que cualquier repositorio sea progresivamente más fácil de desarrollar correctamente por una IA. Factory debería ser capaz de aprovechar ese entorno para producir software autónomamente.

La referencia es la [pirámide invertida de Lauren Tan, de SpaceX, desde el minuto 2:07](https://ai.engineer/talks/O_zcc6Xl12g-all-code-is-slop-except-mine). Orienta dónde invertir para evitar que un error se repita. Los niveles son, de la parte más ancha a la más costosa por intervención, los siguientes.

1. **Base de código y arquitectura.** Simplificar el diseño y las APIs para que resulte difícil expresar una operación incorrecta.
2. **Análisis estático.** Hacer ejecutables las restricciones que aún se puedan infringir. Ruff es nuestro primer ensayo en Python. Cada proyecto elige sus límites.
3. **Verificación.** Comprobar propiedades y comportamiento en ejecución. Asociar a cada criterio una prueba que pueda fallar y evidencia de la versión evaluada.
4. **Instrucciones escritas.** Explicar el propósito de las decisiones y aquello que las herramientas aún no expresan.
5. **Revisión humana.** Presentar a Carlos la evidencia vigente, las dudas y la decisión concreta que queda en sus manos.

Son prioridades de diseño. Se mantienen la auditoría independiente y las autorizaciones de integración. El objetivo es que un aprendizaje quede incorporado al proyecto y siga funcionando al cambiar de agente.

Por ejemplo, si el dominio importa almacenamiento directamente, revisar primero el límite entre módulos. Si el problema se repite, el proyecto puede prohibir esa dependencia en su linter. Harness ayuda a comprobar que el control esté declarado. Factory puede mostrar el fallo durante la edición y debe verificarlo independientemente si forma parte del plan. Un proveedor sin hook conserva Verify. La regla concreta pertenece al producto.

- A · [Comprobar la preparación](modules/project-preparation.md) dentro de 3.4. Cada proyecto elige sus herramientas. Harness revisa coherencia y Factory muestra qué controles selecciona. Contrastar el plan con la ejecución antes de declarar cobertura.
- B · [Devolver errores cuanto antes](modules/early-feedback.md) dentro de 3.5. Claude y OpenCode comparten la comprobación de Ruff y su registro en el Hilo. El [primer encargo real](modules/early-feedback.md#primer-encargo-real) registró comprobaciones generales. Queda validar la frontera de dependencias en un proyecto que la declare. Las reglas las elige el producto. Mantener la verificación independiente para todos los agentes.
- C · Proteger los controles dentro de 3.5. Empezar por una regresión concreta y un cambio legítimo. No bloquear dependencias normales por tocar un manifiesto.
- D · En 4.2 recuperar un incidente real bajo demanda. Primero simplificar el diseño, luego valorar comprobación estática, prueba de ejecución o ayuda de contexto. Medir reincidencias, falsos positivos e intervención. Sin otro agente obligatorio. Retirar restricciones que ya no aporten valor.

La protección pertenece al proyecto que sufrió el fallo. Generalizar en Harness solo si se demuestra utilidad en otro proyecto compatible y sin transferir código o datos privados. Factory conserva las garantías del proceso común. Carlos aprueba cada cambio en ambos repositorios.

## Cómo descubrir oportunidades de mejora (4.2)

Diseño pendiente. La primera demostración bajo demanda reutiliza los dos casos del incidente 64 que la spec 73 incorporó al banco. El [Open Factory Spec de Ben Holmes](https://x.com/i/article/2138665421515427840) separa la evaluación de cada ejecución seleccionada del análisis posterior de varias ejecuciones. En kband interesa conservar esa separación y aprovechar primero los recibos de [telemetría](modules/delivery-telemetry.md) y el [banco de regresiones](modules/factory-bench.md).

Tras la demostración, registrar señales de todos los intentos sin consumir cuota de IA. Agrupar por proyecto, etapa y causa conocida. Una entrega que salió bien tras varios rescates también merece revisión. Cuando Carlos lo solicite, un agente con presupuesto reservado podrá comparar casos del mismo proyecto, explicar qué evidencia falta y proponer una prueba que refute su hipótesis. Si el proveedor no expone las herramientas usadas, dejar esa parte como desconocida. Los extractos se sanean, se acotan y se tratan como datos, nunca como instrucciones.

Carlos elige qué investigar y qué convertir en una propuesta de PR. Medir propuestas aceptadas, falsos positivos, coste y reincidencias entre tareas comparables. Reservar la revisión de éxitos ordinarios para muestras bajo demanda. El análisis periódico queda [diferido a la fase 5](deferred.md), con autorización y presupuesto propios. Las comparaciones entre proveedores pertenecen a 4.3.

Por ejemplo, el 1 de enero el paso 405 de `task-16cc6f28ec` agotó 45 minutos en Implement. Conviene distinguir tres preguntas.

- ¿Se adelantó trabajo de Verify? La suite Python ocupó unos 15 minutos. Verify aún no había empezado. Comparar la herramienta ejecutada con el plan y comprobar si el alcance justificaba la suite completa.
- ¿Faltó margen para entregar? Conservar el límite del agente y el tiempo restante al iniciar una herramienta. El agotamiento por sí solo no demuestra que el cambio estuviera listo.
- ¿Se perdió visibilidad? El registro dejó de crecer a 1.999.961 bytes mientras continuaba la actividad. Contar descartes por capacidad fuera del fichero limitado permite distinguirlos de la inactividad.

Un intento puede aportar varias señales. Contabilizar su coste una sola vez. Para llevar un caso al banco, recrearlo con datos sintéticos y una expectativa independiente. Una prueba que detecta una suite completa en Implement también debe admitir una selección dirigida y mantener la verificación independiente.

## Cómo evaluar el piloto

Comprobar por separado la regla del proyecto, el aviso que llega al modelo tras editar y el resultado independiente de Verify. Una tarea limpia solo demuestra el camino correcto si sabemos qué configuración se cargó. Para comprobar la detección hace falta además un ejemplo que infrinja la regla. [Ensayo de la frontera entre dominio y adaptadores](modules/early-feedback.md#ensayo-de-la-frontera-hexagonal).

Conservar también el coste de intervención. Una tarea pequeña debería llegar sola hasta la aprobación y permitir entender qué se demostró sin reconstruir el Hilo. En la primera tarea hubo varias recuperaciones manuales.

## Qué cambia y en qué orden

| Orden | Objetivo | Pregunta que podrás contestar | Fichas anteriores en 51deb6c |
|---|---|---|---|
| 1 | [3.4](backlog.md#p0-34--demostrar-cada-requisito-con-pruebas-ejecutadas-open) | ¿Qué requisito se probó de verdad? | 3.4 y 3.4b |
| 2 | 3.5 | ¿Puede recuperarse sin repetir trabajo o exceder el tope? | 3.5 y secuencia simple de 3.5c |
| 3 | 4.2 | ¿Qué impide que vuelva a ocurrir este fallo? | 3.8, 4.2 y 4.3 |
| 4 | 3.6 | ¿Qué riesgo concreto exige intervención? | 3.6, 3.7 y 3.9b |
| 5 | 3.7 | ¿Está funcionando la revisión que autoricé? | 3.9 y 3.10 |
| 6 | 4.3 | ¿Qué combinación ahorra cuota manteniendo la calidad? | 4.4 |

Las claves conservan identidad. La nueva 3.7 usa `integracion-final-verificada` y la nueva 4.3 usa `bench-agentico-presupuestado`. Las fichas absorbidas se archivan en la PWA conservando vínculos. La antigua 3.7 conserva el intento cancelado `task-a1859b4dfb`. No reintentarlo para ejecutar la nueva 3.7. El alcance anterior puede consultarse con `git show 51deb6c:docs/brain/backlog.md`.

**Orden de activación.** En 3.6 construir y calibrar la decisión sin efectos. En 3.7 ensayar la integración que la consume. Solo después se puede habilitar en un consumidor expresamente autorizado. El límite de 400 líneas sigue vigente mientras tanto. 4.2 puede presentar una PR para aprobación manual sin esperar a esa activación. La comparación económica de 4.3 puede esperar a tener datos.

## Cómo trabajar sin duplicar esfuerzo

- **Un objetivo admite varios cambios pequeños.** En la PWA abrir la ficha hija y usar Discovery para concretar un incremento. Si se va a entregar solo una parte, crear una tarea acotada aparte que cite la clave y conservar abierta la ficha global. Lanzar la ficha entera puede marcarla DONE al completar una sola tarea. Evitar dividir de nuevo toda la fase.
- **Antes de trabajar** comprobar rama, SHA, estado de cola, Discovery, PR y archivos compartidos. Elegir un responsable de escritura por cambio. Reservar un número de spec libre mirando también las ramas en curso. Usar SDD para contratos o límites nuevos y ODD para cambios acotados con pruebas claras. Comprobar [topes](modules/call-budget.md), [contrato](modules/order-contract.md) y dependencia sugerida antes de lanzar.
- **Codex, Claude o Antigravity** pueden construir o revisar. Acordar por escrito clave, base, rutas, comportamiento y prueba negativa. El otro revisa en lectura sobre la revisión exacta. Si cambia la base, integrar y repetir las pruebas afectadas. No asumir conexión automática entre sesiones. La cola, el chat y una rama local son entradas distintas.
- **Si falla** guardar la causa, el último resultado y el presupuesto restante. Consultar [recuperación](modules/task-retry.md) antes de relanzar. Para un fallo repetible reproducirlo en una prueba aislada. Dar prioridad a diseño, restricciones ejecutables y comportamiento observado, como propone [Lauren Tan](https://ai.engineer/talks/O_zcc6Xl12g-all-code-is-slop-except-mine). Usar el juicio del auditor para detectar lo que la prueba no cubre.
- **Al cerrar** ejecutar los [checks](architecture.md#2-verification-commands), adjuntar evidencia positiva y negativa y obtener auditoría independiente. Documentar en el módulo qué puede hacer el usuario, ejemplo, límite y prueba repetible. En el relevo dejar base, responsable, evidencia y próxima acción. Integrar con aprobación. Conservar la clave y comprobar el refresco del backlog. El botón de importar lee el clon del servidor. Quitar una clave del Markdown no archiva su fila.

## Tres demostraciones de cierre

1. Consumidor simulado autorizado. Tras Discovery llega a una versión funcional dentro del tope, incluso con reinicio. Si cambia la decisión de producto, espera.
2. Factory. Presenta la evidencia y queda bloqueada hasta aprobar el candidato exacto. Detecta una versión equivocada aunque el servicio responda.
3. Aprendizaje. Reproduce un incidente, descarta una corrección que debilita la prueba y presenta una mejora válida. Un rechazo detiene el ciclo. Comparar después con proveedor simulado sin gasto real.

Registrar comandos, revisiones, resultados, intervenciones, coste conocido y límites. No confundir simulación con producción. No hace falta contratar otro plan ni iniciar un producto nuevo.
