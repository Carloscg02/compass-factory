# Tareas · 39

- [x] T1 · Casos congelados con origen, versión base, resultado esperado y control negativo.
  - **Prueba Observada**: seis casos en `evals/factory-bench/cases/`. Las respuestas congeladas coinciden con las que dan las versiones base al extraerlas del historial. Los seis controles negativos se detectan.
- [x] T2 · Veredicto y huella sin entrada ni salida.
  - **Prueba Observada**: `tests/test_factory_bench.py` cubre detección, regresión, bloqueo erróneo, inconcluso, pendiente y repetición con la misma huella.
- [x] T3 · Ejecución aislada y clon sin historial.
  - **Prueba Observada**: una sonda que intenta usar la red, lanzar un proceso o escribir fuera de su carpeta termina en inconcluso. Un clon superficial usa los resultados congelados y lo declara.
- [x] T4 · Comando `factory bench` con texto, JSON y códigos de salida.
  - **Prueba Observada**: la ejecución real devuelve 0 con las tres comprobaciones de la 3.6 pendientes. Con una regla estropeada devuelve 1.
- [x] T5 · Historial de cambios para la 3.6.
  - **Prueba Observada**: 30 cambios desde la Spec 25 con rutas y tamaños, sin clasificación de referencia.
- [x] T6 · Correcciones de la primera auditoría.
  - **Prueba Observada**: una comprobación pendiente que fallaba terminaba en código 0, y mover un archivo o abrir la cola por dirección `file:` escapaba del aislamiento. Las veinte acciones probadas quedan ahora denegadas y sin efecto. Un caso sin definición, un historial vacío o la falta de Git terminan en 2. Se añaden tres comprobaciones que el banco no notaba.
- [x] T7 · Correcciones de la segunda auditoría.
  - **Prueba Observada**: un import roto en una comprobación pendiente terminaba en 0 y ahora termina en 1. Solo queda pendiente si la regla tampoco existía en la base. `ATTACH` queda denegado también desde `sqlite3.dbapi2`.
- [x] T8 · Tercera auditoría y consolidación.
  - **Prueba Observada**: APPROVED sobre `3b1800b`. Suite con 1188 pruebas en verde, Ruff y `compass check` limpios. El Auditor enumeró 421.875 combinaciones de resultados sin encontrar un código 0 indebido, y 25 de 29 mutaciones cambian el código de salida. Las otras cuatro son límites declarados o no afectan al resultado.
