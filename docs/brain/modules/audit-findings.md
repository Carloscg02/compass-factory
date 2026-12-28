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
- El cierre necesita un árbol distinto y una observación específica. Si el escenario tenía recibo de aceptación, se exige la transición de fallo a éxito con el mismo contrato y los dos candidatos correspondientes. La fábrica nunca ejecuta órdenes extraídas de los informes.
- Sin recibo, se contrasta una observación estática en la misma ubicación. Esta comprobación conservadora puede dejar abierta una corrección que movió líneas. La revisión de código por sí sola no certifica el comportamiento en ejecución.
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

`unconfirmed` es nulo si no se pudo leer ningún informe. Un informe inconcluso recomienda repetir la auditoría y no se clasifica como fallo de cuota por palabras citadas del auditor. No se repara un JSON truncado ni se relee sin otra llamada. Queda para 3.5.
