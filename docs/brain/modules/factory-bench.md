# Banco de pruebas de la fábrica

Compara dos versiones de las reglas con incidentes congelados. [Spec 39](../../../specs/39-factory-bench-casos-reales/spec.md), [uso y formato de los casos](../../../evals/factory-bench/README.md).

- `core/factory_bench.py` juzga y no accede a disco. Un caso pasa solo si acierta y además detecta su propio fallo de control.
- `adapters/factory_bench_runner.py` prepara las copias. La versión base sale de Git o, si falta, del resultado congelado, y se declara en `frozen_baselines`.
- `evals/factory-bench/harness.py` se ejecuta en otro proceso. Las reglas se importan de la copia y se comprueba su procedencia. Una acción prohibida invalida la comprobación aunque se capture la excepción.
- `digest` resume entradas y veredictos. Excluye las duraciones y el texto de los errores, que puede llevar rutas temporales.
- Un error, una acción prohibida o una base que no se puede juzgar dan inconcluso (código 2), también si la política está pendiente.

## El incidente de la 64

La tarea del filtro de proyectos necesitó un rescate por dos causas distintas. Cada una tiene su caso, contra la versión anterior a las specs 65 y 66:

| Caso | Qué pasó | Qué vigila |
|---|---|---|
| `audit-with-extra-checks` | El auditor encontró un defecto grave y añadió seis comprobaciones que nadie le pidió. Se descartó el informe entero. | El defecto llega al constructor. Una aprobación con filas sobrantes sigue sin valer. |
| `failure-already-on-base` | Faltaba una herramienta en la máquina. Dos pruebas fallaban ya antes de la entrega y el constructor cambió pruebas ajenas. | Se separa lo que ya fallaba de lo que rompe la entrega, también cuando coinciden. |

Prueban las reglas, no el recorrido completo: la respuesta de pytest está grabada y no hay constructor ni auditor reales.

**Límite.** El aislamiento evita accidentes en código propio. No contiene código hostil. Antes de juzgar candidatos escritos por un agente (4.2) hay que ejecutarlo dentro de un contenedor.
