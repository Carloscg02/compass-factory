# Consultar y ampliar un encargo

Antes de activar el worker, elige los dos límites y una reserva experimental en el archivo global del operador. Este ejemplo para un piloto acotado no se ha aplicado a la VPS.

```yaml
budget:
  max_order_calls: 6
  max_month_calls: 30
  experiment_calls: 6
  experiment: false
```

Son 24 llamadas regulares y 6 experimentales al mes en la misma base de datos. Para iniciar un experimento, usa un perfil global del operador con la misma asignación y `experiment: true`. La primera llamada fija la bolsa del encargo. Configura los mismos límites en todos los procesos. No cambies la bolsa para eludir un agotamiento.

En kband abre **Tarea → Hilo → Presupuesto de llamadas**. Desde la CLI usa el identificador de tarea, ficha o sesión, la base compartida y la configuración del worker.

```bash
factory budget "$ID" --db "$DB" --global-config "$GLOBAL" --json
```

Si el saldo mensual se agota, espera al siguiente mes UTC. Si se agota el encargo, revisa el gasto y decide si merece más llamadas. Solo tras una decisión del operador, usa un identificador de decisión único. Este ejemplo añade dos llamadas al encargo sin ampliar el mes ni ejecutar nada.

```bash
factory budget-grant "$ID" --db "$DB" --extra 2 --decision "$DECISION"
factory budget "$ID" --db "$DB" --global-config "$GLOBAL"
```

Repetir la misma decisión no duplica el saldo. Cambiar el importe para esa decisión se rechaza. Si la tarea quedó en FAILED, revisa el diagnóstico antes de reencolarla con el mismo identificador desde kband o con el último comando de este ejemplo.

```bash
factory retry "$TASK" --diagnose --db "$DB" --global-config "$GLOBAL"
factory retry "$TASK" --db "$DB" --global-config "$GLOBAL"
```

Para Discovery, continúa la sesión o vuelve a abrir la misma ficha si el primer turno no llegó a crear la sesión. Las reservas inciertas siguen descontadas. No se amplían suscripciones ni se contacta con el proveedor para calcular el saldo.
