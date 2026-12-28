# 68 · Qué queda sin demostrar del encargo

En task-a482b61388 (filtro de proyectos, spec 64), explore registró tres huecos y ningún criterio identificable. La spec 65 ya distingue comprobaciones ausentes. Falta distinguir una suite verde de evidencia por requisito. El operador necesita saber si debe contrastar el encargo original al revisar el resumen o la PR.

- CA-1 · new-seam-test · Ante encargo en prosa, cero criterios y tres notas pendientes, el resumen compacto y la evidencia de PR avisan explícitamente de que no se identificaron criterios y la cobertura del encargo queda sin demostrar. El resumen cuenta las notas, la PR conserva las tres. Persiste el aviso al pasar de planificación sin pruebas a verify en verde, en ODD y SDD.
- CA-2 · new-seam-test · Si tampoco hay notas ni criterios tras procesar un encargo en prosa, el recibo nuevo de verify muestra el mismo hueco. Un recibo histórico sin campo criteria conserva su lectura sin inferir qué se extrajo. No copiar texto libre del encargo.
- CA-3 · new-seam-test · Para criterios identificados el resumen cuenta los declarados y señala que falta acreditar cobertura individual. La PR distingue las declaraciones (ID, texto y prueba prevista) de resultados por criterio. Mantener notas y vetos. Ningún enlace se da por probado por el mero éxito de comandos. No clasificar como cero criterios un contrato con criterios protegidos.
- CA-4 · existing-test · El resultado de comandos, la aceptación independiente, el juicio de riesgo, los permisos, las llamadas, la persistencia histórica y los flujos ODD y SDD conservan su semántica.

Fuera de alcance extraer requisitos nuevos de prosa, comprobar cada aserción, modificar la web, políticas, prompts de trabajo, etapas o modelos. Solo señal informativa en las salidas existentes. Ninguna nueva llamada a modelos.
