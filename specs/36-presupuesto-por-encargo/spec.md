# 36 · Presupuesto acumulado por encargo (3.5b)

La 3.1 observa el gasto. La 3.5b debe impedir la siguiente invocación cuando no quede saldo. Los runners actuales no garantizan un máximo de tokens por invocación. La unidad dura es una llamada al runner de Factory. No equivale a una petición interna del proveedor. El umbral heredado de tokens sigue siendo orientativo y puede rebasarse dentro de una llamada.

- CA-1 · new-seam-test · La ejecución autónoma exige topes positivos de llamadas por encargo y mes. La bolsa de experimentos se descuenta del total mensual y no se presta. Un repositorio no puede elevar la asignación del operador.
- CA-2 · new-seam-test · Reservar antes del runner en SQLite. Entre competidores por el último saldo solo uno obtiene plaza. El cambio de mes UTC renueva el mes, sin reiniciar el encargo. Tras caída, excepción o uso desconocido se conserva el débito. Reconciliar dos veces no modifica el resultado.
- CA-3 · new-seam-test · Discovery, preguntas sobre tarea, etapas, resolución Git, reintentos, cambios de modelo y tareas dependientes comparten la cuenta del encargo. Un proveedor simulado demuestra que no se invoca tras agotar el saldo.
- CA-4 · new-seam-test · Una ampliación requiere decisión explícita, persistida e idempotente. Las aprobaciones habituales y los reintentos no amplían la bolsa. CLI y REST exponen saldo, incertidumbre, motivo y cómo continuar.
- CA-5 · visual-check · kband muestra el saldo y la acción operativa en detalle de tarea sin desbordamiento en 375 y 1280 px.

## Registro de Cobertura Pendiente

Sin criterios manuales. No contratar servicios, cambiar planes o modificar la configuración de producción.
