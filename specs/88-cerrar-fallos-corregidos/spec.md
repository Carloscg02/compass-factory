# 88 · Aceptar que un fallo está corregido aunque el código se mueva

## Por qué

El 1 de enero de 2027, en `task-45169902be`, Gemini encontró dos fallos, DeepSeek los corrigió, las pruebas pasaron y Gemini aprobó citando el código corregido. kband descartó la aprobación. Exigía que la corrección estuviera en el mismo número de línea que el fallo y que la línea señalada desapareciera. El código había pasado de la línea 44 a la 57 y de la 180 a la 188. Repetir la revisión habría fallado igual.

## Qué cambia

Un fallo anterior se cierra si el revisor repite su escenario, cuenta qué resultado obtuvo y cita una línea que existe ahora en el mismo archivo. El número de línea no cuenta. Si el archivo ya no existe, puede citar otro.

Sigue abierto si:

- el revisor no lo menciona, repite el resultado del fallo o solo dice que la suite pasa (se reconocen las frases habituales, no todas);
- cita código que no existe, o la línea señalada sin ningún cambio y sin una prueba de aceptación que pase;
- el candidato no ha cambiado;
- una prueba de aceptación ejecutada con ese mismo nombre no pasa, o falló antes y no se ha repetido.

Una aprobación que no lo cumple sigue siendo inconclusa, y el error dice qué fallo queda abierto y por qué.

## Qué se pierde

kband ya no intenta deducir del texto del código que el fallo ha desaparecido, ni distingue un comentario de código. Confía más en el revisor. Siguen delante Verify, los recibos de aceptación y la aprobación de una persona.

## Fuera

Una aprobación con comprobaciones que nadie pidió sigue siendo inconclusa (spec 65).

## Comprobación

`tests/test_audit_findings.py`, con los dos informes reales en `tests/fixtures/review_moved_corrections.json`.
