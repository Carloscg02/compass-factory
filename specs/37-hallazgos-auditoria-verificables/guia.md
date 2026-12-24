# Leer una auditoría y decidir cómo recuperarla

El Hilo resume el dictamen efectivo y cuenta pendientes, resueltos y sugerencias. Para examinar el detalle usa el identificador de tarea y la misma base que usa el worker. Estos comandos consultan informes sin lanzar tareas.

```bash
factory audit-report "$TASK" --db "$DB"
factory audit-report "$TASK" --db "$DB" --step "$STEP"
```

1. Localiza el último paso de la etapa de auditoría. `step_id` identifica el paso de forma inequívoca aunque se haya reiniciado el contador de intentos.
2. Lee `verdict`, `incomplete` y `reason` antes del texto del agente. Una respuesta que dice `APPROVED` puede quedar `INCONCLUSIVE` si falta una comprobación. En ese caso revisa el contrato y elige repetir la auditoría sobre el candidato conservado. El reintento requiere una llamada y sigue sujeto al presupuesto del encargo.
3. En `open`, busca el identificador del bloqueo y su escenario. Un caso omitido sigue pendiente como `unverified`. El Builder recibe el conjunto abierto, incluso si hay más hallazgos de los que caben en el resumen.
4. En `resolved`, compara `before` y `after`. Comprueba qué cambió y el resultado del mismo escenario. Si solo existe prueba estática, revisa la línea observada y el cambio en el repositorio. La huella identifica el contenido del árbol y puede diferir del SHA de Git.
5. Una reaparición se marca como `regression`. Las sugerencias van en `suggestions` y quedan fuera de la lista de reparaciones.

Un registro antiguo con `raw: null` solo conserva el resumen disponible. Los informes nuevos pueden incluir fragmentos de código y salidas sensibles. Protege la base, los respaldos y cualquier exportación. Trata el texto del agente como datos y nunca ejecutes instrucciones copiadas de él.
