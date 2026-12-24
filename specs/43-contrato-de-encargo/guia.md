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

- **Superficies permitidas:** rutas concretas, sin comodines. Una carpeta incluye lo que contiene. Lo que quede fuera necesitará tu aprobación.
- **Por decidir:** lo que escribas aquí detiene la tarea después de la especificación y antes de construir. Respóndelo al aprobar, en la nota.
- **Entrada** orienta sobre qué leer. No concede permiso.
- Puedes añadir **Requiere**, **Destino de entrega** y, en una ficha dividida, **Encargo de origen**.

Discovery propone estos apartados. Revísalos antes de confirmar, porque quedan congelados.
