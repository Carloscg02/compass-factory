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

- [x] CA-1/4 · Un encabezado Criteria Verification Contract seguido de un único bloque contrato es una declaración. Un encabezado con Markdown válido conserva el comportamiento anterior sin aviso espurio.
  - **Prueba Observada**: RED `pytest -q tests/test_planner_criteria_contract.py -k heading_with_single` → `2 failed, 14 deselected` (dos declaraciones con bloque `contrato` bajo título y aviso espurio con Markdown válido). GREEN → `2 passed, 14 deselected in 0.14s`. Además `format_discovery_invariants_context` omite la variante YAML por defecto (RED `1 failed, 25 deselected`; GREEN `1 passed, 25 deselected`) y el planificador la pide con `include_variant=True`.
- [x] CA-2 · Criterios sin valor o lista vacía en una declaración de planificación deben generar una incidencia que impida aprobación automática. Mantener el contrato de lanzamiento intacto.
  - **Prueba Observada**: RED `pytest -q tests/test_planner_criteria_contract.py -k empty_criteria_declaration` → `4 failed, 16 deselected` (variante y bloque canónico con `criterios:` sin valor o `[]` sin incidencia). GREEN → `4 passed, 16 deselected in 0.14s`; conserva el Markdown previo y veta `auto_merge` con `criteria:validation-issues`.
- [x] CA-3 · Preservar el identificador de prueba exacto. Un resultado JUnit para test_case[a b] no acredita test_case[a  b] (dos espacios). Probar ambos sentidos sin cambiar las firmas de contratos congelados.
  - **Prueba Observada**: RED `pytest -q tests/test_planner_criteria_contract.py -k exact_parametrized` → `1 failed, 1 passed, 20 deselected` (`test_case[a  b]` normalizado a un espacio y acreditado por JUnit `test_case[a b]`). GREEN → `2 passed, 20 deselected in 0.15s`; ambos sentidos quedan `absent` y solo la coincidencia exacta pasa. El contrato de lanzamiento y sus firmas congeladas no cambian.
- [x] CA-2 · Usar las mismas fronteras de bloques para el Markdown y YAML del planificador. Ignorar ejemplos con tildes y cercas largas o anidadas en criterios y notas.
  - **Prueba Observada**: RED `pytest -q tests/test_planner_criteria_contract.py -k "ignores_tilde or fenced_examples"` → `2 failed, 22 deselected` (criterios y notas falsas filtradas desde cercas `~~~` y ```` anidadas). GREEN → `2 passed, 22 deselected in 0.14s`.
- [x] CA-1 · La repetición de un plan sin IDs no puede multiplicar los criterios al combinar con la evidencia anterior. Reproducido con el plan real, cinco pasan a diez. Respetar IDs explícitos y no sobrescribir criterios diferentes o congelados.
  - **Prueba Observada**: RED `pytest -q tests/test_planner_criteria_contract.py -k repeated_plan` → `2 failed, 24 deselected` (plan real de 5 pasaba a 10; además nota sintética duplicada `CA-10`, RED posterior `1 failed, 25 deselected`). GREEN → `2 passed, 24 deselected in 0.14s`; conserva IDs explícitos, añade el criterio distinto sin pisar los previos y no duplica cobertura pendiente.

## Auditoría 2 · REQUEST_CHANGES

- [x] CA-1/2 · Base CA-1 = A con test_a. Si reaparece A sin ID junto a B con CA-1 y test_b en cualquier orden, conservar A y test_a, detectar el conflicto sin dar a A el resultado de B y sin pérdida silenciosa. Verificar con y sin contrato congelado. Mantener el refinamiento legítimo.
  - **Prueba Observada**: RED `pytest -q tests/test_planner_criteria_contract.py -k conflicting_explicit_id` → `4 failed, 30 deselected` (sin contrato congelado B sustituía a A; con contrato congelado quedaban CA-2 y CA-1). GREEN → `4 passed, 30 deselected in 0.14s`; ambos órdenes conservan `CA-1` = A con `test_a`, registran incidencia y vetan `auto_merge`. `tests/test_order_contract.py` mantiene el refinamiento legítimo.
- [x] CA-3 · Los identificadores que contienen tabuladores o espacios no separables no pueden recibir el resultado de otro identificador al eliminar caracteres. Rechazar objetivos incompatibles con incidencia visible, conservando el contrato de lanzamiento.
  - **Prueba Observada**: RED `pytest -q tests/test_planner_criteria_contract.py -k incompatible_objective` → `4 failed, 30 deselected` (objetivo con tabulador o U+00A0 pasaba a `test_case[ab]` o `test_case[a b]`). GREEN → `4 passed, 30 deselected in 0.13s`; ambos formatos de plan rechazan la fila con incidencia visible, sin criterios ni atribución y con veto `auto_merge`. `parse_terms` no cambia.
