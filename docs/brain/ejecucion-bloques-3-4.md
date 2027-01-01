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

Nuestra interpretación de la [charla de Lauren Tan](https://ai.engineer/talks/O_zcc6Xl12g-all-code-is-slop-except-mine) guía dónde invertir al repetirse un fallo. Empezar por simplificar la arquitectura. Después restringir operaciones inválidas mediante la API. Si el error aún se puede expresar, buscar un tipo, regla estática, prueba o invariante que lo detecte. Comprobar el producto funcionando y reservar la auditoría independiente para lo que requiera juicio. Documentar la decisión y su prueba. Este orden orienta el diseño y mantiene las puertas de revisión vigentes.

Por ejemplo, si el dominio importa almacenamiento directamente, revisar primero el límite entre módulos. Si el problema se repite, el proyecto puede prohibir esa dependencia en su linter. Harness ayuda a comprobar que el control esté declarado. Factory puede mostrar el fallo durante la edición y debe verificarlo independientemente si forma parte del plan. Un proveedor sin hook conserva Verify. La regla concreta pertenece al producto.

- A · [Comprobar la preparación](modules/project-preparation.md) dentro de 3.4. Cada proyecto elige sus herramientas. Harness revisa coherencia y Factory muestra qué controles selecciona. Contrastar el plan con la ejecución antes de declarar cobertura.
- B · [Devolver errores cuanto antes](modules/early-feedback.md) dentro de 3.5. Claude y OpenCode comparten la comprobación de Ruff y su registro en el Hilo. Falta medirlo en un encargo real. Las reglas las elige el producto. Mantener la verificación independiente para todos los agentes.
- C · Proteger los controles dentro de 3.5. Empezar por una regresión concreta y un cambio legítimo. No bloquear dependencias normales por tocar un manifiesto.
- D · En 4.2 recuperar un incidente real bajo demanda. Primero simplificar el diseño, luego valorar comprobación estática, prueba de ejecución o ayuda de contexto. Medir reincidencias, falsos positivos e intervención. Sin otro agente obligatorio. Retirar restricciones que ya no aporten valor.

La protección pertenece al proyecto que sufrió el fallo. Generalizar en Harness solo si se demuestra utilidad en otro proyecto compatible y sin transferir código o datos privados. Factory conserva las garantías del proceso común. Carlos aprueba cada cambio en ambos repositorios.

## Cinco pasos antes de añadir nada

Para estabilizar la fábrica seguimos los cinco pasos que se atribuyen a SpaceX, en este orden:

1. **Cuestionar el requisito.** ¿Qué fallo real evita esta regla? La de la misma línea no evitaba ninguno y descartó una entrega correcta (spec 88).
2. **Borrar.** Quitar la regla, etapa o ajuste antes de arreglarlo. Ejemplo: un límite de llamadas en lugar de varios (`bl-843bac7388`).
3. **Simplificar** lo que quede. Ejemplo: la misma imagen para construir y verificar (spec 87).
4. **Acelerar.** Solo después, repartir las pruebas de Verify, que tarda unos 20 minutos.
5. **Automatizar** al final, cuando el paso ya funcione a mano.

Una regla de la fábrica que descarta trabajo correcto cuenta como un fallo, igual que dejar pasar uno malo. Probarla con informes reales y no solo con ejemplos inventados. La medida es que una tarea pequeña llegue sola hasta la aprobación de Carlos. A 1 de enero de 2027 todavía no está demostrado.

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
