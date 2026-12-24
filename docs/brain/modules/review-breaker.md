# Freno de revisión · [Spec 38](../../../specs/38-freno-bucles-revision/spec.md)

`core/review_breaker.py` decide, tras cada rechazo, si el encargo merece otra construcción. Es puro. Lee los pasos registrados, el último informe de [auditoría](audit-findings.md) y el saldo de [llamadas](call-budget.md). La [guía](../../../specs/38-freno-bucles-revision/guia.md) explica cada salida al operador.

- **Cuenta.** Cada construcción rechazada suma una vez, por checks o por auditoría. El recuento sale de `step_runs`, así que no se reinicia al reintentar, cambiar de modelo o reabrir la base. El límite es dos.
- **Pausa.** Anota un paso `review_breaker` y deja la tarea en `FAILED` recuperable, sin cascada a las dependientes. El identificador de ese paso es el número de la pausa.
- **Decisión.** `retry_task` exige el número vigente y acepta de una a cinco correcciones. El nuevo límite se guarda en `retry_state_json`. Con un tope ampliado también se pausa si no hay evidencia de avance o aparece un crítico nuevo.
- **Avance.** En auditoría, solo una resolución acreditada por la Spec 37. En checks, que dejen de fallar los comandos o escenarios anteriores. Si no se puede saber, no hay avance.
- **Infraestructura.** Un código negativo, 125, 126 o 127 en un check, o un Auditor sin respuesta o que toca archivos, repite solo esa etapa dentro de su `max_retries`. Un bucle infinito del candidato se ve como timeout y recibe el mismo trato, con ese límite. Una auditoría cortada por tiempo conserva la regla de la Spec 37. No se repite sola, porque ya consumió un turno largo, y queda recuperable en su etapa.
- **Fusión.** `FAILED` no se puede aprobar y la pausa no deja avanzar más allá de la etapa que rechazó. La fusión automática exige que cada revisión del workflow haya aceptado la última construcción (`reviews_block_merge`). Una revisión rechazada, sin respuesta, saltada o anterior a esa construcción la impide, también en un reintento solo de entrega y tras una disputa de la Spec 22.
