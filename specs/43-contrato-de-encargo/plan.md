# Plan · 43

1. `core/contract.py`. Construye, guarda, compara y aplica el contrato. Sin entrada ni salida.
2. `adapters/sqlite_store.py`. Columna `contract_json` en `tasks`, con migración aditiva.
3. `core/orchestrator.py`. Congela el contrato en `enqueue_task`, protege los criterios tras cada plan, pregunta lo que quede abierto antes del Builder y lleva las reglas a la puerta de riesgo y al reintento de solo entrega.
4. `core/risk_gate.py` y `core/verification.py`. Un archivo fuera de lo acordado exige revisión. El trabajo asistido solo pierde la fusión automática.
5. `core/backlog.py` y `core/discovery.py`. Vista previa, división de una ficha suelta, criterios cubiertos y encargo de origen. El prompt pide los términos del contrato y dividir por resultados.
6. `core/delivery_report.py` y `factory evals-report`. Suma por encargo de origen.
7. API, CLI, Telegram y kband. Vista previa al lanzar y diferencia con la ficha actual.

Sin dependencias nuevas. Las tareas anteriores no tienen contrato y quedan como trabajo asistido.
