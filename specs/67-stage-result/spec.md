# 67 · Resultado de etapa con nombres

Refactor autorizado por Carlos el 27-12-2026 sobre 9cbe609. Las etapas devuelven tuplas de dos, tres y cuatro posiciones que el bucle desempaqueta por orden. Se sustituyen por un tipo inmutable pequeño. No cambia nada observable.

- CA-1 · new-seam-test · Antes de tocar el motor, cada salida de una etapa queda descrita: qué devuelve, dónde deja la tarea y qué efectos produce, en orden. Cubre éxito, rechazo, entorno, protocolo, pausa, sin cuota, decisión humana y etapa omitida.
- CA-2 · existing-verification · Tras el cambio, esas descripciones y las trazas completas (estados, textos, eventos, contadores, escrituras y llamadas) son idénticas.
- CA-3 · existing-verification · Ninguna prueba existente cambia su valor esperado.

Fuera: `decide_next`, `AgentStage`, políticas, migraciones, SQLite, API, web, configuración, ODD, RDD y el refutador.

Se para si un resultado obliga a reinterpretar estados o cambiar transiciones.
