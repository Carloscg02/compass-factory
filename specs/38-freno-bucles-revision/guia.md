# Decidir qué hacer con una revisión en pausa

Una pausa aparece cuando se rechazan dos construcciones del mismo encargo, cuando falta saldo para corregir y volver a revisar o, con un tope ampliado, cuando la corrección no avanza. Nada se ejecuta hasta que decides.

```bash
factory retry "$TASK" --diagnose
factory audit-report "$TASK" --db "$DB" --step "$STEP"
```

El diagnóstico muestra el número de pausa, los motivos y las salidas. El informe indica qué sigue abierto.

| Salida | Cuándo conviene | Cómo |
|---|---|---|
| Continuar con tope | El hallazgo es concreto y la corrección, pequeña | `factory retry "$TASK" --pause N --max-corrections 1` |
| Cambiar modelo | El Builder no entiende un hallazgo claro | Añade `--model builder=runner:modelo` |
| Dividir | Los rechazos mezclan resultados distintos | `factory retry "$TASK" --park --note "Dividir en Discovery"` y reparte el encargo en Discovery |
| Aparcar | Falta información para decidir | `factory retry "$TASK" --park` |
| Rescatar | Ya se resolvió fuera de la fábrica | `factory resolve "$TASK" --commit SHA --keep-worktree` |

- Cada número de pausa sirve una vez. Si la tarea vuelve a pausarse habrá otro número.
- Si el motivo es el saldo, registra antes la ampliación con `factory budget-grant`. Continuar no amplía llamadas.
- Reanudar no autoriza ninguna fusión.

## Repetir el ensayo de la 3.2

```bash
pytest tests/test_review_breaker.py -k "replay or first_correction"
```

La tarea real consumió nueve llamadas: una de especificación, cinco construcciones y tres auditorías. Con el freno se habría detenido antes de la tercera construcción. Se evitan tres construcciones y entre una y tres auditorías, según el orden de los rechazos. En total, entre cuatro y seis llamadas. No se traduce a dinero porque el coste de aquella tarea no quedó acreditado.
