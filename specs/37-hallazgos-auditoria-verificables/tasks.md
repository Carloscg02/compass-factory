# Tareas

- [x] T1 · CA-1. Registro transaccional y consulta de históricos.
  - **Prueba Observada**: tests/test_audit_report_store.py comprueba lectura tras reapertura y rollback. tests/test_audit_findings.py consulta informes por paso y distingue resúmenes históricos.
- [x] T2 · CA-1, CA-3, CA-4, CA-5. Contrato y comparación de hallazgos.
  - **Prueba Observada**: tests/test_audit_findings.py reproduce persistencia, regresión, riesgo nuevo, omisión, recibo obsoleto y veredicto ambiguo. Los formatos inválidos que aprobaban en rojo quedan inconclusos.
- [x] T3 · CA-2 a CA-5. Integración en el flujo real, recuperación y aislamiento.
  - **Prueba Observada**: tests/test_audit_recovery.py recupera el tercer bloqueo tras reabrir SQLite, separa sugerencias y conserva la prueba entre dos árboles. En rojo, una respuesta cortada provocaba tres construcciones. En verde solo una, incluso con timeout parcial.
- [x] T4a · CA-3 a CA-5. Separar causas ambiguas, exigir evidencia específica y conservar el dictamen efectivo en el resumen.
  - **Prueba Observada**: tests/test_audit_findings.py y tests/test_audit_recovery.py reproducen un cierre doble, una afirmación genérica con prefijo de escenario y el rechazo antiguo cortado. Pasaron 31 casos dirigidos tras la corrección. La segunda auditoría confirmó los casos anteriores.
- [x] T4b · CA-4 y CA-5. Evitar el cierre con una línea ajena al cambio y la aprobación con BLOCKING contradictorio.
  - **Prueba Observada**: tras 11 fallos iniciales y otros 3 al ampliar cobertura, pasaron 47 casos dirigidos. Una línea intacta y un cambio de comentario dejan el bloqueo abierto. Con recibo coincidente se admite una línea desplazada.
- [x] T4c · CA-5. Conservar el tratamiento normal de dependencias en un fallo recuperable.
  - **Prueba Observada**: en cuatro casos de salida parcial o timeout una dependencia quedaba en QUEUED. Tras usar la ruta ordinaria de fallo pasaron los 11 casos de recuperación y dependencias.
- [x] T4d · CA-5. Reconocer bloqueos y dictámenes contradictorios con formato Markdown en informes antiguos.
  - **Prueba Observada**: tests/test_audit_findings.py reproduce los dos falsos positivos Markdown, el sufijo truncado y otros formatos equivalentes. Protege también los rechazos antiguos que incluyen un bloqueo explícito y la aprobación con prosa ordinaria.
- [x] T4e · CA-3 y CA-5. Aislar el dictamen antiguo y detectar marcadores de gravedad incompatibles con una aprobación.
  - **Prueba Observada**: cinco aprobaciones contradictorias y dos pruebas de aislamiento fallaron antes del cambio. Las 55 pruebas del analizador y las dos de orientación neutral pasan, incluso con etapa personalizada, fallo del proveedor y enmienda del operador.
- [x] T4f · CA-3 y CA-5. Excluir las marcas explícitas de bloqueo y veredicto de los campos que cruzan revisiones y de las sugerencias.
  - **Prueba Observada**: cinco casos en rojo con formato de gravedad anidado, sugerencias contradictorias y un dictamen incrustado en el escenario. Pasaron los 68 casos dirigidos tras normalizar los marcadores y validar los objetivos.
- [x] T5 · Reauditoría independiente y consolidación.
  - **Prueba Observada**: Astra Medio emitió APPROVED para CA-1 a CA-5 tras las correcciones y 76 pruebas dirigidas. Ruff y compass check pasaron. El parser del backlog devuelve las mismas 45 fichas y solo cambia 3.2b a DONE. Playwright verificó el Hilo en 375 y 1280 px en el cambio independiente add36a5.

## Comprobaciones locales de la candidata

Pasaron 1059 pruebas Python, 167 de Vitest y 131 de Playwright. La prueba del selector de tema de escritorio se omite en móvil por diseño. Pasaron también tipos, lint, tokens de diseño y compilación de la PWA. Se usaron SQLite, repositorios y servidores de prueba aislados. Sin CI remoto, lanzamientos en la cola del operador ni despliegue.
