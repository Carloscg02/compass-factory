# Tareas 73

- [x] CA-1 y CA-3 · Dos casos en `evals/factory-bench/cases/`, con sonda, fallo de control y respuesta de la base.
  - **Prueba Observada**: `factory bench` da CORRECTO en ambos. La base acierta 2 de 3 y 0 de 2 defectos.
- [x] CA-2 · Regla real estropeada en una copia, un caso cada vez.
  - **Prueba Observada**: `test_regression_in_the_candidate_fails_only_its_case[audit-with-extra-checks]` y `[failure-already-on-base]`.

- [x] Tras la auditoría de Codex · La sonda responde según la carpeta y compara nombres de pruebas, no cantidades.
  - **Prueba Observada**: `test_regression_in_the_candidate_fails_only_its_case`, con la entrega contrastada consigo misma y con un fallo propio atribuido a la base.
