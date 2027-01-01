# Tareas

- [x] CA-1 · Reproducir la salida observada y el contrato canónico, conservar campos e identidad.
  - **Prueba Observada**: RED `pytest -q tests/test_planner_criteria_contract.py` → `ImportError: cannot import name 'parse_planned_criteria'` (exit 2). GREEN → 3 passed in 0.10s. Conserva los 5 criterios, campos, IDs explícitos y asignación estable sin pisar reservados.
- [x] CA-2 · Probar ambigüedad, entrada inválida, ejemplos y protección de criterios anteriores.
  - **Prueba Observada**: RED → 5 failed, 6 passed (YAML inválido, raíz ajena, declaración sin cierre, dos declaraciones y protección previa). GREEN → 11 passed in 0.10s. El recorrido ODD con bloque ilegible conserva `CA-1` y registra `criteria:validation-issues` en la evidencia.
- [x] CA-3 · Recorrer ODD hasta Verify con un objetivo ejecutado y otro ausente.
  - **Prueba Observada**: RED → 2 failed, 11 passed antes de conectar el lector. GREEN → 13 passed in 1.24s. Con pytest real: `CA-1` PASS, `CA-2` AUSENTE pese a la suite verde, `CA-3` manual distinto de PASS y 3 llamadas de agente.
- [x] CA-4 · Alinear las instrucciones del planificador y del constructor con el formato y los resultados.
  - **Prueba Observada**: RED → 1 failed, 13 passed en instrucciones. GREEN `pytest -q tests/test_planner_criteria_contract.py` → 14 passed in 1.11s. Planificador recibe `contrato` y variante `Criteria Verification Contract` con cerca `yaml`; constructor recibe identificadores exactos e instrucción de respetarlos.
- [ ] Verificación de regresiones y auditoría independiente.

## Auditoría 1 · REQUEST_CHANGES

- [ ] CA-1/4 · Un encabezado Criteria Verification Contract seguido de un único bloque contrato es una declaración. Un encabezado con Markdown válido conserva el comportamiento anterior sin aviso espurio.
- [ ] CA-2 · Criterios sin valor o lista vacía en una declaración de planificación deben generar una incidencia que impida aprobación automática. Mantener el contrato de lanzamiento intacto.
- [ ] CA-3 · Preservar el identificador de prueba exacto. Un resultado JUnit para test_case[a b] no acredita test_case[a  b] (dos espacios). Probar ambos sentidos sin cambiar las firmas de contratos congelados.
- [ ] CA-2 · Usar las mismas fronteras de bloques para el Markdown y YAML del planificador. Ignorar ejemplos con tildes y cercas largas o anidadas en criterios y notas.
- [ ] CA-1 · La repetición de un plan sin IDs no puede multiplicar los criterios al combinar con la evidencia anterior. Reproducido con el plan real, cinco pasan a diez. Respetar IDs explícitos y no sobrescribir criterios diferentes o congelados.
