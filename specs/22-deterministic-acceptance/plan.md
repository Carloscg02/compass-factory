# Plan

Mantener arquitectura hexagonal, ADR 0002/0003 y contrato kband. La configuración efectiva del checkout de control define la suite, nunca la copia del worktree del agente. En Docker puede invocarse un verificador independiente ya instalado en la imagen. Un comando del propio candidato ofrece menor garantía. Sin ejecución autónoma sobre producción.

Interfaces públicas. CascadeConfigLoader valida el contrato, DeterministicCheckerPort realiza observaciones, SddPipelineOrchestrator aplica política y guarda trazas vía StepRun y VerificationEvidence. API y Playwright comprueban presentación del recibo. Probar regresión y falsos positivos con Git temporal, SQLite y comandos reales. Revisar la entrega por aprobación humana y sincronización. Modo observación antes de exigir en una instalación.

Configuración YAML acceptance con mode y scenarios (lista con id, criterion, command, expected_stdout). Comparación textual exacta salvo un salto final de línea. La interfaz expone acceptance opcional con mode, status (pass/fail/error), fingerprint y results (id, criterion, status, duration_sec, reason). Los agentes reciben criterios públicos, nunca comandos ni salidas esperadas en el prompt.

La base común se ejecuta en cada tarea. Los escenarios extra usan `on_request: true` y la marca `[eval:id]` en el título. El informe local agrupa por política seleccionada y modo. `factory evals` permite calibrar la suite completa o la selección de una tarea en un directorio desechable.
