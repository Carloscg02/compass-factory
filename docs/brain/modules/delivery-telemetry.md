# Telemetría de entrega · [Spec 35](../../../specs/35-telemetria-entrega/spec.md)

La consulta local `factory evals-report --db RUTA --repo CHECKOUT --json` conserva la salida de aceptación y añade `delivery.tasks` y `delivery.cohorts`. Sin filtro incluye todos los repositorios. Abre una instantánea SQLite de solo lectura y consume los recibos en orden, sin invocar proveedores ni GitHub. Materializa en memoria el historial seleccionado. En bases grandes conviene filtrar por repositorio.

## Qué mide

- Una tarea aporta como máximo una entrega útil al observar fusión o despliegue. Los reintentos conservan el identificador. Se cuenta por tarea, sin deduplicar encargos diferentes que alguien haya creado dos veces. Una PR pendiente, una autorización y el estado COMPLETED son evidencias distintas. El resumen de entrega indica el hito más avanzado observado. El historial conserva las revisiones disponibles, sin atribuir el SHA aprobado al commit de merge.
- Los recibos locales de PR identifican creación, auto-merge en espera y fusión. La fecha es la observación local. Si solo queda la URL se usa la última actualización de la tarea. Los eventos externos requieren una fuente explícita. El operador puede aportar una revisión desplegada o un rescate con [evals-observe](../../../specs/35-telemetria-entrega/guia.md). Son declaraciones de seguimiento, sin efecto en permisos o estados operativos.
- Una tarea completada con seguimiento desde la creación, Discovery confirmado, llamada exitosa, recibo local de PR y detalle suficiente puede figurar como autónoma según los registros. Intervención por feedback, reintento humano o aprobación intermedia la convierte en asistida. La aprobación final de automejora queda separada. Un rescate prevalece siempre. La ausencia de Discovery o de detalle suficiente deja la autonomía desconocida.
- El consumo de ejecución usa los recibos de pasos, incluyendo fallos. Las llamadas son ejecuciones de agentes observadas, sin visibilidad de las peticiones internas de cada CLI. Los checks tienen duración y cero llamadas. Discovery aporta sus contadores y las respuestas del asistente por separado. Su duración y modelo históricos no se reconstruyen. No sumar la caché a la entrada para facturar. Las convenciones varían según el proveedor.
- Los grupos usan ruta, workflow, versión del paquete de Factory al encolar y preset. Si se desconoce un valor permanece nulo. La versión de paquete puede ser compartida por varias revisiones. El desglose de etapas usa runner y modelo efectivo registrados. Las repeticiones atribuyen el gasto directo de la siguiente llamada repetida, sin repartirle toda la verificación posterior.
- El numerador incorpora fallos, reintentos y Discovery vinculado. El coste conocido puede ser parcial. Sin cobertura completa, el precio por entrega queda nulo. Sin entregas útiles, todo el cociente es nulo. Ni los históricos ni el trabajo manual fuera de Factory permiten deducir automáticamente el coste de una suscripción. Los totales son contadores observados, no una factura ni el saldo para 3.5b.

## ¿Cuántas entregas necesitaron mi ayuda? · [75](../../../specs/75-intervenciones/spec.md)

En `factory evals-report`, lee primero la fracción de entregas útiles sobre tareas. Las cuatro cifras siguientes se reparten solo las útiles. Si ves cuatro de cinco y una de cada tipo, una salió autónoma, una necesitó ayuda, otra se rescató y de la cuarta falta información. La quinta aún no tiene fusión o despliegue observado.

En JSON, `interventions` agrupa estos contadores en cada cohorte. El campo anterior `autonomous` repite la primera cifra. Una aprobación final obligatoria por sí sola no resta autonomía.

## ¿Cuánto costó conseguirlas? · [76](../../../specs/76-coste-entrega/spec.md)

En el mismo informe, cada grupo muestra las llamadas y los dólares conocidos por categoría. `undelivered` reúne las tareas sin entrega observada, incluidas las fallidas. En un encargo dividido, `shared` recoge el Discovery común sin repartirlo entre partes. Cohortes y encargos son dos vistas de las mismas tareas. No sumes sus importes entre sí.

En JSON, consulta `usage_by_intervention`. Si una entrega costó 2 USD y una tarea fallida consumió 3 USD, la media directa de la categoría de la primera es 2 USD (`cost_per_delivery_usd`). El coste global de conseguir una entrega en la cohorte es 5 USD (`per_delivery.cost_usd`). Los reintentos de la misma tarea sí cuentan en su coste directo. Un rescate identifica qué tareas necesitaron ayuda, sin aislar el tiempo ni el precio del trabajo humano.

Si `cost_complete` es falso, el gasto visible puede ser parcial. Una suscripción o una ejecución sin recibo no permiten calcular la media directa. Un cero verificado sí cuenta. El agregado histórico conserva su regla anterior y puede omitir una ejecución todavía en cola aunque exista un aviso externo de fusión. Para comparar categorías revisa su propia cobertura.

## ¿Por qué se repitió? · [78](../../../specs/78-causa-reintento/spec.md)

En `factory evals-report --json`, abre `delivery.tasks[].usage.attempts`. Mira `failure_reason` en el intento fallido y `repeat_reason` en la siguiente llamada de agente repetida. Las verificaciones locales aportan duración y cero llamadas. La atribución histórica no demuestra que esa llamada fuera evitable.

| Motivo | Lectura |
|---|---|
| `checks` | La comprobación rechazó el candidato. Si además hay una salida de infraestructura, prevalece la comprobación que sí lo evaluó. |
| `infrastructure` | Fallo técnico. En los verificadores se incluyen los códigos negativos, 125, 126 y 127. |
| `audit` | El auditor emitió un rechazo o escaló la decisión. |
| `protocol` | La fábrica registró una auditoría inconclusa. Que cite un error de cuota no significa que se agotase la cuota. |
| `quota` | El agente encontró una limitación de uso. Revisar también el campo `quota`. |

La clasificación compartida está en `core/review_breaker.py`. Ejecución y recuperación conocen el flujo configurado. El informe histórico usa los recibos disponibles, reconoce los roles auditor y reviewer y puede carecer de causa en roles personalizados. No reconstruye datos ausentes ni concede permisos. Un nuevo cálculo puede reclasificar datos anteriores sin editar la base. Una pausa sigue requiriendo la reanudación que indique el diagnóstico.
