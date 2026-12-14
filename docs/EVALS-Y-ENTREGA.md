# Evals y entrega automática de kband

## Qué puedes hacer desde el móvil

Usa la **PWA habitual**. En una tarea nueva de `compass-factory` que supere los controles ordinarios, abre **Evidencias → Aceptación funcional**. Verás el criterio, resultado, duración y modo. El Hilo resume la decisión. Las tareas anteriores conservan su historial.

La primera comprobación pregunta si, al reabrir la cola, una tarea dependiente espera a que termine su requisito mientras otra independiente puede avanzar. Se ejecuta en Docker con una base temporal, sin consumir tokens. Está en **modo observación**. Si falla, queda registrado y la tarea puede continuar. Los demás proyectos mantienen las evals desactivadas salvo configuración propia.

| Lo que ves | Qué significa |
| --- | --- |
| Cumple | El escenario produjo exactamente lo esperado. El alcance es el criterio escrito. |
| Incumple | El programa terminó con otro resultado. Conviene reproducirlo antes de atribuir el fallo al candidato. |
| Error de ejecución | La comprobación no produjo evidencia válida. Revisar el verificador o su entorno. |
| Tarea completada | Terminó el flujo de la tarea. Según su configuración puede haber un cambio local o una PR aún sin fusionar. |
| Actions en verde | GitHub probó y compiló ese commit. Solo un push a master publica el paquete. |
| Revisión en servicio | El VPS activó una versión. Se puede contrastar `/revision.txt` con el SHA de GitHub y revisar el registro del controlador. |

**Ejemplo de límite.** Si encargas mejorar los filtros del backlog y la cola pasa, sabes que la cola conserva ese comportamiento. Para demostrar que los filtros funcionan todavía hace falta un escenario que prepare datos, aplique el filtro y compare los elementos visibles con los esperados.

## Cómo cambia una tarea

1. **Definir qué hay que observar.** En SDD se vincula un criterio de la spec a un escenario. En ODD se parte del resultado que debe observar el usuario. Hoy los escenarios se preparan en la configuración de confianza del proyecto. El planificador todavía no los produce automáticamente.
2. **Probar el cambio.** Tras los checks habituales, el verificador ejecuta las comprobaciones base y las opcionales solicitadas por identificador en el título. Una etiqueta como `[eval:deploy]` solo sirve si ese escenario está registrado. El móvil no ejecuta órdenes arbitrarias. La instalación inicial solo lleva el escenario base de cola.
3. **Decidir con evidencia.** En modo obligatorio (`enforce`), un incumplimiento permite corregir dentro del presupuesto del flujo. Un error de evaluación impide entregar. El auditor mantiene una revisión limpia. Con las pruebas superadas, una objeción bloqueante estructurada puede provocar una corrección automática por etapa. Si persiste el desacuerdo o falta fundamento estructurado, se pide intervención en el Hilo y se conserva el trabajo. Siguen vigentes los controles de riesgo.
4. **Volver a observar lo que se entregará.** En modo obligatorio se repite la medición sobre la versión final. Cambiar la política o los archivos puede invalidar la evidencia o retirar el permiso de fusión automática. Los resultados e intentos quedan en SQLite. El evaluador no llama a un modelo juez. Los agentes que reparan o auditan sí consumen cuota.

Los pasos de bloqueo y resolución de desacuerdos requieren `enforce`. En observación sigue vigente la política de auditoría anterior, incluidos sus reintentos. [Contrato, configuración y métricas](brain/modules/deterministic-acceptance.md).

## Qué pasó con el CI/CD

