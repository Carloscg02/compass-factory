# Banco de pruebas de la fábrica

Seis incidentes propios, congelados, para comprobar que un cambio en las reglas no reabre un fallo conocido. Sin modelos, red, credenciales ni cola real.

```bash
factory bench                                   # cada caso contra la versión anterior a su corrección
factory bench --baseline master                 # reglas actuales frente a master
factory bench --candidate ../otra-copia --json  # reglas de otra carpeta, para automatizar
```

| Código | Significado |
|---|---|
| 0 | Todo correcto, o solo faltan políticas marcadas como pendientes |
| 1 | La candidata pierde una detección, bloquea algo correcto o elimina una regla |
| 2 | Resultado inconcluso o imposible de ejecutar. No es un aprobado |

## Añadir un caso

Crear `cases/<id>/case.json` con `title`, `origin`, `evidence`, `base_version`, `fault` y `checks`. Cada comprobación lleva `id`, `kind` (`defect` si las reglas deben detectarlo, `valid` si deben dejarlo pasar), `input`, `expected` y `frozen`, que es lo que respondía la versión base o `null` si la regla no existía. `pending` lleva la clave de la ficha que aún debe cumplirlo. Hace falta al menos una comprobación exigible de cada tipo.

`probe.py` define `observe(entrada)`, que llama a las reglas reales y devuelve texto, y `break_rule(fuente)`, que estropea la regla para demostrar que el caso lo nota. La sonda no recibe el resultado esperado. Escribir `expected` a partir del incidente, no copiando la salida actual.

El aislamiento también rechaza `VACUUM` y `asyncio.run`, que usan por dentro acciones prohibidas. Una regla que los necesite dará un resultado inconcluso.

No incluir rutas personales, nombres de clientes, secretos ni texto original de los agentes.

## Historial

`history/diffs.json` guarda rutas y número de líneas de los cambios de `master` desde la Spec 25. Sirve para comparar la política de riesgo actual con la futura 3.6. No contiene una clasificación correcta de referencia.
