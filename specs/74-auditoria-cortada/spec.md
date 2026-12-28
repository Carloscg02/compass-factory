# 74 · Conservar bloqueos completos de una auditoría cortada

Si el auditor se corta, Carlos necesita saber qué llegó a leer para reintentar la etapa correcta sin perder la revisión original.

- CA-1 · new-seam-test · Ante una sola línea AUDIT_V1 desde el inicio, JSON incompleto y lista blockers en primer lugar como en la plantilla, mostrar solo bloqueos completos y válidos del prefijo en unconfirmed. Admitir cortes dentro de la fila siguiente, tras un bloqueo o más tarde en el informe. Si no se leyó ninguno, conservar la indicación ilegible.
- CA-2 · new-seam-test · Ignorar imitaciones en cadenas, texto envolvente, segunda cabecera, claves duplicadas y prefijos ambiguos. Nunca completar ni interpretar fragmentos de una fila.
- CA-3 · new-seam-test · Conservar raw, motivo, revisión y estado INCONCLUSIVE. Mantener intactos hallazgos previos, nunca aprobar, resolver, activar Builder ni reutilizar el fragmento en la siguiente revisión. Indicar reintento de la etapa. Los informes íntegros conservan el tratamiento de la 65.
- CA-4 · existing-test · Sin red, coste de modelos, cambios de permisos, orquestación o esquema. Solo diagnóstico de un recibo, sin programar reintentos.
