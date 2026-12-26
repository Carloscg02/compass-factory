# Plan · 39

1. `evals/factory-bench/cases/<id>/{case.json,probe.py}`. Datos y observación separados. `probe.py` expone `observe(entrada)` y `break_rule(fuente)`.
2. `evals/factory-bench/harness.py`. Carga las reglas desde la copia indicada, instala un gancho de auditoría de Python y devuelve observaciones en JSON.
3. `core/factory_bench.py`. Valida casos, compara resultados y calcula el veredicto y su huella. Sin entrada ni salida.
4. `adapters/factory_bench_runner.py`. Extrae la versión base con `git archive`, copia la candidata, ejecuta las sondas y usa lo congelado si falta la revisión.
5. `factory bench` en `cli.py`. Texto o JSON y códigos 0, 1 y 2.
6. `evals/factory-bench/history/`. Recolector, 30 cambios congelados y sonda de clasificación.

Sin dependencias nuevas, sin cambios de base de datos ni de interfaz web. La suite de Python ejecuta el banco, así que una regresión también se detecta en la integración continua.
