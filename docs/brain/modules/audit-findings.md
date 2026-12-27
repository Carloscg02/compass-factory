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

## Incidente ODD de la [spec 64](../../../specs/64-filtro-proyecto/spec.md)

En la primera revisión de `task-a482b61388`, el auditor pidió cambios por un filtro obsoleto y rellenó `verified` con seis comprobaciones generales. El campo se reserva para escenarios abiertos en una revisión anterior. El lector actual rechaza el informe completo antes de incorporar los bloqueos nuevos. Un resumen inconcluso con cero pendientes puede ocultar un bloqueo en el original. Consultar el informe en lectura antes de gastar otra llamada.

Para 3.4, conservar por separado bloqueos válidos y errores de protocolo. No promover evidencia parcial a aprobación. Para 3.5, distinguir relectura de la misma revisión, cambio del candidato y repetición necesaria de la auditoría. Para 4.2, congelar una reproducción mínima y su control negativo. Estas mejoras siguen pendientes.
