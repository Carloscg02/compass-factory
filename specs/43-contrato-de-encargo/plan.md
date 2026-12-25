# Plan · 43

**Alineación.** Dominio puro en `core/`, sin dependencias nuevas ni ADR nuevo. Tampoco un sistema genérico de permisos: un módulo y los controles existentes.

## Entrega A

1. `core/decision_gate.py`. Una petición explícita de decisión con bloque inválido produce una pausa. Commit independiente.
2. `core/contract.py`. Sustituye el lector de Markdown por términos estructurados (`Terms`), validación, huella, confirmación y contrato efectivo.
3. `core/orchestrator.py`. `enqueue_task` acepta lo que la persona vio (`Agreement`) y congela. La puerta de riesgo, el reintento de entrega y la entrega final leen el mismo contrato efectivo.
4. `core/discovery.py` y `core/backlog.py`. El prompt pide el bloque en la respuesta existente. Vista previa y confirmación idempotente.
5. `adapters/web_api.py`. Vista previa validada y confirmación. Es el único sitio que crea una confirmación.
6. kband. Un componente compartido por las dos pantallas de lanzamiento.

La atomicidad se apoya en `create_task`, que ya compara ficha y conversación dentro de la transacción de escritura.

## Entrega B

1. `core/discovery.py`. Cada parte propuesta cita los criterios que conserva.
2. `core/contract.py`. Construye el contrato de cada parte y comprueba la cobertura.
3. `adapters/sqlite_store.py`. Columna `origin_key` y creación de las partes en una transacción.
4. `core/delivery_report.py`. Suma por origen.

## Costuras de prueba

Base SQLite, repositorio Git y API reales, con agentes simulados. Playwright a 375 y 1280 px.
