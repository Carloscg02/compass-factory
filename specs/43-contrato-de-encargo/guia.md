# Cómo escribir una ficha que pueda completarse sola

kband indica al lanzar si el contrato está completo. Si falta algo, la ficha se lanza igual, pero no se fusiona sin ti.

```markdown
**Resultado esperado:** el informe se descarga en CSV desde el móvil.

- Criterio (CA-1): el archivo contiene una fila por venta
  Vehículo: new-seam-test (tests/test_export.py)
  Esencial: sí

**Decisiones:** separador de coma
**Por decidir:** ninguna
**Superficies permitidas:** `src/export/`, `tests/test_export.py`
```

- **Superficies permitidas:** rutas concretas, sin comodines. Escribe solo la lista: `app.py` y `tests/`, sin aclaraciones como «`app.py` (código)». Si aparece otra palabra, kband avisa y no lee lo que venga detrás. Una carpeta incluye lo que contiene. Lo que quede fuera necesitará tu aprobación.
- **Por decidir:** lo que escribas aquí detiene la tarea después de la especificación y antes de construir. Si no queda nada, escribe «ninguna». kband te pedirá la respuesta. Por terminal o Telegram, escríbela en la nota al aprobar.
- **Entrada** orienta sobre qué leer. No concede permiso.
- **Destino de entrega** es opcional. Si lo escribes, la fusión la decides tú.
- **Requiere** informa a los agentes. La fábrica no comprueba que esté terminado.

Discovery propone estos apartados. Revísalos antes de confirmar, porque quedan congelados.
