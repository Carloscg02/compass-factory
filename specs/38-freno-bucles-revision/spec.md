# 38 · Detener bucles de revisión y recuperar con coste acotado (3.2c)

La Spec 36 impide gastar sin saldo y la 37 conserva qué falta por corregir. Ninguna detiene una tarea que se construye y se rechaza una y otra vez. Hoy cada etapa cuenta sus propios fallos, así que la 3.2 llegó a cinco construcciones sin superar ningún límite. Esta entrega cuenta por encargo y pausa antes de pagar otra construcción.

## Criterios

- CA-1 · new-seam-test · Cada construcción rechazada cuenta una vez, la rechacen los checks o la auditoría, y la cuenta sobrevive a reinicios, reintentos y cambios de modelo. Auditar dos veces el mismo candidato no suma otro ciclo.
- CA-2 · new-seam-test · El primer rechazo permite una corrección, que recibe los hallazgos abiertos y la instrucción de limitarse a ellos. El segundo pausa antes de invocar a otro agente.
- CA-3 · new-seam-test · Con un tope ampliado por el operador también se pausa si la causa se repite sin evidencia de resolución o si aparece un crítico nuevo tras corregir. Reescribir un hallazgo o tener menos no cuenta como progreso.
- CA-4 · new-seam-test · Si el saldo no alcanza para corregir y volver a revisar, se pausa en ese rechazo, sin gastar la última llamada en una construcción que nadie podrá revisar.
- CA-5 · new-seam-test · Un fallo de infraestructura en un check o en el Auditor repite solo esa comprobación, dentro del límite de la etapa. Una auditoría cortada por tiempo es la excepción y se describe en Decisiones. No llama al Builder, no cuenta como rechazo y, si persiste, recomienda repetir esa misma etapa.
- CA-6 · new-seam-test · La pausa conserva worktree, base, revisión, gasto e informe. Ofrece continuar con tope, dividir, cambiar modelo, aparcar o rescatar en CLI, API, kband y Telegram. Las tareas que dependen de ella siguen esperando.
- CA-7 · new-seam-test · Cada pausa tiene un número. Reanudar exige citarlo, solo funciona una vez y un botón de una pausa anterior se rechaza. La decisión queda registrada con su tope.
- CA-8 · new-seam-test · Una pausa no autoriza una fusión. No se puede aprobar, no permite saltar a etapas posteriores a la que rechazó y un candidato sin todas sus revisiones aprobadas sobre la última construcción nunca se fusiona automáticamente.
- CA-9 · new-seam-test · Reproducir sin inferencia la 3.2 (cinco construcciones, dos checks fallidos, tres auditorías rechazadas), indicar dónde se habría parado y qué llamadas se evitan. Incluir una tarea que converge a la primera corrección y no se pausa.
- CA-10 · visual-check · kband explica la pausa y muestra las cinco salidas a 375 y 1280 px, sin desbordamiento ni errores de consola.

## Decisiones

- **Qué cuenta como ciclo.** La ficha habla de ciclos completos de construcción, checks y auditoría, y su ejemplo incluye checks fallidos que nunca llegaron a auditarse. Se cuenta cada construcción rechazada, en cualquiera de las dos etapas. Es la lectura más prudente con el gasto.
- **Estado de la pausa.** Se usa el `FAILED` recuperable, como la parada por presupuesto de la Spec 36. `AWAITING_APPROVAL` permitiría aprobar un candidato rechazado. Reintentar, aparcar y resolver ya son atómicos y quedan registrados, así que no hace falta otro sistema de decisiones.
- **Tope.** Una corrección por defecto al continuar y cinco como máximo. Ampliar llamadas sigue siendo una decisión aparte con `factory budget-grant`.
- **Dividir.** Aparca la tarea con ese motivo y remite a Discovery, donde ya existe la división de fichas. No crea tareas por su cuenta.
- **Disputas con aceptación obligatoria (Spec 22).** Conservan su propia espera, que tampoco invoca al Builder. Solo se añade el veto de fusión automática de CA-8.
- **Auditoría cortada por tiempo.** Mantiene la regla de la Spec 37. Se para sin repetirse sola y recomienda repetir esa etapa. Repetirla pagaría otro turno largo sin que nadie lo decida. A diferencia de una pausa, es un fallo ordinario y las tareas dependientes fallan con ella.
- **Rechazos antiguos sin escenario reproducible.** Permiten la primera corrección por compatibilidad y nunca acreditan progreso.

## Registro de Cobertura Pendiente

El orden exacto de los rechazos de la 3.2 no está en el repositorio. Se prueban los seis órdenes compatibles con los datos registrados. No se estima ahorro en dinero ni en tokens. Si el proceso cae justo entre anotar la pausa y parar la tarea, la recuperación repite una auditoría. No paga otra construcción.

Si un check rechaza la construcción y la corrección se corta por cuota, al reanudar el Builder recibe la orden de corregir sin el fallo del check. La pérdida de ese texto es anterior a esta entrega. Se corrige en la 3.3b, que decide qué recibe cada corrección.
