# 66 · Fallo anterior al cambio

Primer incremento de 3.5, en commit aparte. En la primera verificación de task-a482b61388 faltaba bwrap también en la base y el constructor no lo supo.

**El contraste solo informa.** Una primera versión detenía la tarea si reconocía un fallo del entorno. Tres auditorías seguidas encontraron formas de detener una tarea válida, así que se retiró. A cambio, si falta una herramienta se paga el turno siguiente, con el aviso.

- CA-1 · new-seam-test · Al fallar pytest se repiten los archivos de sus pruebas fallidas sobre un checkout intacto de la base. Otra orden no se repite, porque podría cambiar las dependencias que comparte con el candidato. Tampoco una que nombre el árbol del candidato. Ni en un proyecto que configure `addopts`, `log_file` o `cache_dir`, que deciden qué se ejecuta y dónde se escribe. No se copian pruebas del candidato.
- CA-2 · new-seam-test · Se avisa al constructor de las pruebas que también fallan en la base, sea cual sea la causa. Una prueba o un archivo que la base no tiene no oculta el resto.
- CA-3 · new-seam-test · El aviso no cambia el resultado: el recibo sigue fallido y actúan el freno y los topes de siempre. Ante la duda no se avisa.
- CA-4 · new-seam-test · Cubre SDD y ODD. Un error al preparar la base no cambia la verificación.

Fuera: detener la tarea, reparar la base, reconocer intermitencias y añadir el caso al banco de regresiones.

## Registro de Cobertura Pendiente
Todos los criterios tienen prueba automatizada, con pytest y Git reales donde importa. No se ha probado con pytest-xdist ni se ha medido cuánto ayuda el aviso a un modelo real.