La primera tarea `task-e5c1b3b7a6` agotó tres auditorías. Recuperamos sus archivos y adaptamos la solución. El [ensayo en Actions](https://github.com/Carloscg02/compass-factory/actions/runs/49005907047) generó un paquete real. La tarea móvil `task-269c255c97` verificó el ensayo dos veces con siete criterios superados. Al quitar el JavaScript en una prueba separada falló uno de los siete aunque la API seguía sana. Esto demuestra que el escenario distinguió ese fallo. La implementación incluyó intervención manual y ese ensayo no mide por sí solo la autonomía de la fábrica.

Ahora hay dos mecanismos separados. Las evals juzgan comportamientos del candidato antes de entregarlo. El **CI/CD de esta fábrica** empieza cuando hay cambios en GitHub. Las PR ejecutan controles. Al llegar a `master`, GitHub publica la web y el VPS recoge la versión aprobada, espera a que no haya tareas ejecutándose, guarda SQLite y activa Python y PWA juntos. Comprueba los tres servicios, la salud, el SHA, el HTML y los archivos servidos. Si la activación falla intenta recuperar la versión anterior y bloquea esa revisión. La base de datos no se rebobina automáticamente. [Operación y vuelta atrás](../deploy/README.md).

El botón del ensayo y sus siete criterios eran específicos del laboratorio. El flujo normal no requiere ese botón. La aprobación de una PR en la fábrica y su fusión efectiva en GitHub siguen siendo decisiones distintas.

## Primera entrega verificada

El 12 de diciembre de 2026, [Actions compiló y publicó cb5dca7](https://github.com/Carloscg02/compass-factory/actions/runs/49012094339). El controlador activó esa revisión en el VPS. Coincidieron GitHub, el clon, el servidor y la revisión pública. Se comprobó el acceso móvil con Chromium sin iniciar sesión. La primera política pasó tres veces en el Docker del VPS. El control de recuperación con JavaScript ausente y HTTP 200 se ejecutó en un entorno local aislado. No se provocó una avería en producción.

## Cobertura explícita en Discovery y calibración `shadow`

Los ejemplos de la tabla son **pilotos independientes**. Cada uno tiene su propio archivo de configuración. Para probarlos usa las instrucciones de [PWA](../examples/acceptance-pwa/README.md) y [entrega](../examples/acceptance/README.md). En la fábrica de producción sigue registrado solo `queue-dependencies`. Escribir las etiquetas de los pilotos en una tarea normal dará un error de escenario desconocido hasta que se integren.

Mientras Discovery no resuelva automáticamente el [contexto operativo](brain/modules/operational-context.md), cada brief (`---DISCOVERY_BRIEF---`) que utilice evals de aceptación debe dejar explícita la cobertura criterio por criterio sin atribuir cobertura inexistente:

| Criterio de aceptación | Escenario `[eval:id]` | Evidencia esperada | Cobertura pendiente |
| --- | --- | --- | --- |
| El destino sirve salud y revisión candidata (`CA-03`) | `service-healthy`, `expected-revision` | `200 OK` y `release-002` tras copia temporal | Solo WSGI local; TLS y proxy real fuera |
| Dos entregas conservan testigo y estado (`CA-03`, `CA-04`) | `repeated-delivery` (`[eval:repeated-delivery]`) | `release-003 preserved` en dos despliegues | No cubre migraciones reales de SQLite |
| La PWA arranca y muestra Evidencias en móvil (`CA-01`, `CA-02`) | `mobile-login`, `session-evidence` (`[eval:session-evidence]`) | `200 login-ready` y `200 evidence-ready`; `200 unavailable` si falta JS | API simulada y SW bloqueado; caché real aparte |
| Cambio sin escenario determinista | Ninguno (`N/A`) | Checks ordinarios y auditoría independiente | **Sin escenario automático**: revisión explícita |

En calibración `shadow`: ejecuta 3 repeticiones consistentes por candidato válido y defectuoso con `factory evals --repeat 3 --json` (sin escritura en cola ni impacto en producción) y conserva intactas las auditorías independientes (`code_audit` / `review` read-only) para contrastar falsos verdes o falsos bloqueos antes de pasar a `enforce`.

## Ver el resultado en el móvil

La [Spec 23](../specs/23-evidencia-visual/spec.md) añade una galería ligada a la versión que se probó. En kband se puede solicitar la vista del recibo con `[capture:recibo-movil]` en el título. En otras tareas de interfaz, el implementador debe elegir o añadir una prueba que muestre el cambio y declarar su etiqueta. En **Evidencias** se puede ampliar la captura y consultar el intento, las fuentes y el build. El contenido de la imagen permite juzgar el aspecto. Las aserciones del test comprueban el comportamiento. [Uso, diagnóstico y límites](brain/modules/multimedia-evidence-and-artifact-store.md#4-capturas-móviles-vinculadas-al-recibo--spec-23).

El [ensayo](../specs/23-evidencia-visual/tasks.md#ensayo-en-el-vps) empleó dos versiones en una cola desechable. Para las primeras 15–20 tareas reales registrar el ID, si la vista elegida demuestra el cambio, intervención humana y motivo, coste con reintentos, entrega útil y correcciones o reversiones en siete días. Distinguir un bloqueo erróneo de un riesgo aceptado. Los tiempos del ensayo y sus cero llamadas a modelos no constituyen una medición de autonomía.

## Por dónde seguir

| Orden | Próximo paso | Cómo decidir si mejora algo |
| --- | --- | --- |
| 1 | Calibrar la [cola](../examples/factory-shadow/README.md) y los pilotos ampliados de [entrega](../examples/acceptance/README.md) y [PWA](../examples/acceptance-pwa/README.md) con tareas reales (`--repeat 3`, modo `shadow`). | Registrar falsos pases, falsos bloqueos, intermitencia y tiempo por escenario contrastados con auditorías independientes antes de hacerlo obligatorio. |
| 2 | Automatizar en Discovery la propuesta de criterios y escenarios registrados cuando el [contexto operativo](brain/modules/operational-context.md) esté integrado. | Revisar en SDD y ODD qué requisitos cubre cada prueba y mantener explícita la falta de cobertura cuando no exista escenario. |
| 3 | Pasar solo escenarios calibrados a uso obligatorio (`enforce`) y comparar con la etapa de observación. | Medir intentos, intervenciones, regresiones al entregar y coste por tarea útil. Investigar los desacuerdos con el auditor. |
| 4 | Recuperar FAILED conservando el trabajo y recalculando evidencia caducada. | Reproducir el incidente de CI/CD en una copia, sin duplicar commits, PR ni despliegues. |

Para analizar resultados usar `factory evals-report --db "$DB" --repo "$CONTROL" --json`. Los ensayos directos con `factory evals` no abren tareas ni alimentan ese historial. Los porcentajes de pase por sí solos no miden calidad. Consultar [investigación y calibración](../specs/22-deterministic-acceptance/research.md) y el [backlog](brain/backlog.md).
