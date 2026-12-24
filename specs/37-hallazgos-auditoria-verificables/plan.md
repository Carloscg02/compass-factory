# Plan técnico

Base d972ec7 con Specs 35 y 36. ADR 0001 y 0002. Mantener el chat independiente (ADR 0004). SQLite anexa un informe al paso en la misma transacción de escritura y contadores. El resumen y el contrato REST actuales permanecen acotados. Consulta explícita por tarea y número de paso con factory audit-report. Los registros antiguos no inventan datos.

Núcleo puro para interpretar un contrato JSON delimitado y comparar observaciones al terminar la revisión. Identidad por causa normalizada, criterio y escenario, independiente de prosa, línea y orden. Huella del árbol y de la línea observada a partir de la instantánea de solo lectura. El Auditor contrasta escenarios concretos sin leer las conclusiones anteriores. El Builder obtiene los pendientes de la última revisión acumulada en disco. No se ejecutan mandatos generados ni se añaden llamadas.

Probar SqliteTaskStore, CLI, comparación de informes, orquestador y recuperación con agentes simulados y worktree temporal. Probar éxito, recuperación y bloqueo. Auditoría independiente Astra Medio.
