# Spec 22 · Aceptación por resultados observables

La tarea de CI/CD superó tres veces los checks sin comprobar el destino real. En otra tarea, un agente respondió OK sin producir el archivo. El operador necesita distinguir regresión, resultado funcional y decisión de entrega. Spec 21 queda reservada al trabajo de CI/CD existente.

- CA-1. Declarar por proyecto, antes de construir, escenarios con identificador estable, criterio observable, comando y resultado esperado. Modos off por omisión, shadow para medir y enforce para exigir. Rechazar configuración ambigua. El candidato no puede cambiar la política de su propia ejecución.
- CA-2. Ejecutar mediante el checker existente en SDD y ODD. Comparar desde fuera del agente. Registrar por intento estado, tiempo y motivo sin almacenar stdout ni el comando de los escenarios. Un proceso exitoso con salida incorrecta debe fallar. Un escenario omitido o no ejecutable no prueba éxito.
- CA-3. En enforce, devolver los fallos funcionales al constructor con feedback acotado y respetar los límites del workflow. Evitar entrega si faltan pruebas o dejan de cumplirse tras consolidación o sincronización. En shadow mantener las decisiones previas. Preservar el control de riesgo y la independencia de cada auditor.
- CA-4. Cuando los resultados son satisfactorios y hay discrepancia con el auditor, distinguir recomendaciones de solicitudes de corrección. Acotar la corrección por auditoría y elevar discrepancias persistentes a una persona con el trabajo conservado. No autorizar automáticamente por el mero hecho de pasar las evals. Sin otro LLM.
- CA-5. Exponer evidencia separada de los checks en la API, en PR y en Evidencias de la PWA. Mantener compatibilidad con recibos históricos.
- CA-6. Probar un incidente reproducible con procesos y archivos reales, candidato defectuoso y válido, sin credenciales de producción. Documentar calibración y limitaciones.
