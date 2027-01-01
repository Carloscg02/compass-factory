# Hallazgos de auditoría verificables

[Spec 37](../../../specs/37-hallazgos-auditoria-verificables/spec.md) · [Guía de consulta](../../../specs/37-hallazgos-auditoria-verificables/guia.md)

## Lectura y escritura

El orquestador solicita una línea `AUDIT_V1:` con JSON y un veredicto final. El núcleo en `core/audit_findings.py` compara la respuesta con el último informe de la misma tarea y etapa después de la revisión. El adaptador SQLite inserta `audit_reports` con clave de paso en la misma transacción que `step_runs` y sus consumos. El informe conserva el texto recibido, la huella del candidato, los pendientes acumulados, las resoluciones, los ID cerrados y las sugerencias.

El Hilo usa el resumen del paso. El informe se consulta desde la CLI local. El JSON completo tiene la misma sensibilidad que las salidas de los agentes. Los mecanismos existentes de registro en vivo y de escalado pueden mostrar fragmentos. Los resúmenes históricos y los veredictos de texto compatibles quedan marcados como incompletos. Una etapa que ya empezó el contrato estructurado exige mantenerlo.

## Verificación y recuperación

- El ID depende de causa, criterio y escenario. Permanece estable al cambiar la explicación, gravedad, posición u orden. Asignar un mismo escenario a dos causas pendientes es ambiguo y requiere otra revisión.
- El Builder recibe todos los pendientes y la referencia al paso. Al Auditor se le facilitan contrato, comprobaciones, cambios y objetivos concretos de verificación. La reconciliación distingue defectos nuevos, persistentes, omitidos y regresiones.
- La orientación de alcance es igual desde la primera revisión. Sustituye el contador de rechazos de la Spec 30 para evitar adelantar el dictamen previo, también con revisiones antiguas. Las aclaraciones del operador siguen llegando al Auditor.
- La validación rechaza marcadores explícitos de gravedad o dictamen en los objetivos y las sugerencias. No interpreta toda la prosa libre. El operador debe revisar los casos dudosos y evitar incluir secretos en las observaciones.
- El cierre necesita un árbol distinto y una observación específica. Si el escenario tenía un recibo de aceptación que fallaba, se exige la transición de fallo a éxito con el mismo contrato y los dos candidatos correspondientes. La fábrica nunca ejecuta órdenes extraídas de los informes.
- Sin un recibo que fallara antes, el revisor repite el escenario, da el resultado y cita una línea que existe ahora en el mismo archivo, aunque se haya movido ([spec 88](../../../specs/88-cerrar-fallos-corregidos/spec.md)). La fábrica comprueba la cita y que el candidato cambió. No demuestra por sí misma que el comportamiento sea correcto. Si falta algo, el error dice qué fallo sigue abierto y por qué.
- Una respuesta estructurada inválida, un timeout o una aprobación sin evidencias suficientes deja la revisión inconclusa y recuperable en su propia etapa. Se conserva el tratamiento existente de fallos de infraestructura sin salida, pausas de proveedor y disputas antiguas con aceptación obligatoria. Los límites de llamadas y las reglas de reintento de rechazos válidos siguen vigentes.

## Informes defectuosos ([spec 65](../../../specs/65-auditoria-y-vacio/spec.md))

En `task-a482b61388` un MAJOR legítimo se perdió porque `verified` traía seis comprobaciones generales. El campo se reserva para escenarios abiertos en una revisión anterior.

| Informe | Resultado |
|---|---|
| Petición de cambios con bloqueos válidos y filas sobrantes, repetidas o incompletas en `verified` | `REQUEST_CHANGES`. Los bloqueos llegan al constructor. Las filas quedan en `discarded` con su motivo. La siguiente auditoría es completa |
| Lo mismo con hallazgos anteriores abiertos | Además no se cierra ninguno, aunque una fila lo demuestre. El freno los cuenta como no verificados y puede pausar |
| Aprobación o escalado con filas sobrantes | Inconcluso |
| Contradicción, bloqueo defectuoso o repetido, defecto escrito en `verified`, corte o interrupción | Inconcluso. Los bloqueos legibles quedan en `unconfirmed`, visibles en el resumen y el error, sin pasar a pendientes |
| Bloqueos válidos y filas descartadas con el refutador activo | No se refuta. Los bloqueos van al constructor |

`unconfirmed` es nulo si no se pudo leer ningún informe. Un informe inconcluso recomienda repetir la auditoría y no se clasifica como fallo de cuota por palabras citadas del auditor. La 74 aprovecha las filas completas de un informe truncado solo para diagnóstico.

## Informe cortado · [Spec 74](../../../specs/74-auditoria-cortada/spec.md)

Si la respuesta termina a mitad de una segunda fila, el resumen puede decir «Sin confirmar: 1». Revisa en el error la causa y la ubicación del primer bloqueo y reintenta la etapa de auditoría indicada. La tarea conserva el texto recibido y su revisión. La fila parcial se descarta del diagnóstico. El siguiente auditor necesita observar el código por sí mismo.

La recuperación presupone la plantilla de una línea con `blockers` al principio. El lector avanza objeto a objeto desde ese inicio, valida cada fila y nunca completa el JSON. No interpreta citas sueltas como informes. Si no alcanza a leer una fila válida, sigue avisando de que el informe es ilegible. No se cierran hallazgos, no se activa al constructor y no se añade una llamada al mostrar el resultado. Reproducir con `.venv/bin/python -m pytest -q tests/test_cut_audit.py`.

## Texto alrededor del informe

El informe son las dos últimas líneas de la respuesta, `AUDIT_V1:` y `VERDICT:`. Se pide que no haya nada más, pero algunos revisores escriben antes un resumen o lo encierran en un bloque de código. Eso ya no invalida el informe. Un rechazo se acepta con cualquier texto previo. Una aprobación se descarta ante cualquier palabra de defecto, otro veredicto u otro informe, salvo que la frase entera lo niegue, como «No major defects found». También si el informe va en un bloque de código tras un texto, porque podría ser una cita. Es una lista de palabras: ayuda, pero no garantiza que una aprobación sea coherente. Sin `AUDIT_V1` se mantiene el tratamiento anterior, menos estricto. Nada puede seguir al veredicto. Dos informes o dos veredictos distintos siguen siendo inconclusos.

El caso real es `tests/fixtures/review_with_summary.txt`: una revisión con tres bloqueos se perdió el 31 de diciembre de 2026 por llevar un resumen delante.
