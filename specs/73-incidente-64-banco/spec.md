# 73 · El incidente de la 64 en el banco de casos

Primer caso de 4.2, sin modelos ni red. `task-a482b61388` se terminó a mano por dos causas ya corregidas en la 65 y la 66. Un cambio futuro en las reglas no debe reabrirlas sin que `factory bench` lo diga.

- CA-1 · existing-test · `tests/test_factory_bench.py::test_real_cases_pass_and_every_control_is_detected` · El banco incluye un defecto grave acompañado de seis comprobaciones sobrantes y dos pruebas que ya fallaban en la base. Las reglas actuales aciertan en ambos y cada caso detecta su propio fallo de control.
- CA-2 · new-seam-test · `tests/test_factory_bench.py::test_regression_in_the_candidate_fails_only_its_case` · Al estropear la regla real de la 65 o la de la 66, el banco falla y señala solo ese caso.
- CA-3 · existing-test · `tests/test_factory_bench.py::test_origin_evidence_exists_and_frozen_base_matches_history` · La respuesta congelada coincide con la que daba la versión anterior a las correcciones (`8997dc0`).

Los casos llevan nombres y texto saneados. También comprueban lo contrario: una aprobación limpia sigue valiendo, una aprobación con filas sobrantes no, y un fallo propio de la entrega no se atribuye a la base.

Fuera: el recorrido completo con constructor y auditor, otros incidentes, convertir fallos en casos de forma automática y cambios en las reglas.
