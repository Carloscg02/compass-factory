# Cómo leer el gasto de un encargo

Usa una copia SQLite de pruebas, obtenida con la API de backup de SQLite. Desde un entorno con Factory instalada, indica su ruta en `DB`.

```bash
factory evals-report --db "$DB"
factory evals-report --db "$DB" --json | jq '.delivery.cohorts'
factory evals-report --db "$DB" --json | jq '.delivery.tasks[] | select(.task_id=="task-b78432e682") | .usage.attempts'
```

Para investigar un fallo, compara `failure_reason` con `repeat_reason` en la llamada siguiente. La 3.2 dejó cinco construcciones. Dos repeticiones siguieron a checks rotos y dos a rechazos de auditoría. La última auditoría falló sin que se iniciara otra construcción en la tarea. El rescate externo se documenta por separado.

## Añadir evidencia externa a una copia

`evals-observe` escribe en la base indicada. Usa una fuente corta, una fecha de observación con zona horaria y hechos comprobados. Por ejemplo, con una tarea de prueba existente y el SHA completo verificado en el entorno de pruebas:

```bash
factory evals-observe "$TASK" rescued --source operador --at "$AT" --db "$DB"
factory evals-observe "$TASK" deployed --revision "$SHA" --source revision.txt --at "$AT" --db "$DB"
```

Repetir exactamente la observación es idempotente. También admite `pr_opened`, `merge_requested`, `merged`, `approval`, `assisted`, `version` y `billing`. Fusión, despliegue y aprobación requieren SHA completo. Versión usa `--value`. Para una suscripción acreditada usa `--value subscription`. Reserva `--value zeros_verified` para cuando hayas comprobado que **todos** los ceros de la tarea y su Discovery son reales. Una tarifa por uso no acredita un cero. Si se mezclan proveedores y falta evidencia, conserva el estado desconocido. Una etiqueta de facturación o versión posterior sustituye a la anterior para el informe.

Consulta las [definiciones y límites](../../docs/brain/modules/delivery-telemetry.md). Registrar una aprobación aquí nunca autoriza una fusión.
