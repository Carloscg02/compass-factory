# Presupuesto de llamadas · [Spec 89](../../../specs/89-limite-unico-llamadas/spec.md)

La admisión ocurre en `core/call_budget.py` antes de invocar el runner. Se cobra una llamada de Factory, independientemente de cuántas peticiones haga internamente el proveedor. El precio y los tokens máximos de una llamada no están garantizados. `max_task_tokens` conserva su función de umbral adicional entre etapas. Una aprobación de ese umbral nunca añade llamadas.

## Un único límite por tarea

- Cada tarea tiene un solo límite de llamadas: `budget.max_order_calls`, 10 por defecto. Se cambia en los ajustes de la fábrica (`PATCH /api/settings/budget`) y queda como valor por defecto para las tareas nuevas. El contrato congelado puede restringirlo, nunca ampliarlo sin una decisión explícita.
- No hay límite mensual ni bolsa de experimentos para las tareas. Los campos antiguos `max_month_calls`, `experiment_calls` y `experiment` siguen cargando en la configuración global, pero se ignoran para las tareas. Desaparecen de la web, la consola y los mensajes.
- La primera reserva fija el límite vigente de la tarea. Compartir la misma base SQLite entre worker, web, Telegram y CLI. Se respeta el menor límite entre el vigente y el fijado en la primera reserva. Las ampliaciones autorizadas se suman aparte y son idempotentes por decisión (`budget_grants`).
- **Discovery no gasta llamadas de la tarea.** Sus llamadas se registran en su propia cuenta de sesión o ficha, para saber el consumo, sin descontar las de la tarea confirmada. Tareas dependientes mantienen cuentas separadas.
- La reserva bajo `BEGIN IMMEDIATE` consume saldo antes de la llamada. La conciliación registra entrada más salida cuando se conoce. Ante excepción, caída o respuesta sin cifras, la llamada sigue cobrada y figura como incierta. No hay reembolso implícito por fallo, reintento, descarte de Discovery o cambio de modelo.
- Al agotarse el límite, la tarea queda en `FAILED` recuperable con un paso `budget_breaker` en pausa, sin iniciar otro agente y conservando su trabajo. El Hilo muestra las llamadas usadas y las que faltan.
- **Continuar desde la web** amplía y reanuda en un solo paso desde la etapa pendiente con los modelos de la tarea: «Continuar con 5 más» añade 5 llamadas y reanuda; «Dejarla aquí» conserva todo en pausa. Repetir la petición no amplía dos veces. Solo una persona operadora puede ampliar: ni agentes ni bots.
- El [chat](chat.md#agentes-con-cuenta-y-presupuesto) mantiene su comportamiento actual: sin `budget.chat_calls` no cuenta llamadas; con él usa su cuenta mensual `chat-AAAA-MM` y conserva su límite mensual propio.
- El saldo visible es una instantánea. Solo la reserva transaccional autoriza gastar. La configuración y las tareas anteriores se siguen leyendo y se pueden continuar.
