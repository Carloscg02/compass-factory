# Plan

ADR 0001 y 0002. Adaptador SQLite con lecturas locales y eventos opcionales anexos. Cálculo puro en core, CLI como entrada para observaciones del operador y consulta. Sin servicios, dependencia, UI ni cambios de ejecución. Spec 31 ya incorporada a d333df4. No mezclar versión de la fábrica ejecutora con revisión entregada.

Costuras públicas acordadas en la ficha 3.1: SqliteTaskStore, cálculo del informe y CliRunner sobre factory evals-report. Casos con DB temporal real y recibos del orquestador. No imprimir prompts, errores crudos, credenciales ni contenido de Discovery. Conservar el filtro --repo. Revisión independiente y suite completa.

## Resultado del ensayo 3.2

La copia de SQLite mantuvo 27 tareas. Dos inicializaciones y dos lecturas del JSON coincidieron con la lectura previa. En la copia se declararon dos veces el rescate y el despliegue de la revisión 83d78d1 según el relevo. La tarea conservó FAILED, con entrega observada y rescate. Ningún cambio operativo en la VPS.

| Ejecución tras Discovery | Llamadas | Entrada | Caché | Salida |
|---|---:|---:|---:|---:|
| Total observado | 9 | 2 739 343 | 32 527 012 | 272 079 |
| De ellas, reconstrucciones tras checks | 2 | 201 265 | 2 408 961 | 27 070 |
| De ellas, reconstrucciones tras auditoría | 2 | 532 585 | 9 020 976 | 96 244 |

Discovery registró aparte una respuesta con 15 665 de entrada y 435 de salida. Los tiempos corresponden a pasos registrados y no permiten calcular duración de trabajo manual. No hay importe acreditado ni visibilidad del consumo del rescate externo. Para 3.5b, conservar el gasto anterior y reservar antes de iniciar otro intento. El informe de 3.1 no detiene llamadas.
