# 67 · Resultado de etapa con nombres

Refactor autorizado por Carlos el 27-12-2026 sobre 9cbe609. Las etapas devuelven tuplas de dos, tres y cuatro posiciones que el bucle desempaqueta por orden. Se sustituyen por un tipo inmutable pequeño. No cambia nada observable.

- CA-1 · new-seam-test · Cada salida de una etapa queda descrita con el motor sin tocar: qué devuelve, dónde deja la tarea y qué efectos produce, en orden. Cubre éxito, rechazo, entorno, protocolo, pausa, sin cuota, decisión humana y etapa omitida.
- CA-2 · manual-only · Tras el cambio, las trazas completas (estados, textos, eventos, contadores, escrituras y llamadas) son idénticas. Se comparan los dos motores una vez, porque el antiguo desaparece.
- CA-3 · existing-test · Ninguna prueba existente cambia su valor esperado.

Fuera: `decide_next`, `AgentStage`, políticas, migraciones, SQLite, API, web, configuración, ODD, RDD y el refutador.

Se para si un resultado obliga a reinterpretar estados o cambiar transiciones.

## Registro de Cobertura Pendiente
- CA-2 no queda automatizado. `tests/stage_exits.txt` conserva lo esencial: textos devueltos, efectos de la última etapa, sus dos últimos mensajes en vivo y el error que escapa. No guarda las instrucciones a los agentes ni los efectos de las etapas intermedias.
- Las pruebas sustituyen métodos privados del orquestador para ver qué devuelve cada etapa. Renombrarlos obliga a tocar `tests/stage_exits.py`.
